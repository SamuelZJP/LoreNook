"""Each role absent in some round of the episode this round created gets its own episode over the same range,
all at once. A role also present there, absent from more rounds than the chat's raw action limit, gets an
off-screen episode too: the same prompt, given only its actions, for writing. Results are kept one by one in
`archive_parts` until all are saved together, so a retry asks only the ones that failed."""

from backend.llm.client import ModelClient
from backend.llm.recording import recorded_workflow
from backend.modules.episode_summary.generate import generate_role_episode
from backend.modules.memory.role import absent_roles
from backend.modules.models.service import ModelService
from backend.modules.state.world import is_present
from backend.repository.archive import ArchiveRepository
from backend.repository.database import Database
from backend.repository.models import Character, Chat, Round, UserIdentity
from backend.repository.queries import Repository
from backend.schemas.episode_summary import RoleEpisodeContext, RoleEpisodeResult, RoleEpisodeUnit
from backend.shared.errors import ConflictError, EpisodeSummaryError
from backend.workflows.archive_step import run_archive_step, run_each

STEP = "role_episode"
CHANGED = "角色情节生成期间输入已变化，请重新执行当前步骤"
OFFSCREEN = "场外："  # Part key prefix of an off-screen episode; a bare role name is its own episode.


class _Episode:
    """The episode this round created, its rounds with their states, and the episodes its roles need."""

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
        before = repository.states_before(character.id, start, 1)
        # The state each round started from: an action's time span begins there.
        self.starts = [before[0][1] if before else self.states[0], *self.states[:-1]]
        worlds = [state.get("世界") for state in self.states]
        self.roles = absent_roles(list(character.roles), worlds)
        limit = repository.get(Chat, chat_id).raw_action_limit
        self.offscreen = [name for name in self.roles if any(is_present(world, name) for world in worlds)
                          and len(self.actions(repository, chat_id, name)) > limit]
        self.parts = repository.archive_parts(round_id)

    def actions(self, repository: Repository, chat_id: str, name: str) -> list[int]:
        """Positions of the rounds the role was absent from that have its action."""
        actions = repository.role_actions(chat_id, name)
        return [index for index, (record, state) in enumerate(zip(self.rounds, self.states))
                if not is_present(state.get("世界"), name) and actions.get(record.id, "").strip()]

    def keys(self) -> list[str]:
        return [*self.roles, *(OFFSCREEN + name for name in self.offscreen)]


def _context(repository: Repository, chat_id: str, round_id: str, key: str) -> RoleEpisodeContext:
    episode = _Episode(repository, chat_id, round_id)
    offscreen = key.startswith(OFFSCREEN)
    name = key.removeprefix(OFFSCREEN) if offscreen else key
    actions = repository.role_actions(chat_id, name)
    if offscreen:
        # Only its time away; the dates are those of its actions' time spans.
        positions = episode.actions(repository, chat_id, name)
        units = [RoleEpisodeUnit(kind="action", text=actions[episode.rounds[index].id]) for index in positions]
        states = [episode.starts[positions[0]], episode.states[positions[-1]]] if positions else []
    else:
        units = []
        for record, state in zip(episode.rounds, episode.states):
            if is_present(state.get("世界"), name):
                units.append(RoleEpisodeUnit(kind="scene", text=record.summary or ""))
            elif record.id in actions:
                units.append(RoleEpisodeUnit(kind="action", text=actions[record.id]))
        states = [episode.states[0], episode.states[-1]]
    identity = repository.get(UserIdentity, repository.owner_id(chat_id, UserIdentity))
    return RoleEpisodeContext(
        chat_id=chat_id, round_id=round_id, role=name, user_name=identity.name,
        units=[unit for unit in units if unit.text.strip()], states=states,
        connection=ModelService(repository, chat_id).for_purpose("episode_summary"),
    )


def _pending(repository: Repository, chat_id: str, round_id: str) -> list[str]:
    episode = _Episode(repository, chat_id, round_id)
    return [key for key in episode.keys() if key not in episode.parts]


@recorded_workflow(STEP)
def run_role_episode(database: Database, client: ModelClient, chat_id: str, round_id: str) -> RoleEpisodeResult:
    with database.read() as session:
        pending = _pending(Repository(session), chat_id, round_id)

    def one(key: str) -> None:
        def save(repository: ArchiveRepository, generated):
            repository.save_part(round_id, STEP, key, generated.model_dump(mode="json"))
        run_archive_step(database, round_id=round_id, step=STEP,
                         load=lambda repository: _context(repository, chat_id, round_id, key),
                         generate=lambda context: generate_role_episode(context, client), save=save,
                         failures=(), changed_message=CHANGED)

    run_each(database, round_id=round_id, step=STEP, names=pending, one=one, failures=(EpisodeSummaryError,),
             error=EpisodeSummaryError)
    with database.transaction() as session:
        repository = ArchiveRepository(session)
        episode = _Episode(repository, chat_id, round_id)
        if any(key not in episode.parts for key in episode.keys()):
            raise ConflictError(CHANGED)

        def saved(key: str) -> tuple[str, str]:
            return episode.parts[key]["title"], episode.parts[key]["summary"]

        repository.save_role_episodes(round_id, {name: saved(name) for name in episode.roles},
                                      {name: saved(OFFSCREEN + name) for name in episode.offscreen})
    return RoleEpisodeResult(chat_id=chat_id, round_id=round_id)
