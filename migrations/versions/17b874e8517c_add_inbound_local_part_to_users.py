"""add inbound_local_part to users

Revision ID: 17b874e8517c
Revises: 2e215cbe92c7
Create Date: 2026-11-30 20:27:22.957253

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.users.domain import generate_inbound_local_part

# revision identifiers, used by Alembic.
revision: str = "17b874e8517c"
down_revision: str | Sequence[str] | None = "2e215cbe92c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add inbound_local_part as nullable, backfill existing users, then enforce NOT NULL."""
    op.add_column("users", sa.Column("inbound_local_part", sa.String(length=64), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, email FROM users ORDER BY created_at, id")).fetchall()
    used_local_parts: set[str] = set()
    for user_id, email in rows:
        local_part = generate_inbound_local_part(email)
        while local_part in used_local_parts:
            local_part = generate_inbound_local_part(email)
        used_local_parts.add(local_part)
        conn.execute(
            sa.text("UPDATE users SET inbound_local_part = :local_part WHERE id = :id"),
            {"local_part": local_part, "id": user_id},
        )

    op.alter_column(
        "users",
        "inbound_local_part",
        existing_type=sa.String(length=64),
        nullable=False,
    )
    op.create_index(
        op.f("ix_users_inbound_local_part"),
        "users",
        ["inbound_local_part"],
        unique=True,
    )


def downgrade() -> None:
    """Drop inbound_local_part index and column."""
    op.drop_index(op.f("ix_users_inbound_local_part"), table_name="users")
    op.drop_column("users", "inbound_local_part")
