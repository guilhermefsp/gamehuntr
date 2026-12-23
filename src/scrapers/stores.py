"""Registry of catalog-synced stores (src.jobs.store_sync): platform module per store.
Each platform module has STORES and fetch_catalog(host) -> offers | None."""
from src.scrapers import nuvemshop, tray

PLATFORMS = {"tray": tray, "nuvemshop": nuvemshop}
STORES = sorted(
    ({**s, "platform": p} for p, mod in PLATFORMS.items() for s in mod.STORES),
    key=lambda s: s["name"].lower(),
)
STORE_NAMES = {s["name"] for s in STORES}
PLATFORM_BY_NAME = {s["name"]: s["platform"] for s in STORES}


async def fetch_catalog(store: dict) -> list[dict] | None:
    return await PLATFORMS[store["platform"]].fetch_catalog(store["host"])
