"""games: original_title, is_expansion, base_game_id, bgg_type, base_source, base_conflict,
enriched_at; filled by scripts/enrich_games.py

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

COLS = [
    ("original_title", sa.String(256)),
    ("is_expansion", sa.Boolean()),
    ("base_game_id", sa.Integer()),
    ("bgg_type", sa.String(32)),
    ("base_source", sa.String(16)),
    ("base_conflict", sa.Boolean()),
    ("enriched_at", sa.DateTime()),
]


def upgrade() -> None:
    for name, typ in COLS:
        op.add_column("games", sa.Column(name, typ, nullable=True))
    op.create_foreign_key("games_base_game_id_fkey", "games", "games", ["base_game_id"], ["ludopedia_id"])


def downgrade() -> None:
    op.drop_constraint("games_base_game_id_fkey", "games", type_="foreignkey")
    for name, _ in reversed(COLS):
        op.drop_column("games", name)
