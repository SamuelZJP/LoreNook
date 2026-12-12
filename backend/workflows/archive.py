"""Persist confirmation once, then execute only the remaining archive steps. The latest completed round can be
archived again, all of it; what it saved stays unless the new archive completes."""

from backend.llm.client import ModelClient
from backend.modules.state.schema import StateValidator, validate_state
from backend.modules.world.contract import directive
from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.repository.models import Character, Chat, Round, UserIdentity
from backend.repository.queries import Repository
from backend.schemas.archive import ArchiveConfirm, ArchiveProgress, RoundRead
from backend.schemas.chats import StateRead
from backend.schemas.episode_summary import EpisodeRead
from backend.shared.content import extract_content
from backend.shared.errors import (
    ArchiveExecutionError, ConflictError, EpisodeDecisionError, EpisodeSummaryError, ModelCallError,
    ModelConfigurationError, NotFoundError, RoundSummaryError, StateSchemaError, StateScriptError, StateUpdateError, DefinitionTemplateError,
)
from backend.workflows.episode_decision import run_episode_decision
from backend.workflows.episode_summary import run_episode_summary
from backend.workflows.role_episode import run_role_episode
from backend.workflows.round_summary import run_round_summary
from backend.workflows.world_update import run_arbitration, run_role_update, run_world_update

STEP_ERRORS = (ConflictError, NotFoundError, StateSchemaError, StateScriptError, StateUpdateError,
               DefinitionTemplateError, RoundSummaryError,
               EpisodeDecisionError, EpisodeSummaryError, ModelCallError, ModelConfigurationError)


def read_progress(repository: Repository, chat_id: str, round_id: str) -> ArchiveProgress:
    repository.get(Chat, chat_id)
    record = repository.get_owned(Round, round_id, chat_id)
    state = repository.state_for_round(chat_id, round_id)
    episode = repository.episode_for_round(chat_id, round_id)
    return ArchiveProgress(round=RoundRead.of(record, state.content.get("世界") if state is not None else None),
                           state=StateRead.model_validate(state) if state is not None else None,
                           episode=EpisodeRead.model_validate(episode) if episode is not None else None)


def _run_remaining(database: Database, client: ModelClient, chat_id: str, round_id: str, step: str, *,
                   validator: StateValidator, round_recent_summaries: int) -> ArchiveProgress:
    try:
        while step != "complete":
            if step == "world_update":
                result = run_world_update(database, client, chat_id, round_id, validator=validator)
            elif step == "role_update":
                result = run_role_update(database, client, chat_id, round_id)
            elif step == "arbitration":
                result = run_arbitration(database, client, chat_id, round_id, validator=validator)
            elif step == "round_summary":
                result = run_round_summary(database, client, chat_id, round_id,
                                           recent_summaries=round_recent_summaries)
            elif step == "episode_decision":
                result = run_episode_decision(database, chat_id, round_id)
            elif step == "episode_summary":
                result = run_episode_summary(database, client, chat_id, round_id)
            elif step == "role_episode":
                result = run_role_episode(database, client, chat_id, round_id)
            else:
                raise ConflictError("未知归档步骤")
            # Follow only our successful result; never adopt another request's advanced step.
            step = result.archive_step
    except STEP_ERRORS as error:
        with database.read() as session:
            progress = read_progress(Repository(session), chat_id, round_id)
        raise ArchiveExecutionError(error, progress) from error
    with database.read() as session:
        return read_progress(Repository(session), chat_id, round_id)


def confirm_archive(database: Database, client: ModelClient, chat_id: str, confirmation: ArchiveConfirm, *,
                    validator: StateValidator = validate_state, round_recent_summaries: int = 3) -> ArchiveProgress:
    extract_content(confirmation.ai_output)
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        repository.get(Chat, chat_id)
        latest = repository.latest_round_header(chat_id)
        if (latest.id if latest is not None else None) != confirmation.based_on_round_id:
            raise ConflictError("确认所依据的回合已变化，请读取当前归档进度")
        if latest is not None and latest.archive_step != "complete":
            raise ConflictError("请先完成当前回合归档")
        character_id = repository.owner_id(chat_id, Character)
        repository.owner_id(chat_id, UserIdentity)
        if repository.latest_state(character_id) is None:
            raise ConflictError("聊天缺少初始或上一回合状态")
        instruction = directive(repository.get(Character, character_id).roles, confirmation.instruction,
                                confirmation.instruction_roles)
        round_id = repository.create_round(chat_id, confirmation.user_input, confirmation.ai_output, instruction).id
    return _run_remaining(database, client, chat_id, round_id, "world_update", validator=validator,
                          round_recent_summaries=round_recent_summaries)


def retry_archive(database: Database, client: ModelClient, chat_id: str, round_id: str, expected_step: str, *,
                  validator: StateValidator = validate_state, round_recent_summaries: int = 3) -> ArchiveProgress:
    with database.read() as session:
        repository = Repository(session)
        repository.get(Chat, chat_id)
        header = repository.round_header(chat_id, round_id)
        latest = repository.latest_round_header(chat_id)
        if latest is None or latest.id != round_id or header.archive_step == "complete":
            raise ConflictError("只能继续最新未完成的归档回合")
        if header.archive_step != expected_step:
            raise ConflictError("归档步骤已变化，请读取当前归档进度")
    return _run_remaining(database, client, chat_id, round_id, expected_step, validator=validator,
                          round_recent_summaries=round_recent_summaries)


def redo_archive(database: Database, client: ModelClient, chat_id: str, round_id: str, *,
                 validator: StateValidator = validate_state, round_recent_summaries: int = 3) -> ArchiveProgress:
    """Archive the latest completed round again from the world engine. If a step fails, the round gets back what
    it had saved and is complete again; the error still reaches the user."""
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        repository.get(Chat, chat_id)
        latest = repository.latest_round_header(chat_id)
        if latest is None or latest.id != round_id or latest.archive_step != "complete":
            raise ConflictError("只能重新归档已完成的最新回合")
        saved = repository.archived_results(round_id)
        repository.reopen(round_id)
    try:
        return _run_remaining(database, client, chat_id, round_id, "world_update", validator=validator,
                              round_recent_summaries=round_recent_summaries)
    except ArchiveExecutionError as failure:
        with database.transaction() as session:
            repository = ArchiveRepository(session)
            repository.restore(round_id, saved)
            progress = read_progress(repository, chat_id, round_id)
        raise ArchiveExecutionError(failure.cause, progress) from failure.cause
