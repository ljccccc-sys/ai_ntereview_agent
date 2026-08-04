"""add question_feedback table

Revision ID: g4b5c6d7e8f9
Revises: e2f3a4b5c6d7
Create Date: 2026-07-20

"""
from alembic import op
import sqlalchemy as sa

revision = 'g4b5c6d7e8f9'
down_revision = 'f3a4b5c6d7e8'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'question_feedback',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('interview_id', sa.Integer(), sa.ForeignKey('interviews.id'), nullable=False),
        sa.Column('question_bank_id', sa.Integer(), sa.ForeignKey('question_bank.id'), nullable=True),
        sa.Column('question_text', sa.Text(), nullable=False),
        sa.Column('feedback_type', sa.String(30), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='pending'),
        sa.Column('admin_notes', sa.Text(), nullable=True),
        sa.Column('resolved_by', sa.Integer(), sa.ForeignKey('admins.id'), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_question_feedback_id', 'question_feedback', ['id'])
    op.create_index('ix_question_feedback_status', 'question_feedback', ['status'])


def downgrade():
    op.drop_index('ix_question_feedback_status')
    op.drop_index('ix_question_feedback_id')
    op.drop_table('question_feedback')
