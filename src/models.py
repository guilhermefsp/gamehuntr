from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database import Base


class Game(Base):
    __tablename__ = "games"

    ludopedia_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bgg_id: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)
    bgg_rating: Mapped[float | None] = mapped_column(Numeric(4, 2), nullable=True)
    bgg_weight: Mapped[float | None] = mapped_column(Numeric(4, 2), nullable=True)
    bgg_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    asin: Mapped[str | None] = mapped_column(String(16), nullable=True, unique=True)
    ludopedia_link: Mapped[str | None] = mapped_column(String(512), nullable=True)
    title: Mapped[str] = mapped_column(String(256))
    original_title: Mapped[str | None] = mapped_column(String(256), nullable=True)  # Ludopedia nm_original
    # Filled by src.jobs.enrich_games (enriched_at None = not yet).
    is_expansion: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # Ludopedia tp_jogo
    base_game_id: Mapped[int | None] = mapped_column(ForeignKey("games.ludopedia_id"), nullable=True)
    bgg_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # boardgame|boardgameexpansion|boardgameaccessory
    base_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # bgg|ludopedia|name-only
    base_conflict: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # sources disagree -> review
    enriched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    thumbnail: Mapped[str | None] = mapped_column(String(512), nullable=True)
    min_players: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_players: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qt_quer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    listings: Mapped[list["Listing"]] = relationship(back_populates="game")
    eans: Mapped[list["GameEan"]] = relationship(back_populates="game")
    asins: Mapped[list["GameAsin"]] = relationship(back_populates="game")
    ludopedia_listings: Mapped[list["LudopediaListing"]] = relationship(back_populates="game")


class GameEan(Base):
    """Barcodes for a game. Many per game (printings/editions); each EAN → one game.
    Stored as 14-digit GTIN — see src.ean.normalize_ean."""
    __tablename__ = "game_eans"

    ean: Mapped[str] = mapped_column(String(14), primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.ludopedia_id"), index=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    game: Mapped["Game"] = relationship(back_populates="eans")


class GameAsin(Base):
    """Amazon ASINs for a game. Many per game (national + imported listings); each
    ASIN → one game. Game.asin stays the primary one (Creators API, "fix" button).
    imported/seller = last product-page check (src.scrapers.amazon_product)."""
    __tablename__ = "game_asins"

    asin: Mapped[str] = mapped_column(String(16), primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.ludopedia_id"), index=True)
    imported: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    seller: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    game: Mapped["Game"] = relationship(back_populates="asins")


class AsinLookup(Base):
    """One row per wishlist ASIN the matcher tried (src.asin_matcher). Stops daily
    re-asking Haiku about the same item. status: matched | no_match | not_game |
    error (error = retried next run; delete a row to force a retry)."""
    __tablename__ = "asin_lookups"

    asin: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.ludopedia_id"), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(256), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    attempted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class ProductLookup(Base):
    """Matcher attempts for store products (src.jobs.store_sync). key = "ean:<gtin14>"
    (one try per barcode, shared by all stores) or "tray:<host>:<id>" (no EAN).
    Same statuses as AsinLookup."""
    __tablename__ = "product_lookups"

    key: Mapped[str] = mapped_column(String(96), primary_key=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    game_id: Mapped[int | None] = mapped_column(ForeignKey("games.ludopedia_id"), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(256), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    attempted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class StoreOffer(Base):
    """Last complete catalog of each synced store (store_sync.fetch); store_sync.match
    runs Haiku on the unresolved ones and lists them without refetching."""
    __tablename__ = "store_offers"

    store: Mapped[str] = mapped_column(String(128), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(512))
    brand: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ean: Mapped[str | None] = mapped_column(String(32), nullable=True)
    price_brl: Mapped[float] = mapped_column(Numeric(10, 2))
    in_stock: Mapped[bool] = mapped_column(Boolean)
    url: Mapped[str] = mapped_column(String(1024))
    fetched_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    @staticmethod
    def row(store: str, offer: dict, fetched_at: datetime) -> dict:
        """Insert values for a scraper offer (src.scrapers.tray/nuvemshop)."""
        return {"store": store, "product_id": offer["id"], "name": offer["name"][:512],
                "brand": (offer.get("brand") or "")[:128] or None, "ean": offer.get("ean"),
                "price_brl": offer["price_brl"], "in_stock": offer["in_stock"],
                "url": offer["url"][:1024], "fetched_at": fetched_at}

    def to_offer(self) -> dict:
        return {"id": self.product_id, "name": self.name, "brand": self.brand, "ean": self.ean,
                "price_brl": float(self.price_brl), "in_stock": self.in_stock, "url": self.url}


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    base_url: Mapped[str] = mapped_column(String(256))
    affiliate_tag: Mapped[str | None] = mapped_column(String(128), nullable=True)

    listings: Mapped[list["Listing"]] = relationship(back_populates="store")


class Listing(Base):
    __tablename__ = "listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.ludopedia_id"))
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    url: Mapped[str] = mapped_column(String(1024))
    price_brl: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    in_stock: Mapped[bool] = mapped_column(Boolean, default=True)
    # Edition barcode (14-digit GTIN). NULL = store has no barcode (Amazon wishlist,
    # Ludopedia C2C). Keyed with (game, store): one listing per edition per store,
    # so deluxe/standard prices never mix in comparisons or lowest-ever.
    ean: Mapped[str | None] = mapped_column(String(14), nullable=True, index=True)
    # Amazon: one listing per ASIN (national and imported offers of a game differ)
    asin: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    # The store's own product (Tray product id / ASIN) and its name as the store
    # shows it, to review matches. matched_by: ean | title | haiku | manual
    store_product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    store_product_name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    matched_by: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Store sells it used/damaged (seminovo, avariado, bazar), from the product name
    used: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    scraped_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    game: Mapped["Game"] = relationship(back_populates="listings")
    store: Mapped["Store"] = relationship(back_populates="listings")
    history: Mapped[list["PriceHistory"]] = relationship(back_populates="listing")


class PriceHistory(Base):
    __tablename__ = "price_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id"))
    price_brl: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    in_stock: Mapped[bool] = mapped_column(Boolean)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    listing: Mapped["Listing"] = relationship(back_populates="history")


class User(Base):
    __tablename__ = "users"

    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class LudopediaListing(Base):
    __tablename__ = "ludopedia_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.ludopedia_id"))
    listing_url: Mapped[str] = mapped_column(String(1024))
    product_name: Mapped[str] = mapped_column(String(256))
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    price_brl: Mapped[float | None] = mapped_column(Numeric(10, 2), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_game_match: Mapped[bool] = mapped_column(Boolean)
    scraped_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    game: Mapped["Game"] = relationship(back_populates="ludopedia_listings")
