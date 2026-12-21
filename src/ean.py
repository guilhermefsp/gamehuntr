"""GTIN/EAN normalization. Canonical form: 14-digit zero-padded GTIN (GS1 storage
convention), so EAN-13, UPC-A (12) and EAN-8 of the same item compare equal."""
import re

_VALID_LENGTHS = {8, 12, 13, 14}


def _check_digit_ok(digits: str) -> bool:
    body, check = digits[:-1], int(digits[-1])
    # GS1 mod-10: weights 3,1,3,... from the rightmost body digit
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def normalize_ean(raw: str | int | None) -> str | None:
    """Return the 14-digit GTIN, or None if raw isn't a valid GTIN-8/12/13/14."""
    if raw is None:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if len(digits) not in _VALID_LENGTHS or not _check_digit_ok(digits):
        return None
    gtin = digits.zfill(14)
    return None if set(gtin) == {"0"} else gtin
