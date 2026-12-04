"""platform users and lead ownership

v2 moves sign-in to WorkflowHub. Users gain the platform's id, roles become
admin / user, and a lead's free-text `owner` becomes a real user (`owner_id`)
plus `created_by_id`, which together decide who may see it.

Existing owner names are matched to users by name or email. A name with no
matching user is kept in the lead's notes rather than silently dropped.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("platform_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("last_seen_at", sa.DateTime(), nullable=True))
        batch_op.alter_column("email", existing_type=sa.VARCHAR(length=320), nullable=True)
        batch_op.create_index(batch_op.f("ix_users_platform_id"), ["platform_id"], unique=True)

    # v1 had one operator ("owner"); it administered everything.
    op.execute("UPDATE users SET role = 'admin' WHERE role = 'owner'")
    op.execute("UPDATE users SET role = 'user' WHERE role <> 'admin'")

    with op.batch_alter_table("leads", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("created_by_id", sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f("ix_leads_created_by_id"), ["created_by_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_leads_owner_id"), ["owner_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_leads_owner_id_users", "users", ["owner_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_foreign_key(
            "fk_leads_created_by_id_users", "users", ["created_by_id"], ["id"], ondelete="SET NULL"
        )

    # Carry free-text owners across: match a user by name or email.
    op.execute(
        """
        UPDATE leads SET owner_id = (
            SELECT MIN(u.id) FROM users u
            WHERE u.organization_id = leads.organization_id
              AND (LOWER(u.full_name) = LOWER(leads.owner) OR LOWER(u.email) = LOWER(leads.owner))
        )
        WHERE leads.owner <> ''
        """
    )
    # No matching user: keep the name where a person will still see it.
    op.execute(
        """
        UPDATE leads
        SET notes = CASE WHEN notes = '' THEN 'Owner before v2: ' || owner
                         ELSE notes || ' | Owner before v2: ' || owner END
        WHERE owner <> '' AND owner_id IS NULL
        """
    )

    with op.batch_alter_table("leads", schema=None) as batch_op:
        batch_op.drop_index("ix_leads_owner")
        batch_op.drop_column("owner")


def downgrade() -> None:
    with op.batch_alter_table("leads", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("owner", sa.VARCHAR(length=200), nullable=False, server_default="")
        )
        batch_op.create_index("ix_leads_owner", ["owner"], unique=False)

    op.execute(
        """
        UPDATE leads SET owner = COALESCE(
            (SELECT COALESCE(NULLIF(u.full_name, ''), u.email, '') FROM users u WHERE u.id = leads.owner_id), ''
        )
        """
    )

    with op.batch_alter_table("leads", schema=None) as batch_op:
        batch_op.drop_constraint("fk_leads_created_by_id_users", type_="foreignkey")
        batch_op.drop_constraint("fk_leads_owner_id_users", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_leads_owner_id"))
        batch_op.drop_index(batch_op.f("ix_leads_created_by_id"))
        batch_op.drop_column("created_by_id")
        batch_op.drop_column("owner_id")

    op.execute("UPDATE users SET role = 'owner' WHERE role = 'admin'")
    op.execute("UPDATE users SET role = 'member' WHERE role <> 'owner'")
    op.execute("UPDATE users SET email = 'user-' || id || '@localhost' WHERE email IS NULL")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_users_platform_id"))
        batch_op.alter_column("email", existing_type=sa.VARCHAR(length=320), nullable=False)
        batch_op.drop_column("last_seen_at")
        batch_op.drop_column("platform_id")
