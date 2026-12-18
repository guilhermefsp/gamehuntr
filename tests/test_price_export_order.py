from datetime import date

from src.jobs.price_export import order_games
from src.models import Game


def _g(i, searches=0):
    return Game(ludopedia_id=i, title=f"g{i}", search_count=searches)


def test_searched_first_by_count_then_rest():
    tracked = [_g(1), _g(2, searches=3), _g(3, searches=9)]
    top = [_g(4), _g(5)]
    out = [g.ludopedia_id for g in order_games(tracked, top, date(2026, 12, 18))]
    assert out[:2] == [3, 2]
    assert sorted(out[2:]) == [1, 4, 5]


def test_no_duplicates_when_top_overlaps_tracked():
    tracked = [_g(1), _g(2)]
    top = [_g(2), _g(3)]
    out = [g.ludopedia_id for g in order_games(tracked, top, date(2026, 12, 18))]
    assert sorted(out) == [1, 2, 3]


def test_rest_rotates_day_to_day():
    games = [_g(i) for i in range(1, 101)]
    firsts = {order_games(games, [], date(2026, 12, d))[0].ludopedia_id for d in range(1, 8)}
    assert len(firsts) == 7
