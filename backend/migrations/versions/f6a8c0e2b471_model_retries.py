"""Per account model retry count."""

from alembic import op
import sqlalchemy as sa

revision = "f6a8c0e2b471"
down_revision = "a4e6c8b0d213"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("model_retries", sa.Integer(), nullable=False, server_default="3"))


def downgrade():
    with op.batch_alter_table("users") as batch:
        batch.drop_column("model_retries")
