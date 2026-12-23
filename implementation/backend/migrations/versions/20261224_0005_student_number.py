"""Bind a student number once, keeping existing accounts."""
from alembic import op
import sqlalchemy as sa

revision = '20261224_0005'
down_revision = '20261223_0004'


def upgrade():
    with op.batch_alter_table("users") as table:
        table.add_column(sa.Column("student_number", sa.String(32), nullable=True))
        table.create_unique_constraint("uq_users_student_number", ["student_number"])


def downgrade():
    with op.batch_alter_table("users") as table:
        table.drop_constraint("uq_users_student_number", type_="unique")
        table.drop_column("student_number")
