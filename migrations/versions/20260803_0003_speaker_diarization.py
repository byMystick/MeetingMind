"""add speakers and transcript speaker assignments

Revision ID: 20260803_0003
Revises: 20260730_0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260803_0003"
down_revision: str | None = "20260730_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "speakers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("meeting_id", sa.String(length=36), nullable=False),
        sa.Column("label", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("meeting_id", "label", name="uq_speakers_meeting_label"),
    )
    op.create_index("ix_speakers_meeting_id", "speakers", ["meeting_id"])
    op.add_column(
        "transcript_segments",
        sa.Column("speaker_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_transcript_segments_speaker_id",
        "transcript_segments",
        "speakers",
        ["speaker_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_transcript_segments_speaker_id",
        "transcript_segments",
        type_="foreignkey",
    )
    op.drop_column("transcript_segments", "speaker_id")
    op.drop_index("ix_speakers_meeting_id", table_name="speakers")
    op.drop_table("speakers")
