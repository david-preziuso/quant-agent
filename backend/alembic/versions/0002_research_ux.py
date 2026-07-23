"""Research UX schema: opportunities table + hypothesis pipeline fields.

Revision ID: 0002_research_ux
Revises: 0001_initial
Create Date: 2026-07-23

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_research_ux"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "research_opportunities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("research_run_id", sa.UUID(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=True),
        sa.Column("opportunity_score", sa.Integer(), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("anomaly_ids", JSONType, nullable=False),
        sa.ForeignKeyConstraint(["research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_opportunities_research_run_id",
        "research_opportunities",
        ["research_run_id"],
    )

    op.add_column("hypotheses", sa.Column("pipeline_outcome", sa.String(length=64), nullable=True))
    op.add_column("hypotheses", sa.Column("pipeline_reason", sa.Text(), nullable=True))
    op.add_column("hypotheses", sa.Column("opportunity_id", sa.UUID(), nullable=True))


def downgrade() -> None:
    op.drop_column("hypotheses", "opportunity_id")
    op.drop_column("hypotheses", "pipeline_reason")
    op.drop_column("hypotheses", "pipeline_outcome")
    op.drop_index(
        "ix_research_opportunities_research_run_id",
        table_name="research_opportunities",
    )
    op.drop_table("research_opportunities")
