"""Contracts of the world engine: per-role plans and what each engine step reads."""

from pydantic import Field, JsonValue

from backend.schemas.catalog import DefinitionRead
from backend.schemas.common import Contract, NonnegativeInt
from backend.schemas.models import ModelConnection


class TimeSpan(Contract):
    """From the state before the round to the state after the main-timeline update."""
    start_date: str
    start_time: str
    end_date: str
    end_time: str


class RoleTurn(Contract):
    name: str
    present_before: bool
    present_after: bool
    # Outside the main timeline for at least part of the round, so it lives its own time.
    acts: bool
    # Its action log becomes memories dated `log_date`.
    consolidate: bool
    log_date: str
    span: TimeSpan

    @property
    def sees_round(self) -> bool:
        return self.present_before or self.present_after


class RoundText(Contract):
    user_name: str
    user_input: str
    # The `<content>` body only.
    content: str


class EngineNames(Contract):
    user_name: str
    character_name: str


class WorldContext(Contract):
    chat_id: str
    round_id: str
    round_no: int
    round: RoundText
    state: dict[str, JsonValue]
    roles: list[str]
    world_definitions: list[DefinitionRead]
    user_definitions: list[DefinitionRead]
    reference: str
    update_rules: str
    # The latest round summaries before this round, oldest first.
    summaries: list[str] = Field(default_factory=list)
    names: EngineNames
    connection: ModelConnection


class RoleContext(Contract):
    chat_id: str
    round_id: str
    turn: RoleTurn
    # The state after the main-timeline update; the role's field in it is where it starts.
    state: dict[str, JsonValue]
    definitions: list[DefinitionRead]
    # Its own memory: main-timeline history it was part of, merged with its consolidated memories.
    memory: str
    round: RoundText | None
    memory_limit: NonnegativeInt
    names: EngineNames
    connection: ModelConnection


class RoleResult(Contract):
    field: dict[str, JsonValue]
    # What it did this round, for the arbiter.
    actions: list[str] = Field(default_factory=list)
    skipped_operations: NonnegativeInt = 0


class ArbiterContext(Contract):
    chat_id: str
    round_id: str
    round: RoundText
    previous: dict[str, JsonValue]
    candidate: dict[str, JsonValue]
    actions: dict[str, list[str]]
    world_definitions: list[DefinitionRead]
    names: EngineNames
    connection: ModelConnection


class FinalChecks(Contract):
    """Applied to the state an engine step saves for the round."""
    schema_source: str
    script_source: str = ""
    # Earlier snapshots, oldest first, ending with the previous state: [{"round_no": n, "state": {...}}].
    history: list[dict[str, JsonValue]] = Field(default_factory=list)
    roles: list[str]


class WorldStepContext(Contract):
    world: WorldContext
    checks: FinalChecks


class ArbiterStepContext(Contract):
    arbiter: ArbiterContext
    checks: FinalChecks


class EngineStepResult(Contract):
    chat_id: str
    round_id: str
    archive_step: str
