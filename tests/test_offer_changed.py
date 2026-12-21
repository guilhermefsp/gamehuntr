from decimal import Decimal

from src.services import offer_changed


def test_same_price_and_stock_unchanged():
    assert not offer_changed(Decimal("199.90"), True, 199.9, True)


def test_float_noise_unchanged():
    assert not offer_changed(Decimal("0.30"), True, 0.1 + 0.2, True)


def test_price_change():
    assert offer_changed(Decimal("199.90"), True, 189.9, True)


def test_stock_change():
    assert offer_changed(Decimal("199.90"), True, 199.9, False)


def test_none_prices():
    assert not offer_changed(None, False, None, False)
    assert offer_changed(None, True, 199.9, True)
    assert offer_changed(Decimal("199.90"), True, None, True)
