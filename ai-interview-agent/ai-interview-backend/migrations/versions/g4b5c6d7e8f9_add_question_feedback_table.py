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
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = 'question_feedback'

    # Some existing deployments created this model through metadata.create_all
    # before the Alembic revision was applied. Accept a structurally complete
    # table, but fail loudly if it is only partially present.
    if inspector.has_table(table_name):
        existing_columns = {column['name'] for column in inspector.get_columns(table_name)}
        required_columns = {
            'id', 'user_id', 'interview_id', 'question_bank_id', 'question_text',
            'feedback_type', 'content', 'status', 'admin_notes', 'resolved_by',
            'created_at', 'updated_at',
        }
        missing_columns = required_columns - existing_columns
        if missing_columns:
            missing = ', '.join(sorted(missing_columns))
            raise RuntimeError(f'Existing {table_name} table is missing columns: {missing}')
    else:
        op.create_table(
            table_name,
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

    inspector = sa.inspect(bind)
    existing_indexes = {index['name'] for index in inspector.get_indexes(table_name)}
    if 'ix_question_feedback_id' not in existing_indexes:
        op.create_index('ix_question_feedback_id', table_name, ['id'])
    if 'ix_question_feedback_status' not in existing_indexes:
        op.create_index('ix_question_feedback_status', table_name, ['status'])


def downgrade():
    op.drop_index('ix_question_feedback_status')
    op.drop_index('ix_question_feedback_id')
    op.drop_table('question_feedback')
