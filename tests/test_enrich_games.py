from src.jobs.enrich_games import decide_base
from src.scrapers import bgg

A, B, C = {"id_jogo": 1}, {"id_jogo": 2}, {"id_jogo": 3}


def test_bgg_first_agreeing_page_wins():
    assert decide_base([A, B], B, None) == (B, "bgg", False)


def test_bgg_vs_page_conflict():
    assert decide_base([A], C, None) == (A, "bgg", True)


def test_page_then_name():
    assert decide_base([], B, B) == (B, "ludopedia", False)
    assert decide_base([], B, C) == (B, "ludopedia", True)
    assert decide_base([], None, C) == (C, "name-only", False)
    assert decide_base([], None, None) == (None, None, False)


class _El:
    def __init__(self, **a):
        self.a = a

    def get(self, k):
        return self.a.get(k)


class _Item:
    def __init__(self, id, year, name="Wroth: Venna"):
        self.id, self.year, self.name = id, year, name

    def get(self, k):
        return str(self.id)

    def find(self, tag):
        return _El(value=str(self.year))

    def findall(self, tag):
        return [_El(value=self.name)]


async def _search(monkeypatch, items):
    async def fake(path, params):
        return type("R", (), {"findall": lambda _, t: items})()
    monkeypatch.setattr(bgg.settings, "bgg_api_token", "x")
    monkeypatch.setattr(bgg, "_get_with_retry", fake)


async def test_find_id_same_year_wins_then_year_tolerance(monkeypatch):
    await _search(monkeypatch, [_Item(417506, 2025), _Item(417506, 2025), _Item(9, 2019), _Item(5, 2025, "Wroth")])
    assert await bgg.find_id(["Wroth: Venna"], 2025) == 417506
    assert await bgg.find_id(["Wroth: Venna"], 2024) == 417506  # ±1
    assert await bgg.find_id(["Wroth: Venna"], 2022) is None
    assert await bgg.find_id(["Wroth: Venna"], None) is None


async def test_find_id_ignores_punctuation_and_rejects_ambiguous(monkeypatch):
    await _search(monkeypatch, [_Item(236191, 2017, "London (Second Edition)")])
    assert await bgg.find_id(["London: Second Edition"], 2017) == 236191
    await _search(monkeypatch, [_Item(1, 2025), _Item(2, 2025)])
    assert await bgg.find_id(["Wroth: Venna"], 2025) is None
    await _search(monkeypatch, [_Item(1, 2024), _Item(2, 2026)])  # both ±1
    assert await bgg.find_id(["Wroth: Venna"], 2025) is None
