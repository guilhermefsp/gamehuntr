from pathlib import Path

from scrapling.parser import Selector

from src.scrapers.ludopedia_marketplace import _parse_rows, marketplace_url

FIXTURE = Path(__file__).parent / "fixtures" / "ludopedia_anuncios_terra_mystica.html"


def test_parses_new_card_layout():
    page = Selector(FIXTURE.read_text())
    rows = _parse_rows(page, "Terra Mystica")

    game = [r for r in rows if r["is_game_match"]]
    acc = [r for r in rows if not r["is_game_match"]]
    assert len(game) == 21 and len(acc) == 1

    first = game[0]
    assert first["product_name"] == "Terra Mystica"
    assert first["condition"] == "Usado"
    assert first["price_brl"] == 411.5
    assert first["city"] == "Curitiba/PR"
    assert first["listing_url"].startswith("https://ludopedia.com.br/produto/388841/")

    assert any(r["notes"].startswith("[Leilão]") for r in game)
    assert min(r["price_brl"] for r in game if r["condition"] == "Novo") == 1143.0
    assert acc[0]["product_name"].startswith("Acessórios: ")


def test_marketplace_url():
    assert marketplace_url("https://ludopedia.com.br/jogo/terra-mystica/") == \
        "https://ludopedia.com.br/jogo/terra-mystica/anuncios"
