"""A role's memory: the world layout, each item as this role has it.

Every round, a role has exactly one unit: the world's round where it was present, its own action where it was
absent. Its episodes share the world's ranges, so its layout is the world layout; only rendering differs:

    full round / summary n   present: the world's        absent: its action n
    episode e                present throughout: the world's      otherwise: its own episode e
"""

from dataclasses import dataclass
from itertools import groupby

from backend.modules.memory.render import render_episode, render_round
from backend.modules.memory.sources import MemorySources
from backend.modules.state.world import is_present
from backend.schemas.memory import EpisodeMemory, MemoryLayout


@dataclass(frozen=True)
class RoleSources:
    """One role's own records, addressed like the world's: actions by round number, episodes by position."""
    name: str
    actions: dict[int, str]
    episodes: dict[int, EpisodeMemory]


def absent_roles(roles: list[str], worlds: list[object]) -> list[str]:
    """The roles absent in at least one of these rounds (`世界` of each): they need their own episode."""
    return [name for name in roles if not all(is_present(world, name) for world in worlds)]


def _round(number: int, full: bool, sources: MemorySources, role: RoleSources, user_name: str):
    """(is a full round, text), or None for an absent round with no action (history before role memory)."""
    record = sources.rounds[number]
    if not is_present(record.world, role.name):
        return (False, role.actions[number]) if number in role.actions else None
    return (True, render_round(record, user_name)) if full else (False, record.summary or "")


def _episode(number: int, sources: MemorySources, role: RoleSources, user_name: str) -> list:
    episode = sources.episodes[number]
    rounds = range(episode.start_round_no, episode.end_round_no + 1)
    if all(is_present(sources.rounds[n].world, role.name) for n in rounds):
        return [(False, render_episode(episode))]
    if number in role.episodes:
        return [(False, render_episode(role.episodes[number]))]
    # An episode from before role memory: the role's units one by one.
    return [_round(n, False, sources, role, user_name) for n in rounds]


def render_role(layout: MemoryLayout, sources: MemorySources, role: RoleSources, user_name: str) -> str:
    """Lines sit together; blank lines set each full round apart."""
    items = []
    for segment in layout.memory:
        for number in segment.numbers:
            if segment.kind == "episode":
                items += _episode(number, sources, role, user_name)
            else:
                items.append(_round(number, segment.kind == "round", sources, role, user_name))
    items += [_round(number, True, sources, role, user_name) for number in layout.recent_rounds]
    blocks = []
    for is_round, group in groupby((item for item in items if item is not None), key=lambda item: item[0]):
        texts = [text for _, text in group]
        if is_round:
            blocks.extend(texts)
        else:
            blocks.append("\n".join(texts))
    return "\n\n".join(blocks)
