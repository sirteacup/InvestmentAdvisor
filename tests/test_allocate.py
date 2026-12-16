import pytest

from src.allocate import build_plan, pick_in_range, sleeve_targets, split_cents
from src.tickers import normalize
from src.research import _extract_json


def test_pick_in_range_by_risk():
    assert pick_in_range("conservative", 0.7, 0.9) == 0.9
    assert pick_in_range("balanced", 0.7, 0.9) == 0.8
    assert pick_in_range("aggressive", 0.7, 0.9) == 0.7


def test_pick_in_range_rejects_bad_input():
    with pytest.raises(ValueError):
        pick_in_range("yolo", 0.7, 0.9)
    with pytest.raises(ValueError):
        pick_in_range("balanced", 0.9, 0.7)


def test_split_sums_to_total():
    assert sum(split_cents(10000, {"A": 1, "B": 1, "C": 1}).values()) == 10000


def test_split_drops_small_picks():
    out = split_cents(10000, {"A": 0.5, "B": 0.49, "C": 0.01}, min_cents=1000)
    assert "C" not in out and sum(out.values()) == 10000


def test_split_keeps_last_pick():
    out = split_cents(500, {"A": 1, "B": 1}, min_cents=1000)
    assert len(out) == 1 and sum(out.values()) == 500


def test_targets_for_30_etf_10_safety_10_short():
    t = sleeve_targets(500, 0.30, 0.10, 0.10)
    assert t == {"short": 5000, "safety": 5000, "long_etf": 10000, "long_stock": 30000}


def test_targets_never_exceed_total():
    t = sleeve_targets(500, 1.0, 0.2, 0.1)
    assert sum(t.values()) == 50000 and min(t.values()) >= 0


def test_two_sleeve_plan_matches_old_behaviour():
    plan = build_plan(500, 0.8, 0, 0, {"long_etf": {"XEQT.TO": 0.7, "ZAG.TO": 0.3},
                                      "long_stock": {"RY.TO": 1, "CNR.TO": 1}})
    s = plan["sleeves"]
    assert s["long_etf"]["amount"] == 400.0 and s["long_stock"]["amount"] == 100.0
    assert round(sum(s["long_etf"]["picks"].values()) + sum(s["long_stock"]["picks"].values()), 2) == 500.0


def test_plan_full_sleeves():
    plan = build_plan(500, 0.30, 0.10, 0.10, {
        "long_etf": {"XEC.TO": 1},
        "long_stock": {"AAA.TO": 2, "BBB.TO": 1},
        "safety": {"ZAG.TO": 1},
        "short": {"HQU.TO": 1},
    })
    s = plan["sleeves"]
    assert s["long_etf"]["picks"] == {"XEC.TO": 100.0}
    assert s["safety"]["picks"] == {"ZAG.TO": 50.0}
    assert s["short"]["picks"] == {"HQU.TO": 50.0}
    assert sum(s["long_stock"]["picks"].values()) == 300.0
    assert plan["moved"] == []


def test_no_stocks_goes_all_etf():
    plan = build_plan(500, 0.8, 0, 0, {"long_etf": {"XEQT.TO": 1}})
    assert plan["sleeves"]["long_etf"]["picks"] == {"XEQT.TO": 500.0}


def test_no_etfs_goes_all_stocks():
    plan = build_plan(300, 0.65, 0, 0, {"long_stock": {"CLS.TO": 1}})
    assert plan["sleeves"]["long_stock"]["picks"] == {"CLS.TO": 300.0}


def test_empty_short_and_safety_fall_back():
    plan = build_plan(500, 0.30, 0.10, 0.10, {"long_etf": {"XEC.TO": 1}})
    assert plan["sleeves"]["long_etf"]["picks"] == {"XEC.TO": 500.0}
    assert ("short", "long_etf") in plan["moved"]


def test_no_picks_raises():
    with pytest.raises(ValueError):
        build_plan(500, 0.3, 0, 0, {})


def test_normalize_ticker():
    assert normalize(" bip.un.to ") == "BIP-UN.TO"
    assert normalize("CLS.TO") == "CLS.TO"
    assert normalize("NVDA") == "NVDA"


def test_extract_json_ignores_surrounding_text():
    assert _extract_json('Here you go:\n{"a": 1}\nThanks') == {"a": 1}


def test_extract_json_picks_object_with_picks():
    text = 'note {"x": 1}\n{"picks": [], "market_summary": "m"}\n{"y": 2}'
    assert _extract_json(text)["market_summary"] == "m"
