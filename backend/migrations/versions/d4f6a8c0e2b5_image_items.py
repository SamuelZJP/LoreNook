"""Image items: a chat draws its kinds of image per round; each image fills a slot (round, item, role).

A chat that illustrated before gets one scene item named 插图 with its old mode as trigger, and its images
join it. A chat that was off gets no item; its images keep the name without an item.
"""

from uuid import uuid4

from alembic import op
import sqlalchemy as sa

revision = "d4f6a8c0e2b5"
down_revision = "c8e0a2b4d571"
branch_labels = None
depends_on = None

OLD_NAME = "插图"


def _active_index(batch, columns: list[str]) -> None:
    batch.drop_index("uq_illustrations_one_active")
    batch.create_index("uq_illustrations_one_active", columns, unique=True,
                       sqlite_where=sa.text("status IN ('pending', 'rendering')"))


def upgrade():
    op.create_table(
        "image_items",
        sa.Column("chat_id", sa.String(length=36), nullable=False),
        sa.Column("order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("granularity", sa.String(length=16), server_default="scene", nullable=False),
        sa.Column("trigger", sa.String(length=16), server_default="manual", nullable=False),
        sa.Column("image_workflow_id", sa.String(length=36), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.CheckConstraint("granularity IN ('scene', 'per_role')", name=op.f("ck_image_items_valid_granularity")),
        sa.CheckConstraint("\"trigger\" IN ('every_round', 'scene_change', 'manual')",
                           name=op.f("ck_image_items_valid_trigger")),
        sa.CheckConstraint('"order" >= 0', name=op.f("ck_image_items_nonnegative_order")),
        sa.ForeignKeyConstraint(["chat_id"], ["chats.id"], name=op.f("fk_image_items_chat_id_chats"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["image_workflow_id", "chat_id"], ["image_workflows.id", "image_workflows.chat_id"],
                                name=op.f("fk_image_items_image_workflow_id_image_workflows")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_image_items")),
    )
    with op.batch_alter_table("image_items") as batch:
        batch.create_index(batch.f("ix_image_items_chat_id"), ["chat_id"], unique=False)

    connection = op.get_bind()
    items = {}
    for chat_id, mode, workflow_id in connection.execute(sa.text(
            "SELECT chat_id, mode, image_workflow_id FROM chat_illustration_settings "
            "WHERE mode != 'off' AND image_workflow_id IS NOT NULL")):
        items[chat_id] = str(uuid4())
        connection.execute(sa.text(
            "INSERT INTO image_items (id, chat_id, \"order\", name, granularity, \"trigger\", image_workflow_id) "
            "VALUES (:id, :chat_id, 0, :name, 'scene', :trigger, :workflow_id)"),
            {"id": items[chat_id], "chat_id": chat_id, "name": OLD_NAME, "trigger": mode, "workflow_id": workflow_id})

    with op.batch_alter_table("illustrations") as batch:
        batch.add_column(sa.Column("item_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("item_name", sa.Text(), server_default="", nullable=False))
        batch.add_column(sa.Column("role", sa.Text(), server_default="", nullable=False))
        batch.create_foreign_key(batch.f("fk_illustrations_item_id_image_items"), "image_items", ["item_id"], ["id"],
                                 ondelete="SET NULL")
        batch.create_index(batch.f("ix_illustrations_item_id"), ["item_id"], unique=False)
        _active_index(batch, ["round_id", "item_id", "role"])
    connection.execute(sa.text("UPDATE illustrations SET item_name = :name"), {"name": OLD_NAME})
    for chat_id, item_id in items.items():
        connection.execute(sa.text("UPDATE illustrations SET item_id = :item WHERE chat_id = :chat"),
                           {"item": item_id, "chat": chat_id})

    with op.batch_alter_table("chat_illustration_settings") as batch:
        batch.drop_constraint(batch.f("fk_chat_illustration_settings_image_workflow_id_image_workflows"),
                              type_="foreignkey")
        batch.drop_constraint(batch.f("ck_chat_illustration_settings_valid_mode"), type_="check")
        batch.drop_column("image_workflow_id")
        batch.drop_column("mode")


def downgrade():
    with op.batch_alter_table("chat_illustration_settings") as batch:
        batch.add_column(sa.Column("mode", sa.String(length=16), server_default="off", nullable=False))
        batch.add_column(sa.Column("image_workflow_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(batch.f("fk_chat_illustration_settings_image_workflow_id_image_workflows"),
                                 "image_workflows", ["image_workflow_id", "chat_id"], ["id", "chat_id"])
        batch.create_check_constraint(batch.f("ck_chat_illustration_settings_valid_mode"),
                                      "mode IN ('off', 'every_round', 'scene_change', 'manual')")
    connection = op.get_bind()
    # The first scene item becomes the chat's workflow and mode.
    for chat_id, trigger, workflow_id in connection.execute(sa.text(
            "SELECT chat_id, \"trigger\", image_workflow_id FROM image_items WHERE granularity = 'scene' "
            "ORDER BY chat_id, \"order\" DESC")).all():
        connection.execute(sa.text("INSERT OR IGNORE INTO chat_illustration_settings (chat_id) VALUES (:chat)"),
                           {"chat": chat_id})
        connection.execute(sa.text("UPDATE chat_illustration_settings SET mode = :mode, image_workflow_id = :workflow "
                                   "WHERE chat_id = :chat"), {"mode": trigger, "workflow": workflow_id, "chat": chat_id})
    # One active job per round again.
    connection.execute(sa.text("UPDATE illustrations SET status = 'failed', error = '服务重启，任务已中断' "
                               "WHERE status IN ('pending', 'rendering')"))
    with op.batch_alter_table("illustrations") as batch:
        _active_index(batch, ["round_id"])
        batch.drop_index(batch.f("ix_illustrations_item_id"))
        batch.drop_constraint(batch.f("fk_illustrations_item_id_image_items"), type_="foreignkey")
        batch.drop_column("role")
        batch.drop_column("item_name")
        batch.drop_column("item_id")
    with op.batch_alter_table("image_items") as batch:
        batch.drop_index(batch.f("ix_image_items_chat_id"))
    op.drop_table("image_items")
