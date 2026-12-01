"""The engine steps of one round: main timeline → every role at once → arbiter, then the round's saved state.

Each step reads its context, calls models outside any transaction and commits its result. A world card
without roles saves its state right after the main timeline. Role results are kept one by one, so a retry
only asks the roles that failed.
"""

from concurrent.futures import ThreadPoolExecutor
import contextvars

from backend.llm.client import ModelClient
from backend.llm.recording import recorded_workflow
from backend.modules.definitions.renderer import substitute_names
from backend.modules.definitions.storage import DefinitionStorage
from backend.modules.memory.service import MemoryService
from backend.modules.models.service import ModelService
from backend.modules.state.schema import StateValidator, validate_state
from backend.modules.world.contract import MEMORIES, MEMORY_DATE, MEMORY_IMPORTANT, MEMORY_TEXT
from backend.modules.world.engine import arbitrate, finalize, update_role, update_world
from backend.modules.world.plan import plan_role
from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.repository.models import Character, Round, UserIdentity
from backend.repository.queries import Repository
from backend.schemas.world import (
    ArbiterContext, ArbiterStepContext, EngineNames, EngineStepResult, FinalChecks, RoleContext, RoundText,
    WorldContext, WorldStepContext,
)
from backend.shared.content import extract_content
from backend.shared.errors import (
    ConflictError, DefinitionTemplateError, ModelCallError, ModelConfigurationError, StateSchemaError,
    StateScriptError, StateUpdateError,
)
from backend.workflows.archive_step import run_archive_step

WORLD = "world"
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


def _memory_lines(field: dict) -> list[tuple[str, str]]:
    return [(item[MEMORY_DATE], f"{item[MEMORY_DATE]} {item[MEMORY_TEXT]}" + ("（重要）" if item[MEMORY_IMPORTANT] else ""))
            for item in field[MEMORIES]]


def _role_context(repository: Repository, chat_id: str, round_id: str, name: str) -> RoleContext:
    current = _Round(repository, chat_id, round_id, "role_update")
    state = current.parts.get(WORLD)
    if not isinstance(state, dict):
        raise ConflictError("缺少主时空更新结果")
    turn = plan_role(name, current.previous, state)
    presence = repository.presence(chat_id, name)
    # A round is seen when the role was in the main timeline before it or after it.
    witnessed = {number for number in presence if number > 0 and (presence[number] or presence.get(number - 1, False))}
    return RoleContext(
        chat_id=chat_id, round_id=round_id, turn=turn, state=state,
        definitions=[item for item in current.definitions if item.role in (None, name)],
        memory=MemoryService(repository).witnessed(chat_id, witnessed, _memory_lines(state[name])),
        round=current.text() if turn.sees_round else None, memory_limit=current.character.role_memory_limit,
        names=current.names, connection=current.models.for_purpose("role"),
    )


def _pending_roles(repository: Repository, chat_id: str, round_id: str) -> list[str]:
    current = _Round(repository, chat_id, round_id, "role_update")
    return [name for name in current.roles if name not in current.parts]


@recorded_workflow("role_update")
def run_role_update(database: Database, client: ModelClient, chat_id: str, round_id: str, *,
                    max_workers: int = 8) -> EngineStepResult:
    with database.read() as session:
        pending = _pending_roles(Repository(session), chat_id, round_id)

    def one(name: str) -> None:
        def save(repository: ArchiveRepository, result):
            repository.save_part(round_id, "role_update", name, result.model_dump(mode="json"))
        # Failures are recorded once for all roles below, not one by one.
        run_archive_step(database, round_id=round_id, step="role_update",
                         load=lambda repository: _role_context(repository, chat_id, round_id, name),
                         generate=lambda context: update_role(context, client), save=save,
                         failures=(), changed_message=CHANGED)

    errors: dict[str, Exception] = {}
    if pending:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(pending))) as executor:
            # Each call carries this request's user scope and call-recording context into its thread.
            futures = {name: executor.submit(contextvars.copy_context().run, one, name) for name in pending}
            for name, future in futures.items():
                try:
                    future.result()
                except (*FAILURES, ConflictError, ModelCallError, ModelConfigurationError) as error:
                    errors[name] = error
    if errors:
        message = "；".join(f"{name}：{error}" for name, error in errors.items())
        with database.transaction() as session:
            ArchiveRepository(session).save_error(round_id, "role_update", message[:2000])
        first = next(iter(errors.values()))
        if isinstance(first, ConflictError):
            raise first
        raise StateUpdateError(message[:2000]) from first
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
        candidate[name] = current.parts[name]["field"]
        actions[name] = current.parts[name]["actions"]
    return ArbiterStepContext(arbiter=ArbiterContext(
        chat_id=chat_id, round_id=round_id, round=current.text(), previous=current.previous, candidate=candidate,
        actions=actions, world_definitions=current.world_definitions(), names=current.names,
        connection=current.models.for_purpose("arbiter"),
    ), checks=current.checks())


@recorded_workflow("arbitration")
def run_arbitration(database: Database, client: ModelClient, chat_id: str, round_id: str, *,
                    validator: StateValidator = validate_state) -> EngineStepResult:
    def generate(context: ArbiterStepContext):
        state, _ = arbitrate(context.arbiter, client)
        return finalize(state, context.arbiter.previous, context.checks, validator)

    def save(repository: ArchiveRepository, state: dict):
        repository.save_state(round_id, state, step="arbitration")
        return EngineStepResult(chat_id=chat_id, round_id=round_id, archive_step="round_summary")

    return run_archive_step(database, round_id=round_id, step="arbitration",
                            load=lambda repository: _arbiter_context(repository, chat_id, round_id),
                            generate=generate, save=save, failures=FAILURES, changed_message=CHANGED)
