import re
import unicodedata


def norm(s: str | None) -> str:
    """Compare key for game names: no accents, case or punctuation."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()
