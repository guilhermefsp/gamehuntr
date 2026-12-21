from scrapling.parser import Selector

from src.scrapers.amazon_product import parse_product


def _page(price: str | None, seller: str | None, buybox_extra: str = "") -> Selector:
    price_html = f'<div id="corePrice_feature_div"><span class="a-offscreen">{price}</span></div>' if price else ""
    seller_html = (
        '<div offer-display-feature-name="desktop-merchant-info">'
        f'<span class="offer-display-feature-text">{seller}</span></div>' if seller else ""
    )
    return Selector(f'<html><body>{price_html}<div id="buybox">{seller_html} {buybox_extra}</div>'
                    '<p>Número de identificação de comércio internacional 00826956600107</p></body></html>')


def test_amazon_global_is_imported():
    p = parse_product(_page("R$309,94", "Amazon Global", "Taxas de importação já incluídas"))
    assert p["imported"] is True and p["price_brl"] == 309.94 and p["gtin"] == "00826956600107"


def test_third_party_importer_by_tax_text():
    p = parse_product(_page("R$325,26", "What America Buys",
                            "Estimativa de envio de 6 a 7 dias Os tributos de importação estão incluídos"))
    assert p["imported"] is True and p["ship_days"] == "6 a 7"


def test_national_seller():
    p = parse_product(_page("R$134,90", "Amazon.com.br"))
    assert p["imported"] is False and p["seller"] == "Amazon.com.br"


def test_no_offer_is_unknown():
    p = parse_product(_page(None, None, "Não disponível"))
    assert p["imported"] is None and p["price_brl"] is None


def test_no_buybox():
    assert parse_product(Selector("<html><body>captcha</body></html>")) is None
