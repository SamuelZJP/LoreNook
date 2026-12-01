"""Which state paths each engine model may write. Operations outside their scope are skipped."""

from collections.abc import Callable


def _tokens(path) -> list[str] | None:
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    return [token.replace("~1", "/").replace("~0", "~") for token in path[1:].split("/")]


def world_scope(roles: list[str]) -> Callable[[list[str]], bool]:
    """Everything outside the roles' objects, `世界.在场` included."""
    return lambda tokens: tokens[0] not in roles


def role_scope(name: str) -> Callable[[list[str]], bool]:
    """Inside the role's own object."""
    return lambda tokens: tokens[0] == name and len(tokens) >= 2


def roles_scope(roles: list[str]) -> Callable[[list[str]], bool]:
    """Inside any role's object: the arbiter never decides the world."""
    return lambda tokens: tokens[0] in roles and len(tokens) >= 2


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
