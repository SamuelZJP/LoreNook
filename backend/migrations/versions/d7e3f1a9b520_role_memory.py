"""Role memory on the world memory's track: presence moves to 世界.在场, role actions and role episodes get their
own tables, roles get their own state rules, and archiving gains the role_episode step."""

import json
import re

from alembic import op
import sqlalchemy as sa

revision = "d7e3f1a9b520"
down_revision = "c2e4a6f8b019"
branch_labels = None
depends_on = None

OLD_STEPS = "'world_update', 'role_update', 'arbitration', 'round_summary', 'episode_decision', 'episode_summary', 'complete'"
NEW_STEPS = ("'world_update', 'role_update', 'arbitration', 'round_summary', 'episode_decision', 'episode_summary', "
             "'role_episode', 'complete'")
PRESENT = "在场"
OLD_FIELDS = ("行动", "记忆")


def _round_steps(steps: str) -> None:
    """Rewrite the step CHECK of `rounds` in place, as in c2e4a6f8b019: rebuilding it would cascade."""
    connection = op.get_bind()
    sql = connection.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'rounds'")).scalar_one()
    sql, checks = re.subn(r"archive_step IN \([^)]*\)", f"archive_step IN ({steps})", sql)
    if checks != 1:
        raise RuntimeError("Unexpected definition of the rounds table")
    version = connection.execute(sa.text("PRAGMA schema_version")).scalar_one()
    connection.execute(sa.text("PRAGMA writable_schema = ON"))
    connection.execute(sa.text("UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = 'rounds'"), {"sql": sql})
    connection.execute(sa.text(f"PRAGMA schema_version = {version + 1}"))
    connection.execute(sa.text("PRAGMA writable_schema = OFF"))


def _rewrite(table: str, column: str, key: str, change) -> None:
    """Apply `change(content, roles)` to every JSON value of a world card's rows."""
    connection = op.get_bind()
    rows = connection.execute(sa.text(
        f"SELECT {table}.id, {table}.{column}, characters.roles FROM {table} "
        f"JOIN characters ON characters.id = {table}.{key} WHERE json_array_length(characters.roles) > 0")).all()
    for row_id, content, roles in rows:
        value = json.loads(content) if isinstance(content, str) else content
        roles = json.loads(roles) if isinstance(roles, str) else roles
        if isinstance(value, dict):
            change(value, roles)
            connection.execute(sa.text(f"UPDATE {table} SET {column} = :value WHERE id = :id"),
                               {"value": json.dumps(value, ensure_ascii=False), "id": row_id})


def _presence_to_world(content: dict, roles: list[str], *, full: bool) -> None:
    """`full` for a saved state (every role gets a value); a scene's partial override keeps only what it set,
    and without 世界 of its own it keeps the Schema's, with its roles starting absent."""
    presence = {}
    for name in roles:
        field = content.get(name)
        if isinstance(field, dict):
            value = field.pop(PRESENT, None)
            for old in OLD_FIELDS:
                field.pop(old, None)
            if isinstance(value, bool):
                presence[name] = value
    world = content.get("世界")
    if isinstance(world, dict) and (full or presence):
        world[PRESENT] = {name: presence.get(name, False) for name in roles} if full else presence


def _presence_to_roles(content: dict, roles: list[str], *, full: bool) -> None:
    world = content.get("世界")
    presence = world.pop(PRESENT, {}) if isinstance(world, dict) else {}
    for name in roles:
        if full and isinstance(content.get(name), dict):
            content[name].update({PRESENT: presence.get(name, False), "行动": [], "记忆": []})
        elif not full and name in presence:
            content.setdefault(name, {})[PRESENT] = presence[name]


def _restart_pending_engine() -> None:
    """Partial engine results have the old shape: pending engine rounds restart at the main timeline."""
    op.execute("DELETE FROM archive_parts")
    op.execute("UPDATE rounds SET archive_step = 'world_update', archive_error = NULL "
               "WHERE archive_step IN ('role_update', 'arbitration')")


def upgrade():
    op.add_column("characters", sa.Column("role_rules", sa.JSON(), server_default="{}", nullable=False))
    op.execute("ALTER TABLE characters DROP COLUMN role_memory_limit")
    _round_steps(NEW_STEPS)
    op.create_table(
        "role_actions",
        sa.Column("chat_id", sa.String(length=36), nullable=False),
        sa.Column("round_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.CheckConstraint("length(trim(summary)) > 0", name=op.f("ck_role_actions_nonempty_summary")),
        sa.ForeignKeyConstraint(["chat_id"], ["chats.id"], name=op.f("fk_role_actions_chat_id_chats"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
                                name=op.f("fk_role_actions_round_id_rounds"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_role_actions")),
        sa.UniqueConstraint("round_id", "role", name=op.f("uq_role_actions_round_id")),
    )
    op.create_index(op.f("ix_role_actions_chat_id"), "role_actions", ["chat_id"])
    op.create_table(
        "role_episodes",
        sa.Column("chat_id", sa.String(length=36), nullable=False),
        sa.Column("episode_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), server_default="", nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.CheckConstraint("length(trim(summary)) > 0", name=op.f("ck_role_episodes_nonempty_summary")),
        sa.ForeignKeyConstraint(["chat_id"], ["chats.id"], name=op.f("fk_role_episodes_chat_id_chats"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], name=op.f("fk_role_episodes_episode_id_episodes"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_role_episodes")),
        sa.UniqueConstraint("episode_id", "role", name=op.f("uq_role_episodes_episode_id")),
    )
    op.create_index(op.f("ix_role_episodes_chat_id"), "role_episodes", ["chat_id"])
    _rewrite("state_snapshots", "content", "character_id", lambda value, roles: _presence_to_world(value, roles, full=True))
    _rewrite("character_scenes", "initial_state", "character_id",
             lambda value, roles: _presence_to_world(value, roles, full=False))
    _restart_pending_engine()


def downgrade():
    _restart_pending_engine()
    _rewrite("state_snapshots", "content", "character_id", lambda value, roles: _presence_to_roles(value, roles, full=True))
    _rewrite("character_scenes", "initial_state", "character_id",
             lambda value, roles: _presence_to_roles(value, roles, full=False))
    op.drop_table("role_episodes")
    op.drop_table("role_actions")
    op.execute("UPDATE rounds SET archive_step = 'complete' WHERE archive_step = 'role_episode'")
    _round_steps(OLD_STEPS)
    op.add_column("characters", sa.Column("role_memory_limit", sa.Integer(), server_default="5", nullable=False))
    op.execute("ALTER TABLE characters DROP COLUMN role_rules")
