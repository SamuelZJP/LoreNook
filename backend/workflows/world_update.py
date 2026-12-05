"""The engine steps of one round: main timeline → every role at once → arbiter, then the round's saved state
and each absent role's action, together.

Each step reads its context, calls models outside any transaction and commits its result. A world card
without roles saves its state right after the main timeline. Role results are kept one by one, so a retry
only asks the roles that failed. A temporary instruction sent with the confirmation waits among the round's
parts until the state is saved.
"""

from backend.llm.client import ModelClient
from backend.llm.recording import recorded_workflow
from backend.modules.definitions.renderer import substitute_names
from backend.modules.definitions.storage import DefinitionStorage
from backend.modules.memory.service import MemoryService
from backend.modules.models.service import ModelService
from backend.modules.state.schema import StateValidator, validate_state
from backend.modules.world.engine import arbitrate, finalize, update_role, update_world
from backend.modules.world.plan import plan_role
from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.repository.models import Character, Round, UserIdentity
from backend.repository.queries import Repository
from backend.schemas.world import (
    ArbiterContext, ArbiterStepContext, Directive, EngineNames, EngineStepResult, FinalChecks, RoleContext, RoleResult, RoundText,
    WorldContext, WorldStepContext,
)
from backend.shared.content import extract_content
from backend.shared.summary_header import span_header, with_header
from backend.shared.errors import (
    ConflictError, DefinitionTemplateError, StateSchemaError, StateScriptError, StateUpdateError,
)
from backend.workflows.archive_step import run_archive_step, run_each

WORLD = "world"
# Its own part, named so it cannot be a role: role names are state keys, and those starting with _ are system fields.
DIRECTIVE = "_directive"
FAILURES = (StateSchemaError, StateScriptError, StateUpdateError, DefinitionTemplateError)
CHANGED = "状态更新期间输入已变化，请重新执行当前步骤"
RECENT_SUMMARIES = 3


class _Round:
    """What every engine step reads about the pending round."""

    def __init__(self, repository: Repository, chat_id: str, round_id: str, step: str):
        self.character = repository.get(Character, repository.owner_id(chat_id, Character))
        self.identity = repository.get(UserIdentity, repository.owner_id(chat_id, UserIdentity))
        self.record = repository.get_owned(Round, round_id, chat_id)
        latest = repository.latest_round(chat_id)
        if latest is None or latest.id != round_id or self.record.archive_step != step:
            raise ConflictError(f"只能对最新回合的 {step} 步骤执行")
        previous = repository.latest_state(self.character.id)
        if previous is None or previous.round_id == round_id:
            raise ConflictError("状态更新缺少合法的上一状态")
        self.previous = previous.content
        self.roles = list(self.character.roles)
        self.names = EngineNames(user_name=self.identity.name, character_name=self.character.name)
        self.definitions = DefinitionStorage(repository).read(character_id=self.character.id)
        self.parts = repository.archive_parts(round_id)
        self.models = ModelService(repository, chat_id)
        self.repository = repository

    def text(self) -> RoundText:
        return RoundText(user_name=self.identity.name, user_input=self.record.user_input,
                         content=extract_content(self.record.ai_output))

    def directive(self) -> Directive | None:
        content = self.parts.get(DIRECTIVE)
        return Directive.model_validate(content) if content is not None else None

    def world_definitions(self):
        return [item for item in self.definitions if item.role is None]

    def checks(self) -> FinalChecks:
        history = [{"round_no": number, "state": content} for number, content in self.repository.states_before(
            self.character.id, self.record.round_no, self.character.state_script_history)]
        return FinalChecks(schema_source=self.character.state_schema, script_source=self.character.state_script,
                           history=history, roles=self.roles)


def _world_context(repository: Repository, chat_id: str, round_id: str) -> WorldStepContext:
    current = _Round(repository, chat_id, round_id, "world_update")
    names = current.names.model_dump()
    return WorldStepContext(world=WorldContext(
        chat_id=chat_id, round_id=round_id, round_no=current.record.round_no, round=current.text(),
        state=current.previous, roles=current.roles, world_definitions=current.world_definitions(),
        user_definitions=DefinitionStorage(repository).read(user_identity_id=current.identity.id),
        reference=substitute_names(current.character.state_reference, **names),
        update_rules=substitute_names(current.character.state_update_rules, **names),
        summaries=[r.summary for r in repository.summaries_before(chat_id, current.record.round_no, RECENT_SUMMARIES)],
        names=current.names,
        connection=current.models.for_purpose(WORLD),
    ), checks=current.checks())


@recorded_workflow("world_update")
def run_world_update(database: Database, client: ModelClient, chat_id: str, round_id: str, *,
                     validator: StateValidator = validate_state) -> EngineStepResult:
    def generate(context: WorldStepContext):
        state, _ = update_world(context.world, client)
        if context.world.roles:
            return state
        return finalize(state, context.world.state, context.checks, validator)

    def save(repository: ArchiveRepository, state: dict):
        if repository.get_owned(Character, repository.owner_id(chat_id, Character), chat_id).roles:
            repository.save_part(round_id, "world_update", WORLD, state, next_step="role_update")
            return EngineStepResult(chat_id=chat_id, round_id=round_id, archive_step="role_update")
        repository.save_state(round_id, state, step="world_update")
        return EngineStepResult(chat_id=chat_id, round_id=round_id, archive_step="round_summary")

    return run_archive_step(database, round_id=round_id, step="world_update",
                            load=lambda repository: _world_context(repository, chat_id, round_id),
                            generate=generate, save=save, failures=FAILURES, changed_message=CHANGED)


def _role_context(repository: Repository, chat_id: str, round_id: str, name: str) -> RoleContext:
    current = _Round(repository, chat_id, round_id, "role_update")
    state = current.parts.get(WORLD)
    if not isinstance(state, dict):
        raise ConflictError("缺少主时空更新结果")
    names = current.names.model_dump()
    rules = current.character.role_rules.get(name, {})
    directive = current.directive()
    return RoleContext(
        chat_id=chat_id, round_id=round_id, turn=plan_role(name, current.previous, state), state=state,
        definitions=[item for item in current.definitions if item.role in (None, name)],
        reference=substitute_names(rules.get("reference", ""), **names),
        update_rules=substitute_names(rules.get("update_rules", ""), **names),
        memory=MemoryService(repository).role(chat_id, name), round=current.text(),
        plan=directive.text if directive is not None and name in directive.roles else "", names=current.names, connection=current.models.for_purpose("role"),
    )


def _pending_roles(repository: Repository, chat_id: str, round_id: str) -> list[str]:
    current = _Round(repository, chat_id, round_id, "role_update")
    return [name for name in current.roles if name not in current.parts]


def save_directive(repository: ArchiveRepository, round_id: str, roles: list[str], text: str,
                   chosen: list[str]) -> None:
    """Keep the confirmation's temporary instruction for the engine, if it reaches any role. Raises ConflictError."""
    unknown = sorted(set(chosen) - set(roles))
    if unknown:
        raise ConflictError(f"临时指令的角色不在世界卡中：{'、'.join(unknown)}")
    if text.strip() and chosen:
        directive = Directive(text=text.strip(), roles=[name for name in roles if name in chosen])
        repository.save_part(round_id, "world_update", DIRECTIVE, directive.model_dump())


@recorded_workflow("role_update")
def run_role_update(database: Database, client: ModelClient, chat_id: str, round_id: str) -> EngineStepResult:
    with database.read() as session:
        pending = _pending_roles(Repository(session), chat_id, round_id)

    def one(name: str) -> None:
        def save(repository: ArchiveRepository, result):
            repository.save_part(round_id, "role_update", name, result.model_dump(mode="json"))
        # Failures are recorded once for all roles, by run_each.
        run_archive_step(database, round_id=round_id, step="role_update",
                         load=lambda repository: _role_context(repository, chat_id, round_id, name),
                         generate=lambda context: update_role(context, client), save=save,
                         failures=(), changed_message=CHANGED)

    run_each(database, round_id=round_id, step="role_update", names=pending, one=one, failures=FAILURES,
             error=StateUpdateError)
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        if _pending_roles(repository, chat_id, round_id):
            raise ConflictError(CHANGED)
        repository.advance_engine(round_id, "role_update", "arbitration")
    return EngineStepResult(chat_id=chat_id, round_id=round_id, archive_step="arbitration")


def _arbiter_context(repository: Repository, chat_id: str, round_id: str) -> ArbiterStepContext:
    current = _Round(repository, chat_id, round_id, "arbitration")
    world = current.parts.get(WORLD)
    if not isinstance(world, dict) or any(name not in current.parts for name in current.roles):
        raise ConflictError("缺少主时空或角色的更新结果")
    candidate = dict(world)
    actions = {}
    for name in current.roles:
        result = RoleResult.model_validate(current.parts[name])
        candidate[name] = result.field
        if result.action is not None:
            actions[name] = result.action
    return ArbiterStepContext(arbiter=ArbiterContext(
        chat_id=chat_id, round_id=round_id, round=current.text(), previous=current.previous, candidate=candidate,
        actions=actions, span=span_header(current.previous, world), roles=current.roles,
        definitions=[item for item in current.definitions if item.role in current.roles],
        references={name: substitute_names(current.character.role_rules.get(name, {}).get("reference", ""),
                                           **current.names.model_dump()) for name in current.roles},
        directive=current.directive(), names=current.names,
        connection=current.models.for_purpose("arbiter"),
    ), checks=current.checks())


@recorded_workflow("arbitration")
def run_arbitration(database: Database, client: ModelClient, chat_id: str, round_id: str, *,
                    validator: StateValidator = validate_state) -> EngineStepResult:
    def generate(context: ArbiterStepContext):
        result = arbitrate(context.arbiter, client)
        state = finalize(result.state, context.arbiter.previous, context.checks, validator)
        # An action is kept with its time span as its header, like a round summary with its time and place.
        return state, {name: with_header(context.arbiter.span, text) for name, text in result.actions.items()}

    def save(repository: ArchiveRepository, result: tuple[dict, dict[str, str]]):
        state, actions = result
        repository.save_state(round_id, state, step="arbitration", actions=actions)
        return EngineStepResult(chat_id=chat_id, round_id=round_id, archive_step="round_summary")

    return run_archive_step(database, round_id=round_id, step="arbitration",
                            load=lambda repository: _arbiter_context(repository, chat_id, round_id),
                            generate=generate, save=save, failures=FAILURES, changed_message=CHANGED)
