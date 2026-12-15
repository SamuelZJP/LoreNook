"""A role's memory: the world layout, each item as this role has it.

Every round, a role has exactly one unit: the world's round where it was present, its own action where it was
absent. Its episodes share the world's ranges, so its layout is the world layout; only the items differ:

    full round / summary n   present: the world's        absent: its action n
    episode e                present throughout: the world's      otherwise: its own episode e

Writing gets only what a role has beyond the world's memory, its time away, on the same layout: its actions;
for an episode, its own where absent throughout, its off-screen one where also present, or else its actions.
"""

from dataclasses import dataclass, field
from itertools import groupby

from backend.modules.memory.render import render_episode, render_round
from backend.modules.memory.sources import MemorySources
from backend.modules.state.world import is_present
from backend.schemas.memory import (
    ActionMemory, EpisodeMemory, FullRoundMemory, MemoryLayout, RoundSummaryMemory,
)


@dataclass(frozen=True)
class RoleSources:
    """One role's own records, addressed like the world's: actions by round number, episodes by position."""
    name: str
    actions: dict[int, ActionMemory]
    episodes: dict[int, EpisodeMemory]
    offscreen: dict[int, EpisodeMemory] = field(default_factory=dict)


def absent_roles(roles: list[str], worlds: list[object]) -> list[str]:
    """The roles absent in at least one of these rounds (`世界` of each): they need their own episode."""
    return [name for name in roles if not all(is_present(world, name) for world in worlds)]


def _round(number: int, full: bool, sources: MemorySources, role: RoleSources) -> list:
    """The role's unit for a round; nothing for an absent round without an action (history before role memory)."""
    record = sources.rounds[number]
    if not is_present(record.world, role.name):
        return [role.actions[number]] if number in role.actions else []
    if full:
        return [FullRoundMemory(id=record.id, round_no=number, user_input=record.user_input, ai_output=record.ai_output)]
    return [RoundSummaryMemory(id=record.id, round_no=number, summary=record.summary or "")]


def _episode(number: int, sources: MemorySources, role: RoleSources) -> list:
    episode = sources.episodes[number]
    rounds = range(episode.start_round_no, episode.end_round_no + 1)
    if all(is_present(sources.rounds[n].world, role.name) for n in rounds):
        return [episode]
    if number in role.episodes:
        return [role.episodes[number]]
    # An episode from before role memory: the role's units one by one.
    return [item for n in rounds for item in _round(n, False, sources, role)]


def role_items(layout: MemoryLayout, sources: MemorySources, role: RoleSources) -> list:
    """The role's memory items, oldest first, the recent rounds included."""
    items = []
    for segment in layout.memory:
        for number in segment.numbers:
            items += (_episode(number, sources, role) if segment.kind == "episode"
                      else _round(number, segment.kind == "round", sources, role))
    for number in layout.recent_rounds:
        items += _round(number, True, sources, role)
    return items


def _away(numbers: range | list[int], sources: MemorySources, role: RoleSources) -> list:
    return [role.actions[n] for n in numbers if not is_present(sources.rounds[n].world, role.name) and n in role.actions]


def _away_episode(number: int, sources: MemorySources, role: RoleSources) -> list:
    episode = sources.episodes[number]
    rounds = range(episode.start_round_no, episode.end_round_no + 1)
    present = [is_present(sources.rounds[n].world, role.name) for n in rounds]
    if all(present):
        return []
    if not any(present) and number in role.episodes:
        return [role.episodes[number]]
    if any(present) and number in role.offscreen:
        return [role.offscreen[number]]
    return _away(rounds, sources, role)


def away_items(layout: MemoryLayout, sources: MemorySources, role: RoleSources) -> list:
    """What the role has beyond the world's memory, oldest first: its time away, for writing."""
    items = []
    for segment in layout.memory:
        for number in segment.numbers:
            items += (_away_episode(number, sources, role) if segment.kind == "episode"
                      else _away([number], sources, role))
    return items + _away(layout.recent_rounds, sources, role)


def render_role(items: list, sources: MemorySources, user_name: str) -> str:
    """For the role model. Lines sit together; blank lines set each full round apart."""
    blocks = []
    for is_round, group in groupby(items, key=lambda item: item.kind == "round"):
        if is_round:
            blocks.extend(render_round(sources.rounds[item.round_no], user_name) for item in group)
        else:
            blocks.append("\n".join(render_episode(item) if item.kind == "episode" else item.summary for item in group))
    return "\n\n".join(blocks)
