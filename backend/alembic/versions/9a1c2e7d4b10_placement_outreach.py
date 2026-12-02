"""placement outreach: drive_outreach and outreach_candidates (additive only)

Revision ID: 9a1c2e7d4b10
Revises: 703b3f19a3a2
Create Date: 2026-12-02 18:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9a1c2e7d4b10"
down_revision = "703b3f19a3a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "drive_outreach",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("drive_id", sa.String(32), sa.ForeignKey("drives.id", ondelete="CASCADE"), nullable=False),
        sa.Column("institution_id", sa.String(32), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requirements", sa.JSON(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("high_cutoff", sa.Float(), nullable=False),
        sa.Column("medium_cutoff", sa.Float(), nullable=False),
        sa.Column("include_bands", sa.JSON(), nullable=False),
        sa.Column("email_subject", sa.Text(), nullable=False),
        sa.Column("email_body", sa.Text(), nullable=False),
        sa.Column("auto_remind", sa.Boolean(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.String(32), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_drive_outreach_drive_id", "drive_outreach", ["drive_id"])
    op.create_index("ix_drive_outreach_institution_id", "drive_outreach", ["institution_id"])
    op.create_table(
        "outreach_candidates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("outreach_id", sa.String(32), sa.ForeignKey("drive_outreach.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("academic_status", sa.String(20), nullable=False),
        sa.Column("academic_reasons", sa.JSON(), nullable=False),
        sa.Column("resume_status", sa.String(20), nullable=False),
        sa.Column("resume_error", sa.Text(), nullable=False),
        sa.Column("resume_candidate_id", sa.String(32), nullable=True),
        sa.Column("resume_version", sa.String(40), nullable=True),
        sa.Column("derived", sa.JSON(), nullable=False),
        sa.Column("scores", sa.JSON(), nullable=False),
        sa.Column("suitability", sa.Float(), nullable=True),
        sa.Column("band", sa.String(8), nullable=True),
        sa.Column("included", sa.Boolean(), nullable=False),
        sa.Column("email_status", sa.String(10), nullable=False),
        sa.Column("email_attempts", sa.Integer(), nullable=False),
        sa.Column("email_error", sa.Text(), nullable=False),
        sa.Column("email_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reminders_sent", sa.Integer(), nullable=False),
        sa.Column("last_reminder_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response", sa.String(10), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("outreach_id", "student_id", name="uq_outreach_student"),
    )
    op.create_index("ix_outreach_candidates_outreach_id", "outreach_candidates", ["outreach_id"])
    op.create_index("ix_outreach_candidates_student_id", "outreach_candidates", ["student_id"])


def downgrade() -> None:
    op.drop_index("ix_outreach_candidates_student_id", table_name="outreach_candidates")
    op.drop_index("ix_outreach_candidates_outreach_id", table_name="outreach_candidates")
    op.drop_table("outreach_candidates")
    op.drop_index("ix_drive_outreach_institution_id", table_name="drive_outreach")
    op.drop_index("ix_drive_outreach_drive_id", table_name="drive_outreach")
    op.drop_table("drive_outreach")
