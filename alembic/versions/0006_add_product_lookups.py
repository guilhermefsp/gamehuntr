"""product_lookups (matcher attempts for Tray store products)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_lookups",
        sa.Column("key", sa.String(96), primary_key=True),
        sa.Column("title", sa.String(512), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("game_id", sa.Integer(), sa.ForeignKey("games.ludopedia_id"), nullable=True),
        sa.Column("detail", sa.String(256), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempted_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("product_lookups")
