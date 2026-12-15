from datetime import datetime
from typing import Literal

from pydantic import Field, JsonValue

from backend.schemas.chats import StateRead
from backend.schemas.common import Contract, Name
from backend.schemas.episode_summary import EpisodeRead

PendingStep = Literal["world_update", "role_update", "arbitration", "round_summary", "episode_decision",
                      "episode_summary", "role_episode"]
ArchiveStep = Literal["world_update", "role_update", "arbitration", "round_summary", "episode_decision",
                      "episode_summary", "role_episode", "complete"]
# Steps before the round's state is saved.
ENGINE_STEPS = ("world_update", "role_update", "arbitration")


class ArchiveConfirm(Contract):
    user_input: str
    ai_output: Name
    based_on_round_id: str | None
    # The temporary instruction as it stands at confirmation, for the listed main roles' turn this round.
    instruction: str = ""
    instruction_roles: list[str] = Field(default_factory=list)


class ArchiveRetry(Contract):
    expected_step: PendingStep


class ArchivedEpisode(Contract):
    start_round_id: str
    end_round_id: str
    title: str
    summary: str
    # Each role's own episode over the same range, as (title, summary), for a role absent somewhere in it.
    role_episodes: dict[str, tuple[str, str]] = Field(default_factory=dict)
    # Off-screen episodes, the same way: only the time away, for writing.
    offscreen_episodes: dict[str, tuple[str, str]] = Field(default_factory=dict)


class ArchivedResults(Contract):
    """Everything a completed archive saved for its round, as plain data."""
    state: dict[str, JsonValue]
    # Each absent role's action, header included.
    actions: dict[str, str] = Field(default_factory=dict)
    summary: str
    # The episode the round created, if its decision required one.
    episode: ArchivedEpisode | None = None


class RoundScene(Contract):
    """When and where a round ended, from `世界` of its state. Missing or non-text fields are empty."""
    date: str = ""
    time: str = ""
    place: str = ""

    @classmethod
    def from_world(cls, world: object) -> "RoundScene | None":
        if not isinstance(world, dict):
            return None
        def text(key: str) -> str:
            value = world.get(key)
            return value if isinstance(value, str) else ""
        return cls(date=text("日期"), time=text("时间"), place=text("地点"))


class RoundRead(Contract):
    id: str
    chat_id: str
    round_no: int
    user_input: str
    ai_output: str
    summary: str | None
    archive_step: ArchiveStep
    archive_error: str | None
    episode_required: bool | None
    episode_start_round_id: str | None
    episode_end_round_id: str | None
    created_at: datetime
    # Absent until the round's state update has run.
    scene: RoundScene | None = None

    @classmethod
    def of(cls, record, world: object) -> "RoundRead":
        return cls.model_validate(record).model_copy(update={"scene": RoundScene.from_world(world)})


class ArchiveProgress(Contract):
    round: RoundRead
    state: StateRead | None
    episode: EpisodeRead | None
