"""One call of each engine model: prompt from decided data, the model, then read and accept its answer.

An answer counts only once it is read, applied and checked, all within the model call, so any problem is
retried like a failed call. Every structural problem fails the step with StateUpdateError. Nothing need change
except the main timeline's time: a role asleep or a quiet world is a valid result.
"""

from collections.abc import Callable

from pydantic import JsonValue
import yaml

from backend.llm.client import ModelClient
from backend.llm.generation import response_text, text_request
from backend.modules.definitions.renderer import DefinitionRenderer
from backend.modules.state.patch import apply_operations
from backend.modules.state.schema import StateValidator, checked_state
from backend.modules.state.script import run_state_script
from backend.modules.state.world import validate_world
from backend.modules.world import parse
from backend.modules.world.apply import apply_role
from backend.modules.world.contract import moved_on, pending, present, seen_by, with_roles
from backend.modules.world.prompts import (
    ARBITER_PROMPT, ARBITER_SYSTEM, ROLE_ACTION, ROLE_PATCH, ROLE_PLAN, ROLE_PROMPT, ROLE_SYSTEM, WORLD_PROMPT,
    WORLD_SYSTEM, render,
)
from backend.modules.world.scope import roles_scope, within, world_scope
from backend.schemas.catalog import DefinitionRead
from backend.schemas.models import ModelConnection
from backend.schemas.world import (
    ArbiterContext, Arbitration, EngineNames, FinalChecks, RoleContext, RoleResult, RoundText, WorldContext,
)
from backend.shared.errors import StateUpdateError

NOTHING = "（无）"
# The checks a state saved for the round must also pass, added by the step that saves it.
Accept = Callable[[dict], dict]


def _yaml(value) -> str:
    return yaml.safe_dump(value, allow_unicode=True, sort_keys=False).strip()


def entries(definitions: list[DefinitionRead], state: dict[str, JsonValue], names: EngineNames) -> str:
    resolved = DefinitionRenderer().resolve(definitions, [], state, **names.model_dump())
    return "\n\n".join(item.content for item in resolved.character_definitions) or NOTHING


def scene(round: RoundText) -> str:
    user_input = round.user_input.strip()
    parts = [f"<{round.user_name}>\n{user_input}\n</{round.user_name}>"] if user_input else []
    return "\n\n".join([*parts, f"<plot>\n{round.content.strip()}\n</plot>"])


def _answer(client: ModelClient, connection: ModelConnection, system: str, prompt: str,
            read: Callable[[str], object], accept: Callable[[object], object]):
    """`read` parses the answer's text; `accept` applies and checks what it read, raising its own errors."""
    def checked(response: dict):
        try:
            parsed = read(response_text(connection.api_type, response))
        except (KeyError, TypeError, RecursionError):
            raise StateUpdateError("模型响应必须是正常完成的单个候选") from None
        except ValueError as error:
            raise StateUpdateError(f"模型响应无效：{error}" if str(error) else "模型响应必须是正常完成的单个候选") from None
        return accept(parsed)

    return client.ask(connection, text_request(connection.api_type, system, prompt), checked)


def _patch(text: str) -> list:
    return parse.json_array(parse.sections(text, ["JSONPatch"])["JSONPatch"], "JSONPatch")


def _contract(state: dict, roles: list[str], previous: dict | None = None) -> dict:
    """The world and role contracts; with `previous`, also the main timeline's: its time moved on."""
    try:
        state = with_roles(validate_world(state), roles)
        if previous is not None:
            moved_on(previous, state)
        return state
    except ValueError as error:
        raise StateUpdateError(f"状态不符合世界约定：{error}") from None


def update_world(context: WorldContext, client: ModelClient, accept: Accept | None = None) -> tuple[dict, int]:
    """The main timeline: everything outside the roles, and who is in it. `accept` is given when its state is the
    one saved for the round. It starts from every role's presence pending. Returns the state and skipped ops."""
    start = pending(context.state, context.roles)
    view = {key: value for key, value in start.items() if key not in context.roles}
    prompt = render(
        WORLD_PROMPT, world_entries=entries(context.world_definitions, context.state, context.names),
        user_entries=entries(context.user_definitions, context.state, context.names),
        reference=context.reference or NOTHING, update_rules=context.update_rules or NOTHING,
        recent_memories="\n".join(context.summaries) or NOTHING, state=_yaml(view),
        roles="、".join(context.roles) or NOTHING, round=scene(context.round),
    )
    system = render(WORLD_SYSTEM, user=context.names.user_name)

    def accepted(operations: list) -> tuple[dict, int]:
        kept, outside = within(operations, world_scope(context.roles))
        state, skipped = apply_operations(start, kept)
        state = _contract(state, context.roles, context.state)
        return (accept(state) if accept else state), outside + skipped

    return _answer(client, context.connection, system, prompt, _patch, accepted)


def _role_reader(turn) -> Callable[[str], tuple]:
    tags = [*([] if turn.present else ["Action"]), "JSONPatch"]

    def read(text: str):
        found = parse.sections(text, tags)
        return (None if turn.present else parse.text(found["Action"], "Action"),
                parse.json_array(found["JSONPatch"], "JSONPatch"))
    return read


def update_role(context: RoleContext, client: ModelClient) -> RoleResult:
    turn, names = context.turn, context.names
    own = [item for item in context.definitions if item.role == turn.name]
    shared = [item for item in context.definitions if item.role is None]
    # Fragments are rendered before they are inserted: `render` never expands placeholders in supplied text.
    fragments = [*([] if turn.present else [ROLE_ACTION]), ROLE_PATCH]
    output_format = "\n".join(render(item, name=turn.name, user=names.user_name) for item in fragments)
    system = render(ROLE_SYSTEM, name=turn.name, user=names.user_name, output_format=output_format)
    view = seen_by(context.state, turn.name)
    prompt = render(
        ROLE_PROMPT, name=turn.name, world_entries=entries(shared, view, names),
        role_entries=entries(own, view, names), reference=context.reference or NOTHING,
        update_rules=context.update_rules or NOTHING, memory=context.memory or NOTHING,
        role_state=_yaml(context.state[turn.name]), time_span=turn.span,
        round=f"\n<round>\n{scene(context.round)}\n</round>\n" if turn.present else "",
        plan=f"\n{render(ROLE_PLAN, text=context.plan)}\n" if context.plan else "",
    )

    def accepted(answer: tuple) -> RoleResult:
        action, operations = answer
        field, skipped = apply_role(context.state[turn.name], turn.name, operations)
        return RoleResult(field=field, action=action, skipped_operations=skipped)

    return _answer(client, context.connection, system, prompt, _role_reader(turn), accepted)


def _arbiter_reader(text: str) -> tuple[list, dict[str, str]]:
    found = parse.sections(text, ["JSONPatch", "Actions"])
    return parse.json_array(found["JSONPatch"], "JSONPatch"), parse.rewrites(found["Actions"])


def _role_block(name: str, identity: str, reference: str, field, action: str | None, present: bool,
                plan: str) -> str:
    parts = [f"<role_identity>\n{identity}\n</role_identity>", f"<reference>\n{reference}\n</reference>",
             f"<state>\n{_yaml(field)}\n</state>", *([f"<action>\n{action}\n</action>"] if action is not None else []),
             *([render(ROLE_PLAN, text=plan)] if plan else [])]
    return f'<role name="{name}" present="{str(present).lower()}">\n' + "\n".join(parts) + "\n</role>"


def arbitrate(context: ArbiterContext, client: ModelClient, accept: Accept) -> Arbitration:
    """Resolve conflicts with the main timeline and between roles, inside the roles only: their objects, and
    the actions of absent roles. Each role's entries are rendered as that role sees them. Its state is the one
    saved for the round, so `accept` always applies."""
    candidate, roles, directive = context.candidate, context.roles, context.directive
    plans = {name: directive.text for name in directive.roles} if directive else {}

    def block(name: str) -> str:
        own = [item for item in context.definitions if item.role == name]
        return _role_block(name, entries(own, seen_by(candidate, name), context.names),
                           context.references.get(name) or NOTHING, candidate[name], context.actions.get(name),
                           present(candidate, name), plans.get(name, ""))

    prompt = render(
        ARBITER_PROMPT, round=scene(context.round), time_span=context.span,
        world_state=_yaml({key: value for key, value in candidate.items() if key not in roles}),
        roles="\n".join(block(name) for name in roles),
    )
    system = render(ARBITER_SYSTEM, user=context.names.user_name)

    def accepted(answer: tuple) -> Arbitration:
        operations, rewrites = answer
        kept, outside = within(operations, roles_scope(roles))
        state, skipped = apply_operations(candidate, kept)
        # Only an action that exists can be rewritten; others are outside the arbiter's scope.
        actions = {name: rewrites.get(name, text) for name, text in context.actions.items()}
        return Arbitration(state=accept(state), actions=actions,
                           skipped=outside + skipped + len(set(rewrites) - set(context.actions)))

    return _answer(client, context.connection, system, prompt, _arbiter_reader, accepted)


def finalize(state: dict, previous: dict, checks: FinalChecks, validator: StateValidator) -> dict:
    """The state saved for the round: Schema, world and role contracts, then the state script."""
    state = _contract(checked_state(validator, checks.schema_source, state), checks.roles)
    if checks.script_source.strip():
        scripted = run_state_script(checks.script_source, state, previous, checks.history)
        state = _contract(checked_state(validator, checks.schema_source, scripted), checks.roles)
    return state
