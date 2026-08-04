"""harden interview workflow

Revision ID: h5c6d7e8f9a0
Revises: g4b5c6d7e8f9
Create Date: 2026-08-04
"""

from alembic import op
import sqlalchemy as sa


revision = "h5c6d7e8f9a0"
down_revision = "g4b5c6d7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("interviews", sa.Column("position_tag", sa.String(length=100), nullable=True))
    op.add_column(
        "interviews",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_index("ix_interviews_position_tag", "interviews", ["position_tag"], unique=False)

    op.add_column(
        "interview_messages",
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "interview_messages",
        sa.Column("evaluation_status", sa.String(length=20), nullable=True),
    )

    # Keep historical rows intact. Only messages created by the new contract have a key.
    op.execute(
        """
        UPDATE interviews AS i
        SET position_tag = p.position_tag
        FROM position_templates AS p
        WHERE i.position_tag IS NULL
          AND i.target_position IS NOT NULL
          AND (
              lower(trim(i.target_position)) = lower(trim(p.position_tag))
              OR regexp_replace(lower(i.target_position), '\\s+', '', 'g') =
                 regexp_replace(lower(p.title), '\\s+', '', 'g')
          )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_new_candidate_answer_per_question
        ON interview_messages (interview_id, question_index)
        WHERE role = 'candidate' AND idempotency_key IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_interview_message_idempotency_key
        ON interview_messages (idempotency_key)
        WHERE idempotency_key IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_interview_message_idempotency_key")
    op.execute("DROP INDEX IF EXISTS uq_new_candidate_answer_per_question")
    op.drop_column("interview_messages", "evaluation_status")
    op.drop_column("interview_messages", "idempotency_key")
    op.drop_index("ix_interviews_position_tag", table_name="interviews")
    op.drop_column("interviews", "version")
    op.drop_column("interviews", "position_tag")
