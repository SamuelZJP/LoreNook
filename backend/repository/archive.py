"""Atomic persistence primitives for the future archive workflow.

Call each operation in a fresh Database.transaction(), after model work completes.
No operation commits or calls a model. Repeated/stale step results are rejected.
"""

from copy import deepcopy
from typing import Any

from sqlalchemy import select

from backend.repository.models import ArchivePart, Character, Chat, Episode, RoleAction, RoleEpisode, Round, StateSnapshot
from backend.repository.queries import Repository
from backend.schemas.archive import ArchivedEpisode, ArchivedResults
from backend.schemas.world import Directive
from backend.shared.errors import ConflictError


class ArchiveRepository(Repository):
    def create_round(self, chat_id: str, user_input: str, ai_output: str, directive: Directive | None = None) -> Round:
        self.get(Chat, chat_id)
        latest = self.latest_round(chat_id)
        if latest is not None and latest.archive_step != "complete":
            raise ConflictError("Finish the current archive before creating another round")
        return self.add(Round(chat_id=chat_id, round_no=1 if latest is None else latest.round_no + 1,
                              user_input=user_input, ai_output=ai_output,
                              instruction=directive.text if directive else "",
                              instruction_roles=list(directive.roles) if directive else []))

    def _at_step(self, round_id: str, expected_step: str) -> Round:
        record = self.get(Round, round_id)
        self.session.refresh(record)
        if record.archive_step != expected_step:
            raise ConflictError(f"Expected {expected_step}, found {record.archive_step}")
        return record

    def _advance(self, record: Round, next_step: str) -> None:
        record.archive_step = next_step
        record.archive_error = None
        self.session.flush()

    def save_part(self, round_id: str, step: str, part: str, content: Any, *, next_step: str | None = None) -> None:
        """Keep one engine result for the pending round; `next_step` also moves the round on."""
        record = self._at_step(round_id, step)
        existing = self.session.get(ArchivePart, (round_id, part))
        if existing is not None:
            raise ConflictError(f"Archive part {part!r} already exists")
        self.add(ArchivePart(chat_id=record.chat_id, round_id=round_id, part=part, content=deepcopy(content)))
        if next_step is not None:
            self._advance(record, next_step)

    def advance_engine(self, round_id: str, step: str, next_step: str) -> None:
        self._advance(self._at_step(round_id, step), next_step)

    def _drop_parts(self, round_id: str) -> None:
        for part in self.session.scalars(select(ArchivePart).where(ArchivePart.round_id == round_id)):
            self.session.delete(part)

    def _add_state(self, record: Round, content: dict[str, Any], actions: dict[str, str]) -> StateSnapshot:
        character = self.session.scalar(select(Character).where(Character.chat_id == record.chat_id))
        if character is None:
            raise ConflictError("Chat has no character")
        snapshot = self.add(StateSnapshot(chat_id=record.chat_id, character_id=character.id,
                                          round_id=record.id, content=deepcopy(content)))
        for role, summary in actions.items():
            self.add(RoleAction(chat_id=record.chat_id, round_id=record.id, role=role, summary=summary))
        return snapshot

    def save_state(self, round_id: str, content: dict[str, Any], *, step: str = "world_update",
                   actions: dict[str, str] | None = None) -> StateSnapshot:
        """The round's final state and each absent role's action, from the last engine step that ran; its
        partial results go away."""
        record = self._at_step(round_id, step)
        snapshot = self._add_state(record, content, actions or {})
        self._drop_parts(round_id)
        self._advance(record, "round_summary")
        return snapshot

    def save_summary(self, round_id: str, summary: str) -> None:
        if not summary.strip():
            raise ValueError("Round summary must not be empty")
        record = self._at_step(round_id, "round_summary")
        record.summary = summary
        self._advance(record, "episode_decision")

    def save_decision(
        self, round_id: str, *, start_round_id: str | None = None,
        end_round_id: str | None = None,
    ) -> None:
        record = self._at_step(round_id, "episode_decision")
        if (start_round_id is None) != (end_round_id is None):
            raise ValueError("Provide both range endpoints, or neither")
        if start_round_id is None:
            record.episode_required = False
            self._advance(record, "complete")
            return
        self._validate_episode_range(record, start_round_id, end_round_id)
        record.episode_required = True
        record.episode_start_round_id = start_round_id
        record.episode_end_round_id = end_round_id
        self._advance(record, "episode_summary")

    def _validate_episode_range(self, record: Round, start_round_id: str, end_round_id: str):
        candidates = [r for r in self.unrepresented_round_headers(record.chat_id)
                      if r.round_no < record.round_no]
        if not candidates or candidates[0].id != start_round_id:
            raise ConflictError("Episode must begin at the earliest unrepresented round")
        end = next((r for r in candidates if r.id == end_round_id), None)
        if end is None:
            raise ConflictError("Episode endpoint is not an eligible round")
        selected = [r for r in candidates if r.round_no <= end.round_no]
        if ([r.round_no for r in selected] != list(range(selected[0].round_no, end.round_no + 1))
                or any(r.archive_step != "complete" for r in selected)):
            raise ConflictError("Episode must cover consecutive completed rounds")
        return selected

    def pending_episode_range(self, round_id: str):
        record = self._at_step(round_id, "episode_summary")
        if record.episode_required is not True:
            raise ConflictError("Round has no pending episode decision")
        return self._validate_episode_range(record, record.episode_start_round_id, record.episode_end_round_id)

    def save_episode(self, round_id: str, summary: str, *, title: str = "", next_step: str = "complete") -> Episode:
        """`next_step` is `role_episode` when some role was absent in the range."""
        if not summary.strip():
            raise ValueError("Episode summary must not be empty")
        record = self._at_step(round_id, "episode_summary")
        self._validate_episode_range(record, record.episode_start_round_id, record.episode_end_round_id)
        episode = self._add_episode(record, title, summary)
        self._advance(record, next_step)
        return episode

    def _add_episode(self, record: Round, title: str, summary: str) -> Episode:
        return self.add(Episode(chat_id=record.chat_id, start_round_id=record.episode_start_round_id,
                                end_round_id=record.episode_end_round_id,
                                created_by_round_id=record.id, summary=summary, title=title))

    def _add_role_episodes(self, episode: Episode, episodes: dict[str, tuple[str, str]],
                           offscreen: dict[str, tuple[str, str]]) -> None:
        for kind, by_role in (("own", episodes), ("offscreen", offscreen)):
            for role, (title, summary) in by_role.items():
                self.add(RoleEpisode(chat_id=episode.chat_id, episode_id=episode.id, role=role, kind=kind,
                                     title=title, summary=summary))

    def save_role_episodes(self, round_id: str, episodes: dict[str, tuple[str, str]],
                           offscreen: dict[str, tuple[str, str]] | None = None) -> None:
        """Each role's own and off-screen episodes over the episode this round created, as (title, summary);
        completes the round."""
        record = self._at_step(round_id, "role_episode")
        episode = self.episode_for_round(record.chat_id, round_id)
        if episode is None:
            raise ConflictError("Round has no episode for its roles")
        self._add_role_episodes(episode, episodes, offscreen or {})
        self._drop_parts(round_id)
        self._advance(record, "complete")

    def archived_results(self, round_id: str) -> ArchivedResults:
        """What the completed archive saved for the round."""
        record = self._at_step(round_id, "complete")
        state = self.state_for_round(record.chat_id, round_id)
        if state is None:
            raise ConflictError("Completed round has no state")
        actions = self.session.scalars(select(RoleAction).where(RoleAction.round_id == round_id))
        episode = self.episode_for_round(record.chat_id, round_id)
        archived = None
        if episode is not None:
            roles = list(self.session.scalars(select(RoleEpisode).where(RoleEpisode.episode_id == episode.id)))
            archived = ArchivedEpisode(
                start_round_id=episode.start_round_id, end_round_id=episode.end_round_id,
                title=episode.title, summary=episode.summary,
                role_episodes={row.role: (row.title, row.summary) for row in roles if row.kind == "own"},
                offscreen_episodes={row.role: (row.title, row.summary) for row in roles if row.kind == "offscreen"})
        return ArchivedResults(state=deepcopy(state.content), summary=record.summary, episode=archived,
                               actions={action.role: action.summary for action in actions})

    def _clear_results(self, record: Round, step: str) -> None:
        """Remove everything the round's archive has saved so far and move it back to `step`."""
        for model in (StateSnapshot, RoleAction, ArchivePart):
            for row in self.session.scalars(select(model).where(model.round_id == record.id)):
                self.session.delete(row)
        episode = self.episode_for_round(record.chat_id, record.id)
        if episode is not None:
            # Its role episodes go with it (ON DELETE CASCADE).
            self.session.delete(episode)
        record.summary = None
        record.episode_required = record.episode_start_round_id = record.episode_end_round_id = None
        # Its flush sends the deletions before any row that takes their place.
        self._advance(record, step)

    def reopen(self, round_id: str) -> None:
        """Start the completed round's archive again from the world engine, with nothing it saved."""
        self._clear_results(self._at_step(round_id, "complete"), "world_update")

    def restore(self, round_id: str, results: ArchivedResults) -> None:
        """Put back what a completed archive saved, in place of anything an unfinished one has; completes the round."""
        record = self.get(Round, round_id)
        self.session.refresh(record)
        if record.archive_step == "complete":
            raise ConflictError("Round archive is already complete")
        self._clear_results(record, "world_update")
        self._add_state(record, results.state, results.actions)
        record.summary = results.summary
        record.episode_required = results.episode is not None
        if results.episode is not None:
            record.episode_start_round_id = results.episode.start_round_id
            record.episode_end_round_id = results.episode.end_round_id
            episode = self._add_episode(record, results.episode.title, results.episode.summary)
            self._add_role_episodes(episode, results.episode.role_episodes, results.episode.offscreen_episodes)
        self._advance(record, "complete")

    def save_error(self, round_id: str, expected_step: str, error: str) -> None:
        if expected_step == "complete":
            raise ConflictError("Completed archives cannot fail")
        if not error.strip():
            raise ValueError("Error message must not be empty")
        record = self._at_step(round_id, expected_step)
        record.archive_error = error
        self.session.flush()
