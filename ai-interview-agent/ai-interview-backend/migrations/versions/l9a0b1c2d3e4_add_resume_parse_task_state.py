"""add durable resume parse task state

Revision ID: l9a0b1c2d3e4
Revises: k8f9a0b1c2d3
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa


revision = "l9a0b1c2d3e4"
down_revision = "k8f9a0b1c2d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resumes", sa.Column("progress", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("resumes", sa.Column("stage", sa.String(length=50), nullable=False, server_default="pending"))
    op.add_column("resumes", sa.Column("error_message", sa.Text(), nullable=True))
    op.add_column("resumes", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("resumes", sa.Column("celery_task_id", sa.String(length=255), nullable=True))
    op.add_column("resumes", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("resumes", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE resumes SET status = 'pending' WHERE status IS NULL")
    op.alter_column("resumes", "status", existing_type=sa.String(length=20), nullable=False, server_default="pending")
    op.create_index("ix_resumes_status", "resumes", ["status"], unique=False)
    op.create_unique_constraint("uq_resumes_celery_task_id", "resumes", ["celery_task_id"])


def downgrade() -> None:
    op.drop_constraint("uq_resumes_celery_task_id", "resumes", type_="unique")
    op.drop_index("ix_resumes_status", table_name="resumes")
    op.drop_column("resumes", "completed_at")
    op.drop_column("resumes", "started_at")
    op.drop_column("resumes", "celery_task_id")
    op.drop_column("resumes", "retry_count")
    op.drop_column("resumes", "error_message")
    op.drop_column("resumes", "stage")
    op.drop_column("resumes", "progress")
