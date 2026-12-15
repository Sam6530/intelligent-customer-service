"""Make user_sessions.user_id nullable for anonymous CSRF sessions and add knowledge lifecycle_seq for worker fencing.

Revision ID: 20261214_0002
Revises: 20261210_0001
Create Date: 2026-12-14 20:25:00

"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20261214_0002"
down_revision: str | None = "20261210_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "user_sessions",
        "user_id",
        existing_type=sa.String(length=36),
        nullable=True,
    )

    op.add_column(
        "knowledge_documents",
        sa.Column("lifecycle_seq", sa.Integer(), nullable=False, server_default="1"),
    )
    op.alter_column(
        "knowledge_documents",
        "lifecycle_seq",
        existing_type=sa.Integer(),
        nullable=False,
        server_default=None,
    )

    op.add_column(
        "knowledge_index_tasks",
        sa.Column("lifecycle_seq", sa.Integer(), nullable=False, server_default="1"),
    )
    op.alter_column(
        "knowledge_index_tasks",
        "lifecycle_seq",
        existing_type=sa.Integer(),
        nullable=False,
        server_default=None,
    )


def downgrade() -> None:
    op.drop_column("knowledge_index_tasks", "lifecycle_seq")
    op.drop_column("knowledge_documents", "lifecycle_seq")
    op.execute(sa.text("DELETE FROM user_sessions WHERE user_id IS NULL"))
    op.alter_column(
        "user_sessions",
        "user_id",
        existing_type=sa.String(length=36),
        nullable=False,
    )
