"""Apply a role's patch to its own object."""

from copy import deepcopy

from backend.modules.state.patch import apply_operations
from backend.modules.world.scope import role_scope, within


def apply_role(field: dict, name: str, operations: list) -> tuple[dict, int]:
    """The role's new object and how many operations were skipped."""
    kept, outside = within(operations, role_scope(name))
    patched, skipped = apply_operations({name: deepcopy(field)}, kept)
    result = patched[name] if isinstance(patched.get(name), dict) else deepcopy(field)
    return result, outside + skipped
