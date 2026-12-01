"""The date and place line above a stored summary, decided from the world state instead of by the model."""

from collections.abc import Mapping


def _field(state: Mapping, key: str) -> str:
    world = state.get("世界")
    value = world.get(key) if isinstance(world, Mapping) else None
    return value if isinstance(value, str) else ""


def round_header(state: Mapping) -> str:
    """`2026-10-20—09:30—教室` from the state the round ended with; missing parts are left out."""
    return "—".join(part for part in (_field(state, "日期"), _field(state, "时间"), _field(state, "地点")) if part)


def episode_header(states: list[Mapping]) -> str:
    """`2026-10-20—2026-10-21—教室、操场`: the dates the rounds ended on, then each place in order of first
    appearance. One date when the episode stays within a day."""
    dates = list(dict.fromkeys(day for day in (_field(states[0], "日期"), _field(states[-1], "日期")) if day))
    places = list(dict.fromkeys(place for state in states if (place := _field(state, "地点"))))
    return "—".join([*dates, *(["、".join(places)] if places else [])])


def with_header(header: str, body: str) -> str:
    return f"{header}\n{body.strip()}" if header else body.strip()
