"""Contracts of the world engine: per-role plans and what each engine step reads."""

from pydantic import Field, JsonValue

from backend.schemas.catalog import DefinitionRead
from backend.schemas.common import Contract, NonnegativeInt
from backend.schemas.models import ModelConnection


class RoleTurn(Contract):
    name: str
    # In the main timeline at some point of the round (世界.在场 after the main-timeline update).
    present: bool
    # The round's time span as a header: from the state before it to the main timeline's new time.
    span: str


class Directive(Contract):
    """The user's temporary instruction for some main roles this round, which each of them and the arbiter see as
    that role's plan."""
    text: str
    roles: list[str]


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
    # The state after the main-timeline update; the role's object in it is where it starts.
    state: dict[str, JsonValue]
    definitions: list[DefinitionRead]
    # The role's own reference and update rules for its variables.
    reference: str = ""
    update_rules: str = ""
    # Its memory: the world layout, each item as this role has it.
    memory: str
    round: RoundText
    # The temporary instruction when this role is in its scope.
    plan: str = ""
    names: EngineNames
    connection: ModelConnection


class RoleResult(Contract):
    field: dict[str, JsonValue]
    # The action's text when the role was absent; its header is added when it is saved.
    action: str | None = None
    skipped_operations: NonnegativeInt = 0


class ArbiterContext(Contract):
    chat_id: str
    round_id: str
    round: RoundText
    previous: dict[str, JsonValue]
    candidate: dict[str, JsonValue]
    # Each absent role's action this round, and the time span they cover.
    actions: dict[str, str]
    span: str
    roles: list[str]
    # The roles' own entries, and each role's reference for its variables.
    definitions: list[DefinitionRead] = Field(default_factory=list)
    references: dict[str, str] = Field(default_factory=dict)
    directive: Directive | None = None
    names: EngineNames
    connection: ModelConnection


class Arbitration(Contract):
    state: dict[str, JsonValue]
    # Each absent role's action, as the arbiter left it.
    actions: dict[str, str]
    skipped: NonnegativeInt = 0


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
