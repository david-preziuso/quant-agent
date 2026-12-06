"""Track market-bar sync coverage per symbol.

Revision ID: 0006_bar_sync_state
Revises: 0005_autonomous_followup
Create Date: 2026-12-06

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_bar_sync_state"
down_revision: Union[str, None] = "0005_autonomous_followup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("symbols", sa.Column("bars_synced_from", sa.Date(), nullable=True))
    op.add_column(
        "symbols",
        sa.Column("bars_synced_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("symbols", "bars_synced_at")
    op.drop_column("symbols", "bars_synced_from")
