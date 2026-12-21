"""create game_eans (barcodes per game, cross-store matching); listings.ean (per-edition prices)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "game_eans",
        sa.Column("ean", sa.String(14), primary_key=True),
        sa.Column("game_id", sa.Integer(), sa.ForeignKey("games.ludopedia_id"), nullable=False),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_game_eans_game_id", "game_eans", ["game_id"])
    op.add_column("listings", sa.Column("ean", sa.String(14), nullable=True))
    op.create_index("ix_listings_ean", "listings", ["ean"])


def downgrade() -> None:
    op.drop_index("ix_listings_ean", table_name="listings")
    op.drop_column("listings", "ean")
    op.drop_index("ix_game_eans_game_id", table_name="game_eans")
    op.drop_table("game_eans")
