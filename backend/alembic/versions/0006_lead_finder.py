"""lead finder

Phase 5 of v2: saved searches for companies (OpenStreetMap + their own
websites) and the prospects they find, waiting for a person to accept or
dismiss them.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006'
down_revision: Union[str, None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('prospect_searches',
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('category', sa.String(length=64), nullable=False),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('area', sa.String(length=200), nullable=False),
    sa.Column('keywords', sa.String(length=300), nullable=False),
    sa.Column('fit_profile', sa.Text(), nullable=False),
    sa.Column('max_results', sa.Integer(), nullable=False),
    sa.Column('created_by_label', sa.String(length=200), nullable=False),
    sa.Column('run_status', sa.String(length=16), nullable=False),
    sa.Column('run_started_at', sa.DateTime(), nullable=True),
    sa.Column('run_finished_at', sa.DateTime(), nullable=True),
    sa.Column('run_by_label', sa.String(length=200), nullable=False),
    sa.Column('run_error', sa.Text(), nullable=False),
    sa.Column('run_counts', sa.JSON(), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_prospect_searches_organization_id'), 'prospect_searches', ['organization_id'], unique=False)
    op.create_table('prospects',
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('search_id', sa.Integer(), nullable=True),
    sa.Column('source_ref', sa.String(length=100), nullable=False),
    sa.Column('source_url', sa.String(length=500), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=False),
    sa.Column('address', sa.String(length=300), nullable=False),
    sa.Column('city', sa.String(length=200), nullable=False),
    sa.Column('website', sa.String(length=500), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('phone', sa.String(length=60), nullable=False),
    sa.Column('website_status', sa.String(length=16), nullable=False),
    sa.Column('website_checked_at', sa.DateTime(), nullable=True),
    sa.Column('about', sa.Text(), nullable=False),
    sa.Column('fit_score', sa.Float(), nullable=True),
    sa.Column('fit_reason', sa.Text(), nullable=False),
    sa.Column('industry', sa.String(length=100), nullable=False),
    sa.Column('fit_scored_at', sa.DateTime(), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=True),
    sa.Column('decided_by_label', sa.String(length=200), nullable=False),
    sa.Column('decided_at', sa.DateTime(), nullable=True),
    sa.Column('dismiss_reason', sa.String(length=300), nullable=False),
    sa.Column('source_data', sa.JSON(), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name='fk_prospects_lead_id_leads', ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['search_id'], ['prospect_searches.id'], name='fk_prospects_search_id_prospect_searches', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('organization_id', 'source_ref', name='uq_prospects_org_source_ref')
    )
    op.create_index('ix_prospects_org_status', 'prospects', ['organization_id', 'status'], unique=False)
    op.create_index(op.f('ix_prospects_search_id'), 'prospects', ['search_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_prospects_search_id'), table_name='prospects')
    op.drop_index('ix_prospects_org_status', table_name='prospects')
    op.drop_table('prospects')
    op.drop_index(op.f('ix_prospect_searches_organization_id'), table_name='prospect_searches')
    op.drop_table('prospect_searches')
