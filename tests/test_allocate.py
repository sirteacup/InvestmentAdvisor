import pytest

from src.allocate import build_plan, etf_share, split
from src.research import _extract_json


def test_etf_share_by_risk():
    assert etf_share("conservative", 0.7, 0.9) == 0.9
    assert etf_share("balanced", 0.7, 0.9) == 0.8
    assert etf_share("aggressive", 0.7, 0.9) == 0.7


def test_etf_share_rejects_bad_input():
    with pytest.raises(ValueError):
        etf_share("yolo", 0.7, 0.9)
    with pytest.raises(ValueError):
        etf_share("balanced", 0.9, 0.7)


def test_split_sums_to_total():
    out = split(100, {"A": 1, "B": 1, "C": 1})
    assert round(sum(out.values()), 2) == 100.00


def test_build_plan_no_stocks_goes_all_etf():
    plan = build_plan(500, 0.8, {"XEQT.TO": 1}, {})
    assert plan["etfs"] == {"XEQT.TO": 500.0}
    assert plan["stock_total"] == 0


def test_build_plan_totals():
    plan = build_plan(500, 0.8, {"XEQT.TO": 0.7, "ZAG.TO": 0.3}, {"RY.TO": 1, "CNR.TO": 1})
    assert plan["etf_total"] == 400.0 and plan["stock_total"] == 100.0
    assert round(sum(plan["etfs"].values()) + sum(plan["stocks"].values()), 2) == 500.0


def test_split_drops_small_picks():
    out = split(100, {"A": 0.5, "B": 0.49, "C": 0.01}, min_amount=10)
    assert "C" not in out and round(sum(out.values()), 2) == 100.00


def test_split_keeps_last_pick():
    out = split(5, {"A": 1, "B": 1}, min_amount=10)
    assert len(out) == 1 and sum(out.values()) == 5.0


def test_build_plan_no_etfs_goes_all_stocks():
    plan = build_plan(300, 0.65, {}, {"CLS.TO": 1})
    assert plan["stocks"] == {"CLS.TO": 300.0}


def test_yahoo_symbol():
    from src.data import yahoo_symbol
    assert yahoo_symbol("BIP.UN.TO") == "BIP-UN.TO"
    assert yahoo_symbol("CLS.TO") == "CLS.TO"
    assert yahoo_symbol("NVDA") == "NVDA"


def test_extract_json_ignores_surrounding_text():
    assert _extract_json('Here you go:\n{"a": 1}\nThanks') == {"a": 1}


def test_extract_json_picks_object_with_etfs():
    text = 'note {"x": 1}\n{"etfs": [], "market_summary": "m"}\n{"y": 2}'
    assert _extract_json(text)["market_summary"] == "m"
