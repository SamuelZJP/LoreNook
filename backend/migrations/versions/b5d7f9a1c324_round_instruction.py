"""The temporary instruction is kept with its round instead of among the pending archive parts."""

from alembic import op
import sqlalchemy as sa

revision = "b5d7f9a1c324"
down_revision = "f6a8c0e2b471"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rounds", sa.Column("instruction", sa.Text(), nullable=False, server_default=""))
    op.add_column("rounds", sa.Column("instruction_roles", sa.JSON(), nullable=False, server_default="[]"))
    op.execute("UPDATE rounds SET "
               "instruction = (SELECT json_extract(content, '$.text') FROM archive_parts "
               "WHERE round_id = rounds.id AND part = '_directive'), "
               "instruction_roles = (SELECT json_extract(content, '$.roles') FROM archive_parts "
               "WHERE round_id = rounds.id AND part = '_directive') "
               "WHERE id IN (SELECT round_id FROM archive_parts WHERE part = '_directive')")
    op.execute("DELETE FROM archive_parts WHERE part = '_directive'")


def downgrade():
    op.drop_column("rounds", "instruction_roles")
    op.drop_column("rounds", "instruction")
