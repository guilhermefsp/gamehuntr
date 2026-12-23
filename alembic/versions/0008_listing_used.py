"""listings.used (seminovo/avariado/bazar store items), backfilled from product name

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("listings", sa.Column("used", sa.Boolean(), nullable=False, server_default="false"))
    # keep in sync with store_sync.USED_RE
    op.execute(r"UPDATE listings SET used = true WHERE store_product_name ~* "
               r"'\y(semi-?novo|usad[oa]|avariad[oa]|bazar|open ?box|caixa danificada)\y'")


def downgrade() -> None:
    op.drop_column("listings", "used")
