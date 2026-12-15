"""Off-screen episodes: role episodes gain a kind, chats the limit below which writing reads raw actions."""

from alembic import op
import sqlalchemy as sa

revision = "c8e0a2b4d571"
down_revision = "b5d7f9a1c324"
branch_labels = None
depends_on = None


def upgrade():
    # A column constraint: adding a table CHECK would mean rebuilding chats, which cascades.
    op.execute("ALTER TABLE chats ADD COLUMN raw_action_limit INTEGER DEFAULT '2' NOT NULL "
               "CONSTRAINT ck_chats_raw_action_limit CHECK (raw_action_limit >= 0)")
    with op.batch_alter_table("role_episodes", recreate="always") as batch:
        batch.add_column(sa.Column("kind", sa.String(length=16), server_default="own", nullable=False))
        batch.drop_constraint("uq_role_episodes_episode_id", type_="unique")
        batch.create_unique_constraint("uq_role_episodes_episode_id", ["episode_id", "role", "kind"])
        batch.create_check_constraint(op.f("ck_role_episodes_valid_kind"), "kind IN ('own', 'offscreen')")


def downgrade():
    op.execute("DELETE FROM role_episodes WHERE kind = 'offscreen'")
    with op.batch_alter_table("role_episodes", recreate="always") as batch:
        batch.drop_constraint(op.f("ck_role_episodes_valid_kind"), type_="check")
        batch.drop_constraint("uq_role_episodes_episode_id", type_="unique")
        batch.create_unique_constraint("uq_role_episodes_episode_id", ["episode_id", "role"])
        batch.drop_column("kind")
    op.execute("ALTER TABLE chats DROP COLUMN raw_action_limit")
