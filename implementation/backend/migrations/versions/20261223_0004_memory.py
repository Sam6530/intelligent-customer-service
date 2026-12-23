"""Conversation-level memory, preserving all original questions and replies."""
from alembic import op
import sqlalchemy as sa

revision = '20261223_0004'
down_revision = '20261220_0003'


def upgrade():
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("memory_summary",sa.Text(),nullable=True))
        batch.add_column(sa.Column("memory_until",sa.Integer(),server_default='0',nullable=False))
        batch.add_column(sa.Column("memory_revision",sa.Integer(),server_default='0',nullable=False))
        batch.add_column(sa.Column("memory_pending",sa.Boolean(),server_default='1',nullable=False))
        batch.create_index("ix_memory_pending",["memory_pending","updated_at"])


def downgrade():
    with op.batch_alter_table("conversations") as batch:
        batch.drop_index('ix_memory_pending')
        for field in ('memory_pending','memory_revision','memory_until','memory_summary'):
            batch.drop_column(field)
