"""Entries can be variable entries: rendered in place of the state YAML a writing preset receives."""

from alembic import op
import sqlalchemy as sa

revision = "a4e6c8b0d213"
down_revision = "d7e3f1a9b520"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("definitions") as batch:
        batch.add_column(sa.Column("is_variable", sa.Boolean(create_constraint=True, name="variable_bool"),
                                   server_default="0", nullable=False))


def downgrade():
    with op.batch_alter_table("definitions") as batch:
        batch.drop_constraint(batch.f("ck_definitions_variable_bool"), type_="check")
        batch.drop_column("is_variable")
