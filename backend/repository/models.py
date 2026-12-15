"""Physical storage model. JSON fields are replaced as whole values on updates."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, MetaData, String, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Timestamps must include a timezone")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class Identified:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=lambda: datetime.now(UTC), server_default=text("CURRENT_TIMESTAMP")
    )


class Owned:
    """A row that belongs to one user. The session fills and filters it by the current scope (repository/ownership.py).

    No foreign key: SQLite cannot add one to existing tables in place, and users are disabled, never deleted.
    """
    owner_id: Mapped[str] = mapped_column(String(36), index=True)


class User(Identified, Timestamped, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), default="user", server_default="user")
    disabled: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="disabled_bool"), default=False, server_default="0"
    )
    # How many times a failed model call is tried again before the user sees the error.
    model_retries: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    __table_args__ = (CheckConstraint("role IN ('admin', 'user', 'demo')", name="valid_role"),)


class LoginSession(Identified, Timestamped, Base):
    """A signed-in browser. Only the token's hash is stored."""
    __tablename__ = "login_sessions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=lambda: datetime.now(UTC))


class MediaFile(Owned, Base):
    """Who may read an uploaded image. Files are named by content, so one file can have several owners."""
    __tablename__ = "media_files"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), primary_key=True)


class Chat(Owned, Identified, Timestamped, Base):
    __tablename__ = "chats"
    title: Mapped[str] = mapped_column(Text)
    writing_preset_id: Mapped[str | None] = mapped_column(String(36))
    recent_rounds: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    min_summaries: Mapped[int] = mapped_column(Integer, default=6, server_default="6")
    # A role absent from at most this many rounds of an episode it was also present in gets no off-screen episode:
    # writing reads those actions as they are.
    raw_action_limit: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    __table_args__ = (
        CheckConstraint("recent_rounds >= 0 AND min_summaries >= 0", name="memory_counts"),
        CheckConstraint("raw_action_limit >= 0", name="raw_action_limit"),
        ForeignKeyConstraint(
            ["writing_preset_id", "id"], ["writing_presets.id", "writing_presets.chat_id"],
            name="fk_chats_selected_preset", deferrable=True, initially="DEFERRED", use_alter=True,
        ),
    )


class Character(Owned, Identified, Timestamped, Base):
    __tablename__ = "characters"
    chat_id: Mapped[str | None] = mapped_column(
        ForeignKey("chats.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str] = mapped_column(Text)
    avatar: Mapped[str | None] = mapped_column(Text)
    # Upright 3:4 cover shown on cards and the character page.
    portrait: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    state_schema: Mapped[str] = mapped_column(Text, default="", server_default="")
    state_reference: Mapped[str] = mapped_column(Text, default="", server_default="")
    state_update_rules: Mapped[str] = mapped_column(Text, default="", server_default="")
    state_script: Mapped[str] = mapped_column(Text, default="", server_default="")
    state_script_history: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Main roles: each name is a top-level state key simulated by its own isolated model call.
    roles: Mapped[list[str]] = mapped_column(JSON(none_as_null=True), default=list, server_default="[]")
    # Each role's own state reference and update rules: {name: {"reference": str, "update_rules": str}}.
    role_rules: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True), default=dict, server_default="{}")
    # Checked by the schemas: a constraint here would rebuild a table many others cascade from.
    __table_args__ = (UniqueConstraint("id", "chat_id"),)


class CharacterScene(Identified, Base):
    """An opening: First Message plus initial-state overrides applied through the character's Schema."""
    __tablename__ = "character_scenes"
    character_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), index=True)
    order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    first_message: Mapped[str] = mapped_column(Text, default="", server_default="")
    initial_state: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True), default=dict, server_default="{}")
    __table_args__ = (
        CheckConstraint('"order" >= 0', name="nonnegative_order"),
        CheckConstraint("json_valid(initial_state) AND json_type(initial_state) = 'object'", name="initial_state_object"),
    )


class UserIdentity(Owned, Identified, Timestamped, Base):
    __tablename__ = "user_identities"
    chat_id: Mapped[str | None] = mapped_column(
        ForeignKey("chats.id", ondelete="CASCADE"), unique=True
    )
    name: Mapped[str] = mapped_column(Text)
    avatar: Mapped[str | None] = mapped_column(Text)
    # Upright 3:4 cover shown on cards and the character page.
    portrait: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")


class Definition(Identified, Base):
    __tablename__ = "definitions"
    character_id: Mapped[str | None] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), index=True
    )
    user_identity_id: Mapped[str | None] = mapped_column(
        ForeignKey("user_identities.id", ondelete="CASCADE"), index=True
    )
    order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    enabled: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="enabled_bool"), default=True, server_default="1"
    )
    has_template: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="template_bool"), default=False, server_default="0"
    )
    # Rendered in place of the state YAML a writing preset receives.
    is_variable: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="variable_bool"), default=False, server_default="0"
    )
    content: Mapped[str] = mapped_column(Text)
    # A world card's entry belongs to one of its roles by name, or to the whole world when empty.
    role: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(
            "(character_id IS NOT NULL AND user_identity_id IS NULL) OR "
            "(character_id IS NULL AND user_identity_id IS NOT NULL)", name="exactly_one_owner"
        ),
        CheckConstraint('"order" >= 0', name="nonnegative_order"),
    )


class WritingPreset(Owned, Identified, Timestamped, Base):
    __tablename__ = "writing_presets"
    chat_id: Mapped[str | None] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("id", "chat_id"),)


class ModelConfig(Owned, Identified, Base):
    __tablename__ = "model_configs"
    chat_id: Mapped[str | None] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)
    api_type: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str] = mapped_column(Text)
    api_key: Mapped[str] = mapped_column(Text, default="", server_default="")
    model: Mapped[str] = mapped_column(Text)
    default_parameters: Mapped[dict[str, Any]] = mapped_column(
        JSON(none_as_null=True), default=dict, server_default="{}"
    )
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=300, server_default="300")
    streaming: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="streaming_bool"), default=False, server_default="0"
    )
    __table_args__ = (
        UniqueConstraint("id", "chat_id"),
        CheckConstraint("json_valid(default_parameters) AND json_type(default_parameters) = 'object'",
                        name="parameters_object"),
    )


class ChatModelBinding(Base):
    __tablename__ = "chat_model_bindings"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(32), primary_key=True)
    model_config_id: Mapped[str] = mapped_column(String(36))
    __table_args__ = (
        ForeignKeyConstraint(
            ["model_config_id", "chat_id"], ["model_configs.id", "model_configs.chat_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("purpose IN ('writing', 'world', 'role', 'arbiter', 'round_summary', 'episode_summary')",
                        name="valid_purpose"),
    )


class Round(Identified, Timestamped, Base):
    __tablename__ = "rounds"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    round_no: Mapped[int] = mapped_column(Integer)
    user_input: Mapped[str] = mapped_column(Text)
    ai_output: Mapped[str] = mapped_column(Text)
    # The temporary instruction confirmed with the round and the main roles it reaches; only the engine reads it.
    instruction: Mapped[str] = mapped_column(Text, default="", server_default="")
    instruction_roles: Mapped[list[str]] = mapped_column(JSON(none_as_null=True), default=list, server_default="[]")
    summary: Mapped[str | None] = mapped_column(Text)
    archive_step: Mapped[str] = mapped_column(String(32), default="world_update", server_default="world_update")
    archive_error: Mapped[str | None] = mapped_column(Text)
    episode_required: Mapped[bool | None] = mapped_column(Boolean(create_constraint=True, name="required_bool"))
    episode_start_round_id: Mapped[str | None] = mapped_column(String(36))
    episode_end_round_id: Mapped[str | None] = mapped_column(String(36))
    __table_args__ = (
        UniqueConstraint("chat_id", "round_no"),
        UniqueConstraint("id", "chat_id"),
        CheckConstraint("round_no >= 1", name="positive_number"),
        CheckConstraint("archive_step IN ('world_update', 'role_update', 'arbitration', 'round_summary', "
                        "'episode_decision', 'episode_summary', 'role_episode', 'complete')", name="valid_step"),
        CheckConstraint(
            "(episode_required IS NULL AND episode_start_round_id IS NULL AND episode_end_round_id IS NULL) OR "
            "(episode_required IS NOT NULL AND episode_required = 0 AND episode_start_round_id IS NULL AND episode_end_round_id IS NULL) OR "
            "(episode_required IS NOT NULL AND episode_required = 1 AND episode_start_round_id IS NOT NULL AND episode_end_round_id IS NOT NULL)",
            name="decision_shape",
        ),
        CheckConstraint("archive_step NOT IN ('episode_decision', 'episode_summary', 'complete') "
                        "OR (summary IS NOT NULL AND length(trim(summary)) > 0)", name="summary_progress"),
        CheckConstraint("archive_step != 'episode_summary' OR (episode_required IS NOT NULL AND episode_required = 1)", name="episode_progress"),
        CheckConstraint("archive_step != 'complete' OR episode_required IS NOT NULL", name="complete_decision"),
        CheckConstraint("archive_step != 'complete' OR archive_error IS NULL", name="complete_no_error"),
        ForeignKeyConstraint(
            ["episode_start_round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
            name="fk_rounds_episode_start", deferrable=True, initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["episode_end_round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
            name="fk_rounds_episode_end", deferrable=True, initially="DEFERRED",
        ),
        Index("uq_rounds_one_pending", "chat_id", unique=True,
              sqlite_where=text("archive_step != 'complete'")),
    )


class StateSnapshot(Identified, Timestamped, Base):
    __tablename__ = "state_snapshots"
    # Physical scope column lets SQLite enforce both owners belong to the same chat.
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    character_id: Mapped[str] = mapped_column(String(36), index=True)
    round_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (
        ForeignKeyConstraint(["character_id", "chat_id"], ["characters.id", "characters.chat_id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["round_id", "chat_id"], ["rounds.id", "rounds.chat_id"], ondelete="CASCADE"),
        CheckConstraint("json_valid(content) AND json_type(content) = 'object'", name="state_object"),
        Index("uq_state_snapshots_initial", "character_id", unique=True,
              sqlite_where=text("round_id IS NULL")),
    )


class ArchivePart(Base):
    """A step's partial result for the pending round, kept until the step saves them all: `world` (the state
    after the main timeline) or a role's name (its object and action, or its own episode)."""
    __tablename__ = "archive_parts"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    round_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    part: Mapped[str] = mapped_column(Text, primary_key=True)
    content: Mapped[Any] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (
        ForeignKeyConstraint(["round_id", "chat_id"], ["rounds.id", "rounds.chat_id"], ondelete="CASCADE"),
    )


class Episode(Identified, Timestamped, Base):
    __tablename__ = "episodes"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    start_round_id: Mapped[str] = mapped_column(String(36))
    end_round_id: Mapped[str] = mapped_column(String(36))
    summary: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Imported history may have no corresponding archive workflow round.
    created_by_round_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    __table_args__ = (
        CheckConstraint("length(trim(summary)) > 0", name="nonempty_summary"),
        ForeignKeyConstraint(["start_round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
                             name="fk_episodes_start", deferrable=True, initially="DEFERRED"),
        ForeignKeyConstraint(["end_round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
                             name="fk_episodes_end", deferrable=True, initially="DEFERRED"),
        ForeignKeyConstraint(["created_by_round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
                             name="fk_episodes_creator", deferrable=True, initially="DEFERRED"),
    )


class RoleAction(Identified, Base):
    """What an absent role did during one round: its unit of memory where the world has the round."""
    __tablename__ = "role_actions"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    round_id: Mapped[str] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("round_id", "role"),
        CheckConstraint("length(trim(summary)) > 0", name="nonempty_summary"),
        ForeignKeyConstraint(["round_id", "chat_id"], ["rounds.id", "rounds.chat_id"], ondelete="CASCADE"),
    )


class RoleEpisode(Identified, Base):
    """A role's episode over a world episode's range, for a role absent in some round of it. `own`: its whole
    time there, for its model. `offscreen`: only its time away, for writing, where it was also present."""
    __tablename__ = "role_episodes"
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[str] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="own", server_default="own")
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    summary: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("episode_id", "role", "kind"),
        CheckConstraint("kind IN ('own', 'offscreen')", name="valid_kind"),
        CheckConstraint("length(trim(summary)) > 0", name="nonempty_summary"),
    )


class ChatTemplate(Owned, Identified, Timestamped, Base):
    """Starting values for the new-chat form. Library IDs inside are references only, never enforced."""
    __tablename__ = "chat_templates"
    name: Mapped[str] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="default_bool"), default=False, server_default="0"
    )
    settings: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True), default=dict, server_default="{}")
    __table_args__ = (
        CheckConstraint("json_valid(settings) AND json_type(settings) = 'object'", name="settings_object"),
        Index("uq_chat_templates_one_default", "owner_id", "is_default", unique=True, sqlite_where=text("is_default = 1")),
    )
