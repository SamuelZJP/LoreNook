"""Each role absent in some round of the episode this round created gets its own episode over the same range,
all at once. Results are kept one by one in `archive_parts` until all are saved together, so a retry asks
only the roles that failed."""

from backend.llm.client import ModelClient
from backend.llm.recording import recorded_workflow
from backend.modules.episode_summary.generate import generate_role_episode
from backend.modules.memory.role import absent_roles
from backend.modules.models.service import ModelService
from backend.modules.state.world import is_present
from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.repository.models import Character, Round, UserIdentity
from backend.repository.queries import Repository
from backend.schemas.episode_summary import RoleEpisodeContext, RoleEpisodeResult, RoleEpisodeUnit
from backend.shared.errors import ConflictError, EpisodeSummaryError
from backend.workflows.archive_step import run_archive_step, run_each

STEP = "role_episode"
CHANGED = "角色情节生成期间输入已变化，请重新执行当前步骤"


class _Episode:
    """The episode this round created, its rounds with their states, and the roles that need their own."""

    def __init__(self, repository: Repository, chat_id: str, round_id: str):
        record = repository.get_owned(Round, round_id, chat_id)
        latest = repository.latest_round_header(chat_id)
        if latest is None or latest.id != round_id or record.archive_step != STEP:
            raise ConflictError(f"只能对最新回合的 {STEP} 步骤执行")
        episode = repository.episode_for_round(chat_id, round_id)
        if episode is None:
            raise ConflictError("本回合没有情节")
        start = repository.round_header(chat_id, episode.start_round_id).round_no
        end = repository.round_header(chat_id, episode.end_round_id).round_no
        self.rounds = repository.rounds_in_range(chat_id, start, end)
        states = {state.round_id: state.content for state in
                  repository.states_for_rounds(chat_id, [record.id for record in self.rounds])}
        if len(states) != len(self.rounds):
            raise ConflictError("情节范围内缺少对应回合的状态")
        self.states = [states[record.id] for record in self.rounds]
        character = repository.get(Character, repository.owner_id(chat_id, Character))
        self.roles = absent_roles(list(character.roles), [state.get("世界") for state in self.states])
        self.parts = repository.archive_parts(round_id)


def _context(repository: Repository, chat_id: str, round_id: str, name: str) -> RoleEpisodeContext:
    episode = _Episode(repository, chat_id, round_id)
    actions = repository.role_actions(chat_id, name)
    units = []
    for record, state in zip(episode.rounds, episode.states):
        if is_present(state.get("世界"), name):
            units.append(RoleEpisodeUnit(kind="scene", text=record.summary or ""))
        elif record.id in actions:
            units.append(RoleEpisodeUnit(kind="action", text=actions[record.id]))
    identity = repository.get(UserIdentity, repository.owner_id(chat_id, UserIdentity))
    return RoleEpisodeContext(
        chat_id=chat_id, round_id=round_id, role=name, user_name=identity.name,
        units=[unit for unit in units if unit.text.strip()],
        states=[episode.states[0], episode.states[-1]],
        connection=ModelService(repository, chat_id).for_purpose("episode_summary"),
    )


def _pending(repository: Repository, chat_id: str, round_id: str) -> list[str]:
    episode = _Episode(repository, chat_id, round_id)
    return [name for name in episode.roles if name not in episode.parts]


@recorded_workflow(STEP)
def run_role_episode(database: Database, client: ModelClient, chat_id: str, round_id: str) -> RoleEpisodeResult:
    with database.read() as session:
        pending = _pending(Repository(session), chat_id, round_id)

    def one(name: str) -> None:
        def save(repository: ArchiveRepository, generated):
            repository.save_part(round_id, STEP, name, generated.model_dump(mode="json"))
        run_archive_step(database, round_id=round_id, step=STEP,
                         load=lambda repository: _context(repository, chat_id, round_id, name),
                         generate=lambda context: generate_role_episode(context, client), save=save,
                         failures=(), changed_message=CHANGED)

    run_each(database, round_id=round_id, step=STEP, names=pending, one=one, failures=(EpisodeSummaryError,),
             error=EpisodeSummaryError)
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        episode = _Episode(repository, chat_id, round_id)
        if any(name not in episode.parts for name in episode.roles):
            raise ConflictError(CHANGED)
        repository.save_role_episodes(round_id, {name: (episode.parts[name]["title"], episode.parts[name]["summary"])
                                                 for name in episode.roles})
    return RoleEpisodeResult(chat_id=chat_id, round_id=round_id)
