"""add hybrid retrieval fields

Revision ID: i6d7e8f9a0b1
Revises: h5c6d7e8f9a0
Create Date: 2026-08-04
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "i6d7e8f9a0b1"
down_revision = "h5c6d7e8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.add_column("question_bank", sa.Column("search_text", sa.Text(), nullable=False, server_default=""))
    op.add_column("question_bank", sa.Column("embedding_version", sa.String(length=50), nullable=True))
    op.add_column("knowledge_chunks", sa.Column("search_text", sa.Text(), nullable=False, server_default=""))
    op.add_column("knowledge_chunks", sa.Column("embedding_version", sa.String(length=50), nullable=True))
    op.add_column("interviews", sa.Column("retrieval_version", sa.String(length=50), nullable=True))
    op.add_column("interviews", sa.Column("retrieval_metadata", JSONB(), nullable=True))

    op.execute(
        """
        UPDATE question_bank
        SET search_text = lower(concat_ws(
            ' ', question, reference_answer, tags::text, key_points::text
        ))
        """
    )
    op.execute("UPDATE knowledge_chunks SET search_text = lower(content)")
    op.execute(
        "CREATE INDEX ix_question_bank_search_text_trgm "
        "ON question_bank USING gin (search_text gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_knowledge_chunks_search_text_trgm "
        "ON knowledge_chunks USING gin (search_text gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_knowledge_chunks_search_text_trgm")
    op.execute("DROP INDEX IF EXISTS ix_question_bank_search_text_trgm")
    op.drop_column("interviews", "retrieval_metadata")
    op.drop_column("interviews", "retrieval_version")
    op.drop_column("knowledge_chunks", "embedding_version")
    op.drop_column("knowledge_chunks", "search_text")
    op.drop_column("question_bank", "embedding_version")
    op.drop_column("question_bank", "search_text")
