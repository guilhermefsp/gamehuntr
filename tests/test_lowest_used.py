from src.bot.handlers import _format_price_message


def _msg(**kw):
    return _format_price_message({"title": "X", "ludopedia_id": 1, "price_brl": None, "url": None, "in_stock": False, "lowest_ever": 50.0, **kw})


def test_lowest_used_flagged():
    assert "R$ 50.00 (Loja A) (usado)" in _msg(lowest_ever_store="Loja A", lowest_ever_used=True)


def test_lowest_c2c_used_not_doubled():
    m = _msg(lowest_ever_store="Ludopedia C2C Usado", lowest_ever_used=True)
    assert "(Ludopedia C2C Usado)" in m and "(usado)" not in m


def test_lowest_new_unflagged():
    assert "(usado)" not in _msg(lowest_ever_store="Loja A", lowest_ever_used=False)
