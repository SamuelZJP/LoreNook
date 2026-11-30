"""What each role does this round, decided as plain data before any prompt is written."""

from backend.modules.world.contract import ACTIONS, PRESENT
from backend.schemas.world import RoleTurn, TimeSpan


def time_span(previous: dict, current: dict) -> TimeSpan:
    before, after = previous["世界"], current["世界"]
    return TimeSpan(start_date=before["日期"], start_time=before["时间"], end_date=after["日期"], end_time=after["时间"])


def plan_role(name: str, previous: dict, current: dict) -> RoleTurn:
    """`previous` is the state before the round, `current` the state after the main-timeline update."""
    before, after = previous[name][PRESENT], current[name][PRESENT]
    span = time_span(previous, current)
    entering = not before and after
    return RoleTurn(
        name=name, present_before=before, present_after=after,
        # A role in the main timeline the whole round has no time of its own: its sub-timeline is frozen.
        acts=not (before and after),
        # The day's actions become memories when the date moves on, and when the role enters the main timeline.
        consolidate=bool(previous[name][ACTIONS]) and (span.start_date != span.end_date or entering),
        log_date=span.start_date, span=span,
    )
