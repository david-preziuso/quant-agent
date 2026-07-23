"""Research UX correctness: lineage, memory metadata, exports.

Revision ID: 0003_correctness_exports
Revises: 0002_research_ux
Create Date: 2026-07-23

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_correctness_exports"
down_revision: Union[str, None] = "0002_research_ux"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("hypotheses", sa.Column("parent_hypothesis_id", sa.UUID(), nullable=True))
    op.add_column("hypotheses", sa.Column("root_hypothesis_id", sa.UUID(), nullable=True))
    op.add_column(
        "hypotheses",
        sa.Column("research_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("hypotheses", sa.Column("memory_metadata", JSONType, nullable=True))
    op.create_index(
        "ix_hypotheses_parent_hypothesis_id",
        "hypotheses",
        ["parent_hypothesis_id"],
    )
    op.create_index(
        "ix_hypotheses_root_hypothesis_id",
        "hypotheses",
        ["root_hypothesis_id"],
    )

    op.create_table(
        "research_exports",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("research_run_id", sa.UUID(), nullable=False),
        sa.Column("export_type", sa.String(length=32), nullable=False),
        sa.Column("file_name", sa.String(length=512), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_research_exports_research_run_id",
        "research_exports",
        ["research_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_research_exports_research_run_id", table_name="research_exports")
    op.drop_table("research_exports")
    op.drop_index("ix_hypotheses_root_hypothesis_id", table_name="hypotheses")
    op.drop_index("ix_hypotheses_parent_hypothesis_id", table_name="hypotheses")
    op.drop_column("hypotheses", "memory_metadata")
    op.drop_column("hypotheses", "research_generation")
    op.drop_column("hypotheses", "root_hypothesis_id")
    op.drop_column("hypotheses", "parent_hypothesis_id")
