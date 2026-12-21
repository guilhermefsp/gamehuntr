"""asin_lookups (Haiku matcher attempts), game_asins (many ASINs per game), listings.asin

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asin_lookups",
        sa.Column("asin", sa.String(16), primary_key=True),
        sa.Column("title", sa.String(512), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("game_id", sa.Integer(), sa.ForeignKey("games.ludopedia_id"), nullable=True),
        sa.Column("detail", sa.String(256), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempted_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "game_asins",
        sa.Column("asin", sa.String(16), primary_key=True),
        sa.Column("game_id", sa.Integer(), sa.ForeignKey("games.ludopedia_id"), nullable=False),
        sa.Column("imported", sa.Boolean(), nullable=True),
        sa.Column("seller", sa.String(128), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_game_asins_game_id", "game_asins", ["game_id"])
    op.add_column("listings", sa.Column("asin", sa.String(16), nullable=True))
    op.create_index("ix_listings_asin", "listings", ["asin"])
    # Backfill: existing primary ASINs, and tag the existing Amazon listing with it
    op.execute("INSERT INTO game_asins (asin, game_id) SELECT asin, ludopedia_id FROM games WHERE asin IS NOT NULL")
    op.execute(
        "UPDATE listings l SET asin = g.asin FROM games g, stores s "
        "WHERE l.game_id = g.ludopedia_id AND l.store_id = s.id "
        "AND s.name = 'Amazon BR' AND g.asin IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_listings_asin", "listings")
    op.drop_column("listings", "asin")
    op.drop_index("ix_game_asins_game_id", "game_asins")
    op.drop_table("game_asins")
    op.drop_table("asin_lookups")
