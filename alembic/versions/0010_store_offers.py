"""store_offers (last catalog per store; store_sync fetch/match split)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "store_offers",
        sa.Column("store", sa.String(128), primary_key=True),
        sa.Column("product_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("brand", sa.String(128), nullable=True),
        sa.Column("ean", sa.String(32), nullable=True),
        sa.Column("price_brl", sa.Numeric(10, 2), nullable=False),
        sa.Column("in_stock", sa.Boolean(), nullable=False),
        sa.Column("url", sa.String(1024), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("store_offers")
