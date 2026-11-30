"""The world card's roster, and the system fields every role's top-level state object carries."""

from copy import deepcopy

from backend.modules.state.world import parse_date

PRESENT, ACTIONS, MEMORIES = "在场", "行动", "记忆"
# Written by the engine itself: presence by the main-timeline model, actions and memories by code.
SYSTEM_FIELDS = (PRESENT, ACTIONS, MEMORIES)
MEMORY_DATE, MEMORY_TEXT, MEMORY_IMPORTANT = "日期", "内容", "重要"


def _check_memory(item) -> None:
    if (not isinstance(item, dict) or set(item) != {MEMORY_DATE, MEMORY_TEXT, MEMORY_IMPORTANT}
            or not isinstance(item[MEMORY_TEXT], str) or not isinstance(item[MEMORY_IMPORTANT], bool)):
        raise ValueError(f"{MEMORIES} 的每一项必须恰好包含 {MEMORY_DATE}、{MEMORY_TEXT}、{MEMORY_IMPORTANT}")
    parse_date(item[MEMORY_DATE])


def with_roles(state: dict, roles: list[str]) -> dict:
    """Fill each role's missing system fields with their empty values, then check them. Raises ValueError."""
    result = deepcopy(state)
    for name in roles:
        field = result.get(name)
        if not isinstance(field, dict):
            raise ValueError(f"主要角色「{name}」在状态中必须是对象")
        field.setdefault(PRESENT, False)
        field.setdefault(ACTIONS, [])
        field.setdefault(MEMORIES, [])
        if not isinstance(field[PRESENT], bool):
            raise ValueError(f"{name}.{PRESENT} 必须是布尔值")
        if not isinstance(field[ACTIONS], list) or not all(isinstance(item, str) for item in field[ACTIONS]):
            raise ValueError(f"{name}.{ACTIONS} 必须是字符串列表")
        if not isinstance(field[MEMORIES], list):
            raise ValueError(f"{name}.{MEMORIES} 必须是列表")
        try:
            for item in field[MEMORIES]:
                _check_memory(item)
        except ValueError as error:
            raise ValueError(f"{name}.{error}") from None
    return result
