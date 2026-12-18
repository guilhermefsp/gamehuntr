from pathlib import Path

from src.scrapers.amazon_wishlist import _next_page_url

FIX = Path(__file__).parent / "fixtures"


def test_first_page_links_to_next():
    url = _next_page_url((FIX / "wishlist_p1_pagination.html").read_text())
    assert url.startswith("https://www.amazon.com.br/hz/wishlist/slv/items?")
    assert "paginationToken=ESHV2_" in url and "&amp;" not in url


def test_last_page_has_no_next():
    assert _next_page_url((FIX / "wishlist_p2_pagination.html").read_text()) is None


def test_no_markers_means_no_next():
    assert _next_page_url("<html></html>") is None
