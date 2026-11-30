"""Add optional due_date column to child_assignments table.

Revision ID: 0002_add_assignment_due_date
Revises: 0001_initial_nirmaan_schema
Create Date: 2026-11-13 02:40:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "0002_add_assignment_due_date"
down_revision = "0001_initial_nirmaan_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add nullable DATE column to child_assignments table
    op.add_column(
        "child_assignments",
        sa.Column("due_date", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    # Drops due_date column on disposable test rollback
    op.drop_column("child_assignments", "due_date")

