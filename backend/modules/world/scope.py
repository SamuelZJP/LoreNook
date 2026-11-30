"""Which state paths each engine model may write. Operations outside their scope are skipped."""

from collections.abc import Callable

from backend.modules.world.contract import PRESENT, SYSTEM_FIELDS


def _tokens(path) -> list[str] | None:
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    return [token.replace("~1", "/").replace("~0", "~") for token in path[1:].split("/")]


def world_scope(roles: list[str]) -> Callable[[list[str]], bool]:
    """Everything outside the roles, plus each role's presence."""
    return lambda tokens: tokens[0] not in roles or tokens[1:] == [PRESENT]


def role_scope(name: str) -> Callable[[list[str]], bool]:
    """Inside the role's own object, except its system fields."""
    return lambda tokens: tokens[0] == name and len(tokens) >= 2 and tokens[1] not in SYSTEM_FIELDS


def within(operations: list, scope: Callable[[list[str]], bool]) -> tuple[list, int]:
    """The operations inside `scope` (malformed ones are kept for the patch to skip), and how many were dropped."""
    kept = []
    for operation in operations:
        path = operation.get("path") if isinstance(operation, dict) else None
        tokens = _tokens(path)
        # Replacing the whole state is never inside a limited scope.
        if path == "" or (tokens is not None and not scope(tokens)):
            continue
        kept.append(operation)
    return kept, len(operations) - len(kept)
