import re

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8-sig", extra="ignore")

    database_url: str
    telegram_bot_token: str
    ludopedia_access_token: str
    bgg_api_token: str = ""
    # Separate from bgg_api_token — the ranks CSV data dump needs a logged-in
    # BGG account session, not the XML API2 Bearer token.
    bgg_username: str = ""
    bgg_password: str = ""

    # Amazon Creators API credentials (replaces old PA API)
    amazon_access_key: str = "unset"      # Credential ID from Creators API portal
    amazon_secret_key: str = "unset"      # Secret from Creators API portal
    amazon_partner_tag: str = ""
    amazon_credential_version: str = "3.1"  # 3.1=NA/LWA, 3.2=EU/LWA, 3.3=FE/LWA
    # Explicit opt-in. Keys alone don't mean the API works: account returns 403
    # AssociateNotEligible until it has qualifying sales. Off → wishlist path.
    amazon_api_enabled: bool = False

    # Wishlist scraper: Amazon price source while the Creators API is disabled
    # (see src.scrapers.amazon.is_available()). One or more public wishlist URLs,
    # comma/whitespace separated (env WISHLIST_URL) — use wishlist_urls.
    wishlist_url: str = ""

    # Claude API key: Haiku matches new wishlist ASINs to Ludopedia games (src/asin_matcher.py)
    anthropic_api_key: str = ""

    # Vercel cron authentication (auto-provided by Vercel)
    cron_secret: str | None = None

    # Optional — only needed for Claude's Telegram testing scripts
    telegram_api_id: int | None = None
    telegram_api_hash: str | None = None
    telegram_session: str | None = None
    telegram_bot_username: str | None = None

    @property
    def wishlist_urls(self) -> list[str]:
        return [u for u in re.split(r"[\s,]+", self.wishlist_url) if u]

    @model_validator(mode="before")
    @classmethod
    def strip_bom(cls, values: dict) -> dict:
        """Strip UTF-8 BOM (﻿) injected by some Windows tools when setting env vars."""
        return {k: v.lstrip("﻿") if isinstance(v, str) else v for k, v in values.items()}


settings = Settings()
