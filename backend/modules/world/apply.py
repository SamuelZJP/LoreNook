"""Apply a role's answer to its field: consolidation, forgetting and new actions are decided here, by code."""

from copy import deepcopy

from backend.modules.state.patch import apply_operations
from backend.modules.world.contract import ACTIONS, MEMORIES, MEMORY_DATE, MEMORY_IMPORTANT, MEMORY_TEXT, PRESENT
from backend.modules.world.scope import role_scope, within
from backend.schemas.world import RoleTurn


def forget(memories: list[dict], limit: int) -> list[dict]:
    """Important memories stay; of the others, only the newest `limit` do."""
    unimportant = [index for index, item in enumerate(memories) if not item[MEMORY_IMPORTANT]]
    dropped = set(unimportant[:max(0, len(unimportant) - limit)])
    return [item for index, item in enumerate(memories) if index not in dropped]


def apply_role(field: dict, turn: RoleTurn, *, actions: list[str], events: list[tuple[str, bool]],
               operations: list, memory_limit: int) -> tuple[dict, int]:
    """The role's new field and how many operations were skipped."""
    kept, outside = within(operations, role_scope(turn.name))
    patched, skipped = apply_operations({turn.name: deepcopy(field)}, kept)
    result = patched[turn.name] if isinstance(patched.get(turn.name), dict) else deepcopy(field)
    # System fields always come from the engine, whatever the patch did.
    result[MEMORIES] = deepcopy(field[MEMORIES])
    result[ACTIONS] = [] if turn.consolidate else list(field[ACTIONS])
    if turn.consolidate:
        result[MEMORIES] += [{MEMORY_DATE: turn.log_date, MEMORY_TEXT: text, MEMORY_IMPORTANT: important}
                             for text, important in events]
    result[MEMORIES] = forget(result[MEMORIES], memory_limit)
    if turn.acts:
        result[ACTIONS] += actions
    result[PRESENT] = field[PRESENT]
    return result, outside + skipped
