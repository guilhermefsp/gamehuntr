"""listings.store_product_id / store_product_name / matched_by (review store matches)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("listings", sa.Column("store_product_id", sa.String(64), nullable=True))
    op.add_column("listings", sa.Column("store_product_name", sa.String(512), nullable=True))
    op.add_column("listings", sa.Column("matched_by", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("listings", "matched_by")
    op.drop_column("listings", "store_product_name")
    op.drop_column("listings", "store_product_id")
