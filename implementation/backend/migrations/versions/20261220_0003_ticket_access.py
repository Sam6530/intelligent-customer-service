"""Separate dispatch grants and per-view event receipts."""
from alembic import op
import sqlalchemy as sa

revision = "20261220_0003"
down_revision = "20261214_0002"


def upgrade():
    op.create_table("ticket_dispatch_scopes",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("scope_code", sa.String(64), primary_key=True), mysql_charset="utf8mb4", mysql_collate="utf8mb4_unicode_ci")
    op.create_table("ticket_reads",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("ticket_id", sa.String(36), primary_key=True),
        sa.Column("workspace", sa.String(10), primary_key=True),
        sa.Column("event_id", sa.String(36), nullable=False), mysql_charset="utf8mb4", mysql_collate="utf8mb4_unicode_ci")


def downgrade():
    op.drop_table("ticket_reads")
    op.drop_table("ticket_dispatch_scopes")
