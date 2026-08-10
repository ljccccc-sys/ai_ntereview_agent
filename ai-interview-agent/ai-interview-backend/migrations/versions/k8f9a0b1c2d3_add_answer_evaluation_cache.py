"""add versioned answer evaluation cache

Revision ID: k8f9a0b1c2d3
Revises: j7e8f9a0b1c2
Create Date: 2026-08-10
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "k8f9a0b1c2d3"
down_revision = "j7e8f9a0b1c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "question_bank",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("interview_messages", sa.Column("evaluation_fingerprint", sa.String(64), nullable=True))
    op.add_column("interview_messages", sa.Column("evaluation_version", sa.String(50), nullable=True))
    op.add_column("interview_messages", sa.Column("evaluation_source", sa.String(20), nullable=True))
    op.add_column("interview_messages", sa.Column("evaluation_details", sa.Text(), nullable=True))
    op.create_index(
        "ix_interview_messages_evaluation_fingerprint",
        "interview_messages",
        ["evaluation_fingerprint"],
    )

    op.create_table(
        "answer_evaluation_cache",
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=True),
        sa.Column("question_id", sa.Integer(), nullable=True),
        sa.Column("question_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("rubric_version", sa.String(50), nullable=False),
        sa.Column("prompt_version", sa.String(50), nullable=False),
        sa.Column("model_name", sa.String(100), nullable=False),
        sa.Column("score", sa.DECIMAL(3, 1), nullable=False),
        sa.Column("evaluation", postgresql.JSONB(), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("fingerprint"),
    )
    op.create_index("ix_answer_evaluation_cache_tenant_id", "answer_evaluation_cache", ["tenant_id"])
    op.create_index("ix_answer_evaluation_cache_question_id", "answer_evaluation_cache", ["question_id"])
    op.create_index(
        "ix_answer_evaluation_cache_question",
        "answer_evaluation_cache",
        ["question_id", "question_revision"],
    )


def downgrade() -> None:
    op.drop_index("ix_answer_evaluation_cache_question", table_name="answer_evaluation_cache")
    op.drop_index("ix_answer_evaluation_cache_question_id", table_name="answer_evaluation_cache")
    op.drop_index("ix_answer_evaluation_cache_tenant_id", table_name="answer_evaluation_cache")
    op.drop_table("answer_evaluation_cache")
    op.drop_index("ix_interview_messages_evaluation_fingerprint", table_name="interview_messages")
    op.drop_column("interview_messages", "evaluation_details")
    op.drop_column("interview_messages", "evaluation_source")
    op.drop_column("interview_messages", "evaluation_version")
    op.drop_column("interview_messages", "evaluation_fingerprint")
    op.drop_column("question_bank", "revision")
