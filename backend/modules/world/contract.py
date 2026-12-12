"""The world card's roster in the state: every role has its own object, and `世界.在场` says who was in the
main timeline. Presence is decided afresh every round: the main timeline starts from every role pending and
must settle each one. A role's object has no system fields; it belongs wholly to the role. A temporary instruction
reaches roles of the card only."""

from copy import deepcopy

from backend.modules.state.world import PRESENT, is_present, validate_world
from backend.schemas.world import Directive
from backend.shared.errors import ConflictError

# What the main timeline sees for every role's presence before it decides; left over, it is an error.
PENDING = "待定"


def with_roles(state: dict, roles: list[str]) -> dict:
    """Fill each role's missing presence with false, then check the roster. Raises ValueError."""
    result = deepcopy(state)
    for name in roles:
        if not isinstance(result.get(name), dict):
            raise ValueError(f"主要角色「{name}」在状态中必须是对象")
    world = result.get("世界")
    if not isinstance(world, dict):
        raise ValueError("世界 必须存在且为对象")
    if not roles and PRESENT not in world:
        return result
    presence = world.setdefault(PRESENT, {})
    if not isinstance(presence, dict):
        raise ValueError(f"世界.{PRESENT} 必须是对象")
    unknown = sorted(set(presence) - set(roles))
    if unknown:
        raise ValueError(f"世界.{PRESENT} 含有不在主要角色表中的名字：{'、'.join(unknown)}")
    for name in roles:
        presence.setdefault(name, False)
        if presence[name] == PENDING:
            raise ValueError(f"世界.{PRESENT}.{name} 仍为{PENDING}，必须判定为 true 或 false")
        if not isinstance(presence[name], bool):
            raise ValueError(f"世界.{PRESENT}.{name} 必须是布尔值")
    return result


def pending(state: dict, roles: list[str]) -> dict:
    """The state the main timeline starts from: every role's presence pending, so nothing is carried over from
    the previous round. A card without roles has no presence."""
    result = deepcopy(state)
    if roles and isinstance(result.get("世界"), dict):
        result["世界"][PRESENT] = {name: PENDING for name in roles}
    return result


def _moment(state: dict) -> str:
    world = state["世界"]
    return f"{world['日期']} {world['时间']}"


def moved_on(previous: dict, state: dict) -> None:
    """The story always flows, by a minute at least: the main timeline's new time is later than the previous one.
    `state` holds a valid `世界.日期` and `世界.时间`, so its text orders like the moment; a previous state without
    them (legacy data) has no time to compare. Raises ValueError."""
    try:
        validate_world(previous)
    except ValueError:
        return
    before, after = _moment(previous), _moment(state)
    if after <= before:
        raise ValueError(f"世界时间必须晚于上一状态（{before} → {after}）")


def directive(roles: list[str], text: str, chosen: list[str]) -> Directive | None:
    """A temporary instruction as the round keeps it: only when it reaches some role, its roles in the card's
    order. Raises ConflictError for a name that is not a role of the card."""
    unknown = sorted(set(chosen) - set(roles))
    if unknown:
        raise ConflictError(f"临时指令的角色不在世界卡中：{'、'.join(unknown)}")
    if not text.strip() or not chosen:
        return None
    return Directive(text=text.strip(), roles=[name for name in roles if name in chosen])


def present(state: dict, name: str) -> bool:
    return is_present(state.get("世界"), name)


def seen_by(state: dict, name: str) -> dict:
    """The state a role's entries are rendered against for the engine: a role is always present to itself, so
    entries trimmed for writing while it is absent stay whole for the role and the arbiter."""
    result = deepcopy(state)
    world = result.get("世界")
    if isinstance(world, dict) and isinstance(world.get(PRESENT), dict):
        world[PRESENT][name] = True
    return result
