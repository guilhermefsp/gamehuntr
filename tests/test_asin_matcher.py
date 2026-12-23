from src import asin_matcher as m


def _setup(monkeypatch, ext, pick, results):
    async def fake_parse(system, user, schema):
        return ext if schema is m.Extraction else pick

    async def fake_search(term, tp):
        return results.get(tp, [])

    monkeypatch.setattr(m, "_parse", fake_parse)
    monkeypatch.setattr(m, "_search", fake_search)


ITO = {"id_jogo": 57964, "nm_jogo": "Ito", "nm_original": "Ito", "ano_publicacao": 2019}
EXT = m.Extraction(is_board_game=True, is_accessory=False, is_expansion=False, search_terms=["Ito"])


async def test_match(monkeypatch):
    _setup(monkeypatch, EXT, m.Pick(ludopedia_id=57964, confidence="high", reason="x"), {"b": [ITO]})
    r = await m.match("MeepleBR, Ito, Party Game")
    assert r["status"] == "matched" and r["candidate"]["id_jogo"] == 57964


async def test_hallucinated_id_discarded(monkeypatch):
    _setup(monkeypatch, EXT, m.Pick(ludopedia_id=999, confidence="high", reason="x"), {"b": [ITO]})
    assert (await m.match("Ito"))["status"] == "no_match"


async def test_low_confidence_is_no_match(monkeypatch):
    _setup(monkeypatch, EXT, m.Pick(ludopedia_id=57964, confidence="low", reason="x"), {"b": [ITO]})
    assert (await m.match("Ito"))["status"] == "no_match"


async def test_not_board_game(monkeypatch):
    ext = m.Extraction(is_board_game=False, is_accessory=False, is_expansion=False, search_terms=[])
    _setup(monkeypatch, ext, None, {})
    assert (await m.match("Jogo Stop Eletrônico"))["status"] == "not_game"


async def test_expansion_found_via_expansion_search(monkeypatch):
    prel = {"id_jogo": 17401, "nm_jogo": "Terraforming Mars: Prelúdio"}
    ext = m.Extraction(is_board_game=True, is_accessory=False, is_expansion=True, search_terms=["Terraforming Mars Prelúdio"])
    _setup(monkeypatch, ext, m.Pick(ludopedia_id=17401, confidence="high", reason="x"), {"e": [prel]})
    r = await m.match("Expansão Terraforming Mars: Prelúdio")
    assert r["status"] == "matched" and r["candidate"]["_type"] == "expansion"


async def test_accessory(monkeypatch):
    ext = m.Extraction(is_board_game=False, is_accessory=True, is_expansion=False, search_terms=["Ito"])
    _setup(monkeypatch, ext, m.Pick(ludopedia_id=57964, confidence="high", reason="x"), {"b": [ITO]})
    r = await m.match("Sleeves Ito")
    assert r["status"] == "accessory" and r["candidate"]["id_jogo"] == 57964
    _setup(monkeypatch, ext, m.Pick(ludopedia_id=None, confidence="low", reason="x"), {"b": [ITO]})
    assert (await m.match("Sleeves"))["status"] == "accessory"


CARC = {"id_jogo": 1, "nm_jogo": "Carcassonne", "nm_original": "Carcassonne"}
CARC9 = {"id_jogo": 80648, "nm_jogo": "Carcassonne: Expansão 9: Vinhas e Ovelhas", "nm_original": None}
VANT = {"id_jogo": 2, "nm_jogo": "Vantage", "nm_original": "Vantage"}
COINS = {"id_jogo": 88899, "nm_jogo": "Vantage: Metal Coins", "nm_original": None}


async def test_expansion_matches_itself(monkeypatch):
    ext = m.Extraction(is_board_game=True, is_accessory=False, is_expansion=True, search_terms=["Carcassonne"])
    _setup(monkeypatch, ext, m.Pick(ludopedia_id=80648, confidence="high", reason="x"), {"e": [CARC9], "b": [CARC]})
    r = await m.match("Vinhas e Ovelhas - Expansão 9 Carcassonne")
    assert r["status"] == "matched" and r["candidate"]["id_jogo"] == 80648


async def test_accessory_listed_as_expansion_goes_to_base(monkeypatch):
    ext = m.Extraction(is_board_game=False, is_accessory=True, is_expansion=False, search_terms=["Vantage"])
    _setup(monkeypatch, ext, m.Pick(ludopedia_id=88899, confidence="high", reason="x"), {"e": [COINS], "b": [VANT]})
    r = await m.match("Vantage: Moedas de Metal")
    assert r["status"] == "accessory" and r["candidate"]["id_jogo"] == 2


async def test_base_from_name_searches_when_not_in_candidates(monkeypatch):
    _setup(monkeypatch, None, None, {"b": [{"id_jogo": 3, "nm_jogo": "Wroth", "nm_original": "Wroth"}]})
    assert (await m.base_from_name({"nm_jogo": "Wroth: Venna"}))["id_jogo"] == 3
    assert await m.base_from_name({"nm_jogo": "Sem Prefixo"}) is None
