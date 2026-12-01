"""One call of each engine model: prompt from decided data, the model, then parse and apply.

Every structural problem in an answer fails the step with StateUpdateError. There is no "unchanged" rule:
a role asleep or a quiet world is a valid result.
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
from backend.modules.world.contract import PRESENT, with_roles
from backend.modules.world.prompts import (
    ARBITER_PROMPT, ARBITER_SYSTEM, ROLE_PROMPT, ROLE_SYSTEM, WORLD_PROMPT, WORLD_SYSTEM, render,
)
from backend.modules.world.scope import within, world_scope
from backend.schemas.catalog import DefinitionRead
from backend.schemas.models import ModelConnection
from backend.schemas.world import (
    ArbiterContext, EngineNames, FinalChecks, RoleContext, RoleResult, RoundText, WorldContext,
)
from backend.shared.errors import StateUpdateError

NOTHING = "（无）"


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
            read: Callable[[str], object]):
    response = client.invoke(connection, text_request(connection.api_type, system, prompt)).response
    try:
        return read(response_text(connection.api_type, response))
    except (KeyError, TypeError, RecursionError):
        raise StateUpdateError("模型响应必须是正常完成的单个候选") from None
    except ValueError as error:
        raise StateUpdateError(f"模型响应无效：{error}" if str(error) else "模型响应必须是正常完成的单个候选") from None


def _patch(text: str) -> list:
    return parse.json_array(parse.sections(text, ["JSONPatch"])["JSONPatch"], "JSONPatch")


def _contract(state: dict, roles: list[str]) -> dict:
    try:
        return with_roles(validate_world(state), roles)
    except ValueError as error:
        raise StateUpdateError(f"状态不符合世界约定：{error}") from None


def update_world(context: WorldContext, client: ModelClient) -> tuple[dict, int]:
    """The main timeline: everything outside the roles, and who is in it. Returns the state and skipped ops."""
    view = {key: value for key, value in context.state.items() if key not in context.roles}
    view.update({name: {PRESENT: context.state[name][PRESENT]} for name in context.roles})
    prompt = render(
        WORLD_PROMPT, world_entries=entries(context.world_definitions, context.state, context.names),
        user_entries=entries(context.user_definitions, context.state, context.names),
        reference=context.reference or NOTHING, update_rules=context.update_rules or NOTHING,
        recent_memories="\n".join(context.summaries) or NOTHING, state=_yaml(view),
        roles="、".join(context.roles) or NOTHING, round=scene(context.round),
    )
    system = render(WORLD_SYSTEM, user=context.names.user_name)
    operations = _answer(client, context.connection, system, prompt, _patch)
    kept, outside = within(operations, world_scope(context.roles))
    state, skipped = apply_operations(context.state, kept)
    return _contract(state, context.roles), outside + skipped


def _role_reader(context: RoleContext) -> Callable[[str], tuple]:
    turn = context.turn
    tags = [*(["Actions"] if turn.acts else []), *(["Events"] if turn.consolidate else []), "JSONPatch"]

    def read(text: str):
        found = parse.sections(text, tags)
        return (parse.actions(found["Actions"]) if turn.acts else [],
                parse.events(found["Events"]) if turn.consolidate else [],
                parse.json_array(found["JSONPatch"], "JSONPatch"))
    return read


def update_role(context: RoleContext, client: ModelClient) -> RoleResult:
    turn = context.turn
    own = [item for item in context.definitions if item.role == turn.name]
    shared = [item for item in context.definitions if item.role is None]
    span = turn.span
    tasks = [f"变量路径以 /{turn.name}/ 开头；不要修改“在场”“行动”“记忆”。"]
    formats = []
    if turn.acts:
        tasks.append("在 <time_span> 这段时间里，你不在主时空。决定你做了什么。")
        formats.append("<Actions>JSON 字符串数组，按先后顺序写你做的事</Actions>")
    if turn.consolidate:
        tasks.append("把 <role_state> 中“行动”里的事归纳为几件事件，并标注是否重要。")
        formats.append('<Events>JSON 数组，每项为 {"内容": "…", "重要": true 或 false}</Events>')
    formats.append("<JSONPatch>JSON Patch 数组，仅用 add、replace、remove</JSONPatch>")
    prompt = render(
        ROLE_PROMPT, name=turn.name, world_entries=entries(shared, context.state, context.names),
        role_entries=entries(own, context.state, context.names), role_state=_yaml(context.state[turn.name]),
        memory=context.memory or NOTHING,
        time_span=f"{span.start_date} {span.start_time} → {span.end_date} {span.end_time}",
        scene=f"\n<main_scene>\n{scene(context.round)}\n</main_scene>\n" if context.round is not None else "",
        tasks="\n".join(tasks), output_format="\n".join(formats),
    )
    actions, events, operations = _answer(client, context.connection, ROLE_SYSTEM, prompt, _role_reader(context))
    field, skipped = apply_role(context.state[turn.name], turn, actions=actions, events=events,
                                operations=operations, memory_limit=context.memory_limit)
    return RoleResult(field=field, actions=actions if turn.acts else [], skipped_operations=skipped)


def arbitrate(context: ArbiterContext, client: ModelClient) -> tuple[dict, int]:
    """Resolve conflicts between the separately updated parts. May change anything."""
    actions = "\n".join(f"{name}：{'；'.join(items)}" for name, items in context.actions.items() if items)
    prompt = render(
        ARBITER_PROMPT, world_entries=entries(context.world_definitions, context.candidate, context.names),
        scene=scene(context.round), previous=_yaml(context.previous), candidate=_yaml(context.candidate),
        actions=actions or NOTHING,
    )
    operations = _answer(client, context.connection, ARBITER_SYSTEM, prompt, _patch)
    return apply_operations(context.candidate, operations)


def finalize(state: dict, previous: dict, checks: FinalChecks, validator: StateValidator) -> dict:
    """The state saved for the round: Schema, world and role contracts, then the state script."""
    state = _contract(checked_state(validator, checks.schema_source, state), checks.roles)
    if checks.script_source.strip():
        scripted = run_state_script(checks.script_source, state, previous, checks.history)
        state = _contract(checked_state(validator, checks.schema_source, scripted), checks.roles)
    return state
