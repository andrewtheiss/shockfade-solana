from decimal import Decimal

from shockfade.universe import UniverseRules, build_universe
from shockfade.venues.pacifica import PacificaClient
from test_pacifica import Fake


def mkt(symbol, lot="0.01", tick="0.01", min_usd="10", lev=20, **kw):
    return {"symbol": symbol, "tick_size": tick, "lot_size": lot, "max_leverage": lev, "min_order_size": min_usd,
            "max_order_size": "1000000", "isolated_only": False, "instrument_type": "perpetual",
            "execution_modes": ["orderbook"], **kw}


def book(bid, ask, amt="1000"):
    return {"s": "X", "l": [[{"p": bid, "a": amt, "n": 1}], [{"p": ask, "a": amt, "n": 1}]]}


def build(markets, marks, books, hl, **rk):
    http = Fake()
    http.routes["/info"] = markets
    http.routes["/info/prices"] = [{"symbol": s, "mark": m} for s, m in marks.items()]
    http.routes["/book"] = books  # same book for every coin unless overridden below
    client = PacificaClient("https://api.pacifica.fi/api/v1", transport=http)
    rules = UniverseRules(usd=Decimal("20"), leverage=3, max_usd=Decimal("50"), **rk)
    return build_universe(client, hl, rules)


def test_intersection_and_reasons():
    u = build(
        [mkt("BTC"), mkt("SOL", lev=2), mkt("ONLYPAC"), mkt("COARSE", lot="1"), mkt("MIN", min_usd="30"),
         mkt("ISO", isolated_only=True), mkt("RFQ", execution_modes=["rfq"]), mkt("BIGTICK", tick="1")],
        {"BTC": "100", "SOL": "100", "ONLYPAC": "100", "COARSE": "11", "MIN": "100", "ISO": "100", "RFQ": "100", "BIGTICK": "100"},
        book("99.99", "100.01"),
        {"BTC": 100.0, "SOL": 100.0, "COARSE": 11.0, "MIN": 100.0, "ISO": 100.0, "RFQ": 100.0, "BIGTICK": 100.0, "FET": 1.0},
    )
    assert u.symbols == {"BTC"}
    d = u.dropped
    assert d["FET"] == "not listed on Pacifica"
    assert d["ONLYPAC"].startswith("no Hyperliquid perp")
    assert "max leverage" in d["SOL"] and "lot size" in d["COARSE"] and "below min order" in d["MIN"]
    assert "isolated" in d["ISO"] and "orderbook" in d["RFQ"] and "tick" in d["BIGTICK"]


def test_lot_rounding_is_down_and_listed_in_facts():
    u = build([mkt("ZEC", lot="0.01")], {"ZEC": "300"}, book("299.9", "300.1"), {"ZEC": 300.0})
    assert "ZEC" in u.symbols  # $20 -> 0.06 ZEC = $18, within the allowed shrink


def test_book_filters():
    wide = build([mkt("A")], {"A": "10"}, book("9.9", "10.1"), {"A": 10.0})
    assert wide.dropped["A"].startswith("spread")
    thin = build([mkt("A")], {"A": "10"}, book("9.999", "10.001", amt="1"), {"A": 10.0})
    assert thin.dropped["A"].startswith("thin book")
    empty = build([mkt("A")], {"A": "10"}, {"s": "A", "l": [[], []]}, {"A": 10.0})
    assert empty.dropped["A"].startswith("empty")


def test_price_mismatch_guard_only_when_enabled():
    kw = dict(markets=[mkt("A")], marks={"A": "10"}, books=book("9.999", "10.001"), hl={"A": 2.0})
    assert build(**kw).dropped["A"].startswith("price mismatch")
    assert "A" in build(**kw, max_price_dev=None).symbols
