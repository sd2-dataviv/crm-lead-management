"""ai assistant

Phase 3 of v2: the AI job queue (which also records every AI output with its
model and prompt version), per-organisation AI switches and limit, and who set
a lead's score.

Existing leads keep their score; their source is "" (sender or import), so the
AI may re-score them. Nothing else changes for existing data.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-04
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('ai_jobs',
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('priority', sa.Integer(), nullable=False),
    sa.Column('trigger', sa.String(length=32), nullable=False),
    sa.Column('requested_by_id', sa.Integer(), nullable=True),
    sa.Column('requested_by_label', sa.String(length=200), nullable=False),
    sa.Column('params', sa.JSON(), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('run_after', sa.DateTime(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.Column('error', sa.Text(), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('prompt_version', sa.String(length=32), nullable=False),
    sa.Column('input_hash', sa.String(length=64), nullable=False),
    sa.Column('output', sa.JSON(), nullable=False),
    sa.Column('tokens_in', sa.Integer(), nullable=False),
    sa.Column('tokens_out', sa.Integer(), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('review', sa.String(length=16), nullable=False),
    sa.Column('reviewed_by_label', sa.String(length=200), nullable=False),
    sa.Column('reviewed_at', sa.DateTime(), nullable=True),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name='fk_ai_jobs_lead_id_leads', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['requested_by_id'], ['users.id'], name='fk_ai_jobs_requested_by_id_users', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_ai_jobs_queue', 'ai_jobs', ['status', 'run_after'], unique=False)
    op.create_index('ix_ai_jobs_org_created', 'ai_jobs', ['organization_id', 'created_at'], unique=False)
    op.create_index('ix_ai_jobs_lead_kind', 'ai_jobs', ['lead_id', 'kind'], unique=False)
    op.create_index(op.f('ix_ai_jobs_input_hash'), 'ai_jobs', ['input_hash'], unique=False)
    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.add_column(sa.Column('score_source', sa.String(length=16), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('ai_scored_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ai_enabled', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('ai_auto_score', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('ai_daily_limit', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.drop_column('ai_daily_limit')
        batch_op.drop_column('ai_auto_score')
        batch_op.drop_column('ai_enabled')
    with op.batch_alter_table('leads', schema=None) as batch_op:
        batch_op.drop_column('ai_scored_at')
        batch_op.drop_column('score_source')
    op.drop_index(op.f('ix_ai_jobs_input_hash'), table_name='ai_jobs')
    op.drop_index('ix_ai_jobs_lead_kind', table_name='ai_jobs')
    op.drop_index('ix_ai_jobs_org_created', table_name='ai_jobs')
    op.drop_index('ix_ai_jobs_queue', table_name='ai_jobs')
    op.drop_table('ai_jobs')
