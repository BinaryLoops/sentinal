"""execution lease fencing generation and cancellation reason

Revision ID: 9d1e4c7a2b10
Revises: fa34b07874e6
Create Date: 2026-12-28 00:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9d1e4c7a2b10"
down_revision: Union[str, None] = "fa34b07874e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # lease_owner and lease_expires_at were created with execution_runs in
    # 60a68c73f29d; this revision adds the fencing counter and cancel reason.
    op.add_column(
        "execution_runs",
        sa.Column("lease_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "execution_runs",
        sa.Column("cancel_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("execution_runs", "cancel_reason")
    op.drop_column("execution_runs", "lease_generation")
