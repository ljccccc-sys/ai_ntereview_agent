"""add question applicability metadata

Revision ID: j7e8f9a0b1c2
Revises: i6d7e8f9a0b1
Create Date: 2026-08-05
"""

from alembic import op
import sqlalchemy as sa


revision = "j7e8f9a0b1c2"
down_revision = "i6d7e8f9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "question_bank",
        sa.Column(
            "scope",
            sa.String(length=30),
            nullable=False,
            server_default="position_specific",
        ),
    )
    # Nullable during the compatibility window so an older app instance can still insert rows.
    op.add_column(
        "question_bank",
        sa.Column("primary_position_tag", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "question_bank",
        sa.Column("domain_tag", sa.String(length=30), nullable=False, server_default="general"),
    )
    op.add_column(
        "question_bank",
        sa.Column("review_status", sa.String(length=20), nullable=False, server_default="pending"),
    )

    op.create_check_constraint(
        "ck_question_bank_scope",
        "question_bank",
        "scope IN ('position_specific', 'domain_shared', 'general')",
    )
    op.create_check_constraint(
        "ck_question_bank_domain_tag",
        "question_bank",
        "domain_tag IN ('backend', 'frontend', 'ai', 'general')",
    )
    op.create_check_constraint(
        "ck_question_bank_review_status",
        "question_bank",
        "review_status IN ('pending', 'approved', 'rejected')",
    )
    op.create_index("ix_question_bank_scope", "question_bank", ["scope"])
    op.create_index(
        "ix_question_bank_primary_position_tag",
        "question_bank",
        ["primary_position_tag"],
    )
    op.create_index("ix_question_bank_domain_tag", "question_bank", ["domain_tag"])
    op.create_index("ix_question_bank_review_status", "question_bank", ["review_status"])

    op.execute(
        """
        UPDATE question_bank
        SET primary_position_tag = position_tag,
            scope = 'position_specific',
            review_status = 'pending',
            domain_tag = CASE
                WHEN lower(position_tag) ~ '(frontend|vue|react)' THEN 'frontend'
                WHEN lower(position_tag) ~ '(^ai_|_ai$|llm|machine_learning|data_science)' THEN 'ai'
                WHEN lower(position_tag) ~ '(backend|server|java|python|golang)' THEN 'backend'
                ELSE 'general'
            END
        """
    )

    op.create_table(
        "question_applicable_positions",
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("position_tag", sa.String(length=100), nullable=False),
        sa.Column("applicability", sa.String(length=20), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "applicability IN ('primary', 'compatible')",
            name="ck_question_applicable_positions_applicability",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["admins.id"]),
        sa.ForeignKeyConstraint(["question_id"], ["question_bank.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("question_id", "position_tag"),
    )
    op.create_index(
        "ix_question_applicable_positions_position_tag",
        "question_applicable_positions",
        ["position_tag"],
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_question_applicable_positions_primary
        ON question_applicable_positions (question_id)
        WHERE applicability = 'primary'
        """
    )
    op.execute(
        """
        INSERT INTO question_applicable_positions (
            question_id, position_tag, applicability, created_by, created_at
        )
        SELECT id, position_tag, 'primary', created_by, created_at
        FROM question_bank
        ON CONFLICT (question_id, position_tag) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_question_applicable_positions_primary")
    op.drop_index(
        "ix_question_applicable_positions_position_tag",
        table_name="question_applicable_positions",
    )
    op.drop_table("question_applicable_positions")
    op.drop_index("ix_question_bank_review_status", table_name="question_bank")
    op.drop_index("ix_question_bank_domain_tag", table_name="question_bank")
    op.drop_index("ix_question_bank_primary_position_tag", table_name="question_bank")
    op.drop_index("ix_question_bank_scope", table_name="question_bank")
    op.drop_constraint("ck_question_bank_review_status", "question_bank", type_="check")
    op.drop_constraint("ck_question_bank_domain_tag", "question_bank", type_="check")
    op.drop_constraint("ck_question_bank_scope", "question_bank", type_="check")
    op.drop_column("question_bank", "review_status")
    op.drop_column("question_bank", "domain_tag")
    op.drop_column("question_bank", "primary_position_tag")
    op.drop_column("question_bank", "scope")
