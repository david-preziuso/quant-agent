"""Research brief learning loop: recommendations table.

Revision ID: 0004_research_brief
Revises: 0003_correctness_exports
Create Date: 2026-07-23

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_research_brief"
down_revision: Union[str, None] = "0003_correctness_exports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "research_recommendations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("research_run_id", sa.UUID(), nullable=False),
        sa.Column("source_hypothesis_id", sa.UUID(), nullable=True),
        sa.Column("source_opportunity_id", sa.UUID(), nullable=True),
        sa.Column("evaluation_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("research_question", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("proposed_change", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("grounded_metrics", JSONType, nullable=False),
        sa.Column("source_classification", sa.String(length=64), nullable=True),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_hypothesis_id"], ["hypotheses.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_recommendations_research_run_id",
        "research_recommendations",
        ["research_run_id"],
    )
    op.create_index(
        "ix_research_recommendations_source_hypothesis_id",
        "research_recommendations",
        ["source_hypothesis_id"],
    )
    op.create_index(
        "ix_research_recommendations_status",
        "research_recommendations",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_research_recommendations_status", table_name="research_recommendations")
    op.drop_index(
        "ix_research_recommendations_source_hypothesis_id",
        table_name="research_recommendations",
    )
    op.drop_index(
        "ix_research_recommendations_research_run_id",
        table_name="research_recommendations",
    )
    op.drop_table("research_recommendations")
