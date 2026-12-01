"""What each role does this round, decided as plain data before any prompt is written."""

from backend.modules.world.contract import present
from backend.schemas.world import RoleTurn
from backend.shared.summary_header import span_header


def plan_role(name: str, previous: dict, current: dict) -> RoleTurn:
    """`previous` is the state before the round, `current` the state after the main-timeline update.
    A present role lived the round in the main timeline; an absent one lived its own time and writes an action."""
    return RoleTurn(name=name, present=present(current, name), span=span_header(previous, current))
