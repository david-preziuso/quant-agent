"""Forward tracking of frozen rules.

Revision ID: 0007_forward_signals
Revises: 0006_bar_sync_state
Create Date: 2026-12-08

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_forward_signals"
down_revision: Union[str, None] = "0006_bar_sync_state"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "forward_signals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("rule_name", sa.String(128), nullable=False),
        sa.Column("rule_fingerprint", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("signal_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("exit_date", sa.Date(), nullable=True),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("net_return", sa.Float(), nullable=True),
        sa.Column("benchmark_return", sa.Float(), nullable=True),
        sa.Column("excess_return", sa.Float(), nullable=True),
        sa.Column("hedge_beta", sa.Float(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("rule_name", "symbol", "signal_date", name="uq_forward_signal"),
    )
    op.create_index("ix_forward_signals_rule_name", "forward_signals", ["rule_name"])
    op.create_index("ix_forward_signals_status", "forward_signals", ["status"])


def downgrade() -> None:
    op.drop_index("ix_forward_signals_status", table_name="forward_signals")
    op.drop_index("ix_forward_signals_rule_name", table_name="forward_signals")
    op.drop_table("forward_signals")
