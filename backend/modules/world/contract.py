"""The world card's roster in the state: every role has its own object, and `世界.在场` says who was in the
main timeline. A role's object has no system fields; it belongs wholly to the role."""

from copy import deepcopy

from backend.modules.state.world import PRESENT, is_present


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
        if not isinstance(presence[name], bool):
            raise ValueError(f"世界.{PRESENT}.{name} 必须是布尔值")
    return result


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
