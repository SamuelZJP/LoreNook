"""World engine: role roster on world cards, role-owned entries, engine archive steps and model purposes."""

import re

from alembic import op
import sqlalchemy as sa

revision = "c2e4a6f8b019"
down_revision = "b7d3f9a1c264"
branch_labels = None
depends_on = None

OLD_STEPS = "'state_update', 'round_summary', 'episode_decision', 'episode_summary', 'complete'"
NEW_STEPS = "'world_update', 'role_update', 'arbitration', 'round_summary', 'episode_decision', 'episode_summary', 'complete'"
OLD_PURPOSES = "'writing', 'state_update', 'round_summary', 'episode_summary'"
NEW_PURPOSES = "'writing', 'world', 'role', 'arbiter', 'round_summary', 'episode_summary'"


def _round_steps(steps: str, default: str) -> None:
    """Rewrite the step CHECK and default of `rounds` in place. Rebuilding it would drop the table, which
    cascades to its children and leaves SQLite's deferred check for its self-references unresolved. This is
    SQLite's documented in-place change for constraints and defaults; callers keep the data within it."""
    connection = op.get_bind()
    sql = connection.execute(sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'rounds'")).scalar_one()
    sql, checks = re.subn(r"archive_step IN \([^)]*\)", f"archive_step IN ({steps})", sql)
    sql, defaults = re.subn(r"(archive_step VARCHAR\(32\) DEFAULT )'[a-z_]+'", rf"\1'{default}'", sql)
    if (checks, defaults) != (1, 1):
        raise RuntimeError("Unexpected definition of the rounds table")
    version = connection.execute(sa.text("PRAGMA schema_version")).scalar_one()
    connection.execute(sa.text("PRAGMA writable_schema = ON"))
    connection.execute(sa.text("UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = 'rounds'"), {"sql": sql})
    connection.execute(sa.text(f"PRAGMA schema_version = {version + 1}"))
    connection.execute(sa.text("PRAGMA writable_schema = OFF"))


def _purposes(purposes: str) -> None:
    with op.batch_alter_table("chat_model_bindings") as batch:
        batch.drop_constraint(batch.f("ck_chat_model_bindings_valid_purpose"), type_="check")
        batch.create_check_constraint(batch.f("ck_chat_model_bindings_valid_purpose"), f"purpose IN ({purposes})")


def _rename_template_binding(old: str, new: str) -> None:
    op.execute(f"""UPDATE chat_templates SET settings = json_remove(
        json_set(settings, '$.model_bindings.{new}', json_extract(settings, '$.model_bindings.{old}')),
        '$.model_bindings.{old}') WHERE json_type(settings, '$.model_bindings.{old}') IS NOT NULL""")


def upgrade():
    op.add_column("characters", sa.Column("roles", sa.JSON(), server_default="[]", nullable=False))
    op.add_column("characters", sa.Column("role_memory_limit", sa.Integer(), server_default="5", nullable=False))
    op.add_column("definitions", sa.Column("role", sa.Text(), nullable=True))

    _round_steps(NEW_STEPS, "world_update")
    op.execute("UPDATE rounds SET archive_step = 'world_update' WHERE archive_step = 'state_update'")

    _purposes(f"{OLD_PURPOSES}, 'world', 'role', 'arbiter'")
    op.execute("UPDATE chat_model_bindings SET purpose = 'world' WHERE purpose = 'state_update'")
    _purposes(NEW_PURPOSES)
    _rename_template_binding("state_update", "world")

    op.create_table(
        "archive_parts",
        sa.Column("chat_id", sa.String(length=36), nullable=False),
        sa.Column("round_id", sa.String(length=36), nullable=False),
        sa.Column("part", sa.Text(), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["chat_id"], ["chats.id"], name=op.f("fk_archive_parts_chat_id_chats"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["round_id", "chat_id"], ["rounds.id", "rounds.chat_id"],
                                name=op.f("fk_archive_parts_round_id_rounds"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("round_id", "part", name=op.f("pk_archive_parts")),
    )


def downgrade():
    op.drop_table("archive_parts")
    _rename_template_binding("world", "state_update")
    op.execute("DELETE FROM chat_model_bindings WHERE purpose IN ('role', 'arbiter')")
    _purposes(f"{OLD_PURPOSES}, 'world'")
    op.execute("UPDATE chat_model_bindings SET purpose = 'state_update' WHERE purpose = 'world'")
    _purposes(OLD_PURPOSES)
    op.execute("""UPDATE chat_templates SET settings = json_remove(settings, '$.model_bindings.role', '$.model_bindings.arbiter')""")

    _round_steps(OLD_STEPS, "state_update")
    # A pending engine step restarts as the old single state step; its saved state, if any, is dropped.
    op.execute("""DELETE FROM state_snapshots WHERE round_id IN
        (SELECT id FROM rounds WHERE archive_step IN ('world_update', 'role_update', 'arbitration'))""")
    op.execute("UPDATE rounds SET archive_step = 'state_update' "
               "WHERE archive_step IN ('world_update', 'role_update', 'arbitration')")

    with op.batch_alter_table("definitions") as batch:
        batch.drop_column("role")
    op.execute("ALTER TABLE characters DROP COLUMN role_memory_limit")
    op.execute("ALTER TABLE characters DROP COLUMN roles")
