from pydantic import JsonValue

from backend.schemas.common import Contract, NonnegativeInt


class StateReplace(Contract):
    content: dict[str, JsonValue]


class StateDisplaySchema(Contract):
    # JSON Schema of the chat's state Schema; display hints sit in each field's `display`.
    json_schema: dict[str, JsonValue] | None


class StateHistoryEntry(Contract):
    # The opening state is round 0.
    round_no: NonnegativeInt
    content: dict[str, JsonValue]
