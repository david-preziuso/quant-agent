"""Autonomous follow-up research: threads, queue, selection fields.

Revision ID: 0005_autonomous_followup
Revises: 0004_research_brief
Create Date: 2026-07-23

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_autonomous_followup"
down_revision: Union[str, None] = "0004_research_brief"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column(
        "research_recommendations",
        sa.Column("selection_decision", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "research_recommendations",
        sa.Column("selection_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "research_recommendations",
        sa.Column("deferred_reason", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "research_recommendations",
        sa.Column("research_thread_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "research_recommendations",
        sa.Column("child_hypothesis_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        "ix_research_recommendations_research_thread_id",
        "research_recommendations",
        ["research_thread_id"],
    )

    op.create_table(
        "research_threads",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("root_hypothesis_id", sa.UUID(), nullable=False),
        sa.Column("source_opportunity_id", sa.UUID(), nullable=True),
        sa.Column("source_research_run_id", sa.UUID(), nullable=True),
        sa.Column("symbol", sa.String(length=32), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("research_opportunity_score", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_generation", sa.Integer(), nullable=False),
        sa.Column("experiment_count", sa.Integer(), nullable=False),
        sa.Column("latest_classification", sa.String(length=64), nullable=True),
        sa.Column("latest_learning", sa.Text(), nullable=True),
        sa.Column("next_queued_title", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "latest_activity_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["source_research_run_id"], ["research_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_research_threads_root_hypothesis_id", "research_threads", ["root_hypothesis_id"])
    op.create_index("ix_research_threads_status", "research_threads", ["status"])

    op.create_table(
        "research_queue",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("recommendation_id", sa.UUID(), nullable=False),
        sa.Column("source_research_run_id", sa.UUID(), nullable=False),
        sa.Column("executing_research_run_id", sa.UUID(), nullable=True),
        sa.Column("source_opportunity_id", sa.UUID(), nullable=True),
        sa.Column("parent_hypothesis_id", sa.UUID(), nullable=True),
        sa.Column("root_hypothesis_id", sa.UUID(), nullable=True),
        sa.Column("research_thread_id", sa.UUID(), nullable=True),
        sa.Column("research_generation", sa.Integer(), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("selection_reason", sa.Text(), nullable=False),
        sa.Column("child_hypothesis_id", sa.UUID(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payload", JSONType, nullable=False),
        sa.ForeignKeyConstraint(
            ["recommendation_id"], ["research_recommendations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["source_research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["executing_research_run_id"], ["research_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["research_thread_id"], ["research_threads.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_research_queue_recommendation_id", "research_queue", ["recommendation_id"])
    op.create_index("ix_research_queue_source_research_run_id", "research_queue", ["source_research_run_id"])
    op.create_index("ix_research_queue_research_thread_id", "research_queue", ["research_thread_id"])
    op.create_index("ix_research_queue_status", "research_queue", ["status"])


def downgrade() -> None:
    op.drop_index("ix_research_queue_status", table_name="research_queue")
    op.drop_index("ix_research_queue_research_thread_id", table_name="research_queue")
    op.drop_index("ix_research_queue_source_research_run_id", table_name="research_queue")
    op.drop_index("ix_research_queue_recommendation_id", table_name="research_queue")
    op.drop_table("research_queue")
    op.drop_index("ix_research_threads_status", table_name="research_threads")
    op.drop_index("ix_research_threads_root_hypothesis_id", table_name="research_threads")
    op.drop_table("research_threads")
    op.drop_index(
        "ix_research_recommendations_research_thread_id",
        table_name="research_recommendations",
    )
    op.drop_column("research_recommendations", "child_hypothesis_id")
    op.drop_column("research_recommendations", "research_thread_id")
    op.drop_column("research_recommendations", "deferred_reason")
    op.drop_column("research_recommendations", "selection_reason")
    op.drop_column("research_recommendations", "selection_decision")
