"""tasks and assignment

Phase 4 of v2: a task list per lead (replacing the single next action),
automatic least-loaded assignment, and the people in its pool.

Every existing next action (or bare due date) becomes an open task, assigned
to the lead's owner. The lead keeps `next_action` / `next_action_due`, now a
copy of its earliest open task, so nothing that reads them changes.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('lead_tasks',
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('lead_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('due', sa.Date(), nullable=True),
    sa.Column('assignee_id', sa.Integer(), nullable=True),
    sa.Column('done_at', sa.DateTime(), nullable=True),
    sa.Column('done_by_label', sa.String(length=200), nullable=False),
    sa.Column('created_by_label', sa.String(length=200), nullable=False),
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['assignee_id'], ['users.id'], name='fk_lead_tasks_assignee_id_users', ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['lead_id'], ['leads.id'], name='fk_lead_tasks_lead_id_leads', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_lead_tasks_assignee_id'), 'lead_tasks', ['assignee_id'], unique=False)
    op.create_index(op.f('ix_lead_tasks_due'), 'lead_tasks', ['due'], unique=False)
    op.create_index(op.f('ix_lead_tasks_lead_id'), 'lead_tasks', ['lead_id'], unique=False)
    op.create_index(op.f('ix_lead_tasks_organization_id'), 'lead_tasks', ['organization_id'], unique=False)
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_assign', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('takes_new_leads', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('last_assigned_at', sa.DateTime(), nullable=True))

    # Each lead's next action becomes its first task.
    op.execute(
        "INSERT INTO lead_tasks (organization_id, lead_id, title, due, assignee_id, done_by_label, "
        "created_by_label, created_at, updated_at) "
        "SELECT organization_id, id, CASE WHEN next_action <> '' THEN next_action ELSE 'Follow up' END, "
        "next_action_due, owner_id, '', 'upgrade', updated_at, updated_at FROM leads "
        "WHERE next_action <> '' OR next_action_due IS NOT NULL"
    )
    # A bare due date had no text; the lead now shows its task's title.
    op.execute("UPDATE leads SET next_action = 'Follow up' "
               "WHERE next_action = '' AND next_action_due IS NOT NULL")


def downgrade() -> None:
    # Leads keep next_action / next_action_due (their earliest open task), as before phase 4.
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('last_assigned_at')
        batch_op.drop_column('takes_new_leads')
    with op.batch_alter_table('organizations', schema=None) as batch_op:
        batch_op.drop_column('auto_assign')
    op.drop_index(op.f('ix_lead_tasks_organization_id'), table_name='lead_tasks')
    op.drop_index(op.f('ix_lead_tasks_lead_id'), table_name='lead_tasks')
    op.drop_index(op.f('ix_lead_tasks_due'), table_name='lead_tasks')
    op.drop_index(op.f('ix_lead_tasks_assignee_id'), table_name='lead_tasks')
    op.drop_table('lead_tasks')
