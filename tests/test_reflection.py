from datetime import date

import pandas as pd
import pytest

from src import history
from src.allocate import build_plan
from src.config import Config
from src.data import parse_earnings
from src.main import format_message
from src.portfolio import summarize
from src.research import (SEARCH_TOKENS, CostCapError, Research, build_prompt, fit_to_budget,
                          worst_case_cost)

SHARES = {"etf": 0.7, "safety": 0.0, "short": 0.0}


def cfg(**over) -> Config:
    return Config.model_validate({"contribution_cad": 300, **over})


# Earnings

def test_parse_earnings_next_and_recent():
    idx = pd.DatetimeIndex(["2027-01-27", "2026-10-26", "2026-07-27"], tz="America/New_York")
    df = pd.DataFrame({"EPS Estimate": [3.54, 2.96, 2.31], "Reported EPS": [float("nan"), 3.30, 2.54],
                       "Surprise(%)": [float("nan"), 11.5, 10.04]}, index=idx)
    out = parse_earnings(df, pd.Timestamp("2026-12-20", tz="UTC"))
    assert out["next_earnings"] == "2027-01-27"
    assert out["recent_quarters"][0] == {"date": "2026-10-26", "eps_estimate": 2.96,
                                         "eps_reported": 3.3, "surprise_pct": 11.5}
    assert len(out["recent_quarters"]) == 2


def test_parse_earnings_empty():
    assert parse_earnings(None, pd.Timestamp.now(tz="UTC")) is None


# Portfolio

def test_holdings_normalized_and_summarized():
    c = cfg(holdings=[{"ticker": "cls.to", "shares": 2, "avg_cost": 100},
                      {"ticker": "XEC.TO", "shares": 10, "avg_cost": 30},
                      {"ticker": "GONE.TO", "shares": 1, "avg_cost": 1}])
    assert c.holdings[0].ticker == "CLS.TO"
    snaps = {"CLS.TO": {"price": 150, "sector": "Technology"},
             "XEC.TO": {"price": 40, "quoteType": "ETF"}}
    s = summarize(c.holdings, snaps)
    assert s["total_value"] == 700 and s["total_cost"] == 500 and s["gain_pct"] == 40.0
    assert s["positions"][0]["ticker"] == "XEC.TO" and s["positions"][0]["weight_pct"] == 57.1
    assert s["sector_weights_pct"] == {"ETF": 57.1, "Technology": 42.9}
    assert s["missing_prices"] == ["GONE.TO"]


def test_no_holdings_no_summary():
    assert summarize([], {}) is None


# History

def _plan():
    return build_plan(300, 0.7, 0, 0, {"long_etf": {"XEC.TO": 1}, "long_stock": {"CLS.TO": 1}})


def test_history_saves_only_public_safe_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path)
    path = history.save(_plan(), {"XEC.TO": {"price": 38}, "CLS.TO": {"price": 290}}, False,
                        date(2026, 12, 1))
    text = path.read_text()
    assert path.parent == tmp_path and "$" not in text and "amount" not in text
    dry = history.save(_plan(), {}, True, date(2026, 12, 1))
    assert dry.parent == tmp_path / "dry"


def test_history_scores_past_picks(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path)
    history.save(_plan(), {"XEC.TO": {"price": 40}, "CLS.TO": {"price": 200}}, False, date(2026, 11, 1))
    history.save(_plan(), {"XEC.TO": {"price": 50}, "CLS.TO": {"price": 250}}, False, date(2026, 12, 1))
    (tmp_path / "old.json").write_text('{"shares": {}, "plan": {}}')     # old format is skipped
    past = history.load_past(1, before=date(2026, 12, 20), folder=tmp_path)
    assert {p["date"] for p in past} == {"2026-12-01"}
    scored = history.score(history.load_past(6, date(2026, 12, 20), tmp_path),
                           {"XEC.TO": {"price": 44}, "CLS.TO": {"price": 300}})
    assert scored["runs"] == 2 and scored["count"] == 4
    assert scored["best"]["ticker"] == "CLS.TO" and scored["best"]["return_pct"] == 50.0
    assert scored["worst"]["return_pct"] == -12.0


def test_history_ignores_recent_briefs(tmp_path):
    for d in ("2026-12-20", "2026-12-07"):
        (tmp_path / f"{d}.json").write_text(f'{{"date": "{d}", "picks": [{{"ticker": "A", "price": 1}}]}}')
    assert history.load_past(6, date(2026, 12, 20), tmp_path) == []
    assert len(history.load_past(6, date(2026, 12, 21), tmp_path)) == 1


# Cost guard

def test_worst_case_cost_math():
    # 6 turns of a 10k prompt, plus search results piling up, plus 8k output, plus 5 searches
    assert worst_case_cost("claude-sonnet-5-5", 10_000, 5, 8000) == pytest.approx(
        (60_000 + SEARCH_TOKENS * 15) * 2e-6 + 8000 * 10e-6 + 0.05)


def test_fit_to_budget_shrinks_then_fails():
    c = cfg(max_cost_usd=0.5)
    sizes = {False: 60_000, True: 20_000}
    prompt, searches, cost = fit_to_budget(c, lambda compact: str(compact),
                                           lambda p, n: sizes[p == "True"])
    assert prompt == "True" and cost <= 0.5
    with pytest.raises(CostCapError):
        fit_to_budget(cfg(max_cost_usd=0.01), lambda compact: "x", lambda p, n: 1000)


def test_default_config_fits_one_dollar():
    c = cfg()
    _, searches, cost = fit_to_budget(c, lambda compact: "x", lambda p, n: 15_000)
    assert searches == 10 and cost < 1.0


# Prompt and brief

def test_prompt_includes_portfolio_past_and_earnings_call():
    p = build_prompt(cfg(), {"CLS.TO": {"price": 1, "beta": 2}}, SHARES,
                     portfolio={"total_value": 1}, past={"count": 1, "picks": [{"ticker": "Z"}]})
    assert "Current portfolio" in p and "Past picks" in p and "earnings call" in p
    small = build_prompt(cfg(), {"CLS.TO": {"price": 1, "beta": 2}}, SHARES,
                         past={"count": 1, "picks": [{"ticker": "Z"}]}, compact=True)
    assert '"beta"' not in small and '"Z"' not in small


def test_brief_shows_new_sections():
    research = Research.model_validate({
        "market_summary": "m", "reflection": "Too much tech.",
        "picks": [{"ticker": "CLS.TO", "kind": "stock", "rationale": "r", "weight": 1}]})
    plan = build_plan(300, 0, 0, 0, {"long_stock": {"CLS.TO": 1}})
    portfolio = {"total_value": 700, "total_cost": 500, "gain_pct": 40.0, "missing_prices": [],
                 "positions": [{"ticker": "CLS.TO", "weight_pct": 100, "gain_pct": 40.0}]}
    past = {"count": 2, "runs": 1, "avg_return_pct": 5.0,
            "best": {"ticker": "A", "return_pct": 10.0}, "worst": {"ticker": "B", "return_pct": 0.0}}
    snaps = {"CLS.TO": {"price": 290, "earnings": {"next_earnings": "2027-01-27"}}}
    msg = format_message(plan, research, {p.ticker: p for p in research.picks}, [], [], snaps,
                         portfolio, past, 0.18)
    for text in ("PORTFOLIO", "PAST PICKS", "REFLECTION", "Too much tech.",
                 "Earnings: next 2027-01-27", "API cost ~$0.18"):
        assert text in msg


# Data quality checks

from src.checks import earnings_flag, share_counts, stale_prices, theme_warnings
from src.notify import to_html
from src.research import Pick


def _pick(**over) -> Pick:
    return Pick.model_validate({"ticker": "CCO.TO", "kind": "stock", "rationale": "r", "weight": 1, **over})


def test_ticker_links_become_code():
    out = to_html("Buy XEC.TO & U-UN.TO, not IBM <now>")
    assert "<code>XEC.TO</code>" in out and "<code>U-UN.TO</code>" in out
    assert "&amp;" in out and "&lt;now&gt;" in out and "<code>IBM" not in out


def test_stale_price_detected():
    snaps = {"A.TO": {"last_trade": "2026-12-18"}, "B.NE": {"last_trade": "2026-11-01"}, "C.TO": {}}
    assert stale_prices(["A.TO", "B.NE", "C.TO"], snaps, date(2026, 12, 20)) == ["B.NE"]


def test_earnings_flags():
    today = date(2026, 12, 20)
    fresh = {"earnings": {"recent_quarters": [{"date": "2026-11-05"}]}}
    old = {"earnings": {"recent_quarters": [{"date": "2026-07-31"}]}}
    q3 = {"earnings_quarter": "Q3 2026"}
    assert earnings_flag(_pick(**q3), fresh, today) is None
    assert earnings_flag(_pick(**q3), old, today) == (
        "CHECK", "Yahoo earnings data ends 2026-07-31; research cites Q3 2026")
    assert earnings_flag(_pick(**q3), {}, today)[0] == "CHECK"
    assert earnings_flag(_pick(earnings_verified=False, **q3), fresh, today)[0] == "UNVERIFIED"
    assert earnings_flag(_pick(earnings_quarter="not found"), fresh, today)[0] == "UNVERIFIED"
    assert earnings_flag(_pick(kind="etf"), {}, today) is None


def test_theme_warning_ignores_safety():
    plan = {"sleeves": {"safety": {"picks": {"CASH.TO": 2500}},
                        "long_etf": {"picks": {"URA.TO": 1000, "XEC.TO": 500}},
                        "long_stock": {"picks": {"CCO.TO": 1000}}}}
    picks = {"URA.TO": _pick(ticker="URA.TO", theme="Uranium"), "CCO.TO": _pick(theme="uranium"),
             "XEC.TO": _pick(ticker="XEC.TO", theme="emerging markets"), "CASH.TO": _pick(ticker="CASH.TO")}
    notes = theme_warnings(plan, picks, 0.4)
    assert len(notes) == 1 and "uranium is 80%" in notes[0]


def test_share_counts():
    assert share_counts(500, 97.88) == (5.11, 5, 489.4)


def test_universe_tag_fills_theme():
    from src.rules import apply_rules
    c = cfg(etf_universe=[{"ticker": "URA.TO", "tags": ["growth", "nuclear"]}])
    r = Research(market_summary="m", picks=[_pick(ticker="URA.TO", kind="etf")])
    _, picks, _ = apply_rules(c, r)
    assert picks["URA.TO"].theme == "nuclear"


def test_fixed_etf_share_prompt():
    c = cfg(etf_share={"min": 0.6, "max": 0.6})
    p = build_prompt(c, {}, SHARES)
    assert "fixed at 60%" in p and "pick a value from 0.6" not in p


# Whole shares, FX, penny stocks, Telegram split, reactions

from src.allocate import split_cents
from src.checks import penny_stocks, scrub_price_claims
from src.data import parse_earnings as _pe
from src.notify import _chunks
from src.shares import cad_price, whole_shares


def test_split_whole_dollars():
    out = split_cents(150000, {"A": 0.3, "B": 0.3, "C": 0.4})
    assert all(v % 100 == 0 for v in out.values()) and sum(out.values()) == 150000
    assert out["A"] == out["B"]


def test_cad_price_with_fee():
    assert cad_price({"price": 10, "currency": "USD"}, {"USD": 1.4}, 1.5) == 14.21
    assert cad_price({"price": 10, "currency": "CAD"}, {}, 1.5) == 10
    assert cad_price({"price": 10, "currency": "EUR"}, {}, 1.5) is None


def test_whole_shares_drops_unaffordable_and_spends_leftover():
    plan = build_plan(1000, 0.5, 0, 0, {"long_etf": {"CBIL.TO": 1}, "long_stock": {"CLS.TO": 1, "CNQ.TO": 2}})
    prices = {"CBIL.TO": 50.0, "CLS.TO": 352.10, "CNQ.TO": 64.10}
    shares, cash, notes = whole_shares(plan, prices)
    assert "CLS.TO" not in shares and any("CLS.TO dropped" in n for n in notes)
    spent = sum(n * prices[t] for t, n in shares.items())
    assert round(spent + cash, 2) == 1000 and cash < 50
    assert plan["sleeves"]["long_stock"]["picks"]["CNQ.TO"] == round(shares["CNQ.TO"] * 64.10, 2)


def test_penny_stock_dropped():
    picks = [_pick(ticker="QBTS"), _pick(ticker="TINY"), _pick(ticker="ETF.TO", kind="etf")]
    assert penny_stocks(picks, {"QBTS": 14.8, "TINY": 0.9, "ETF.TO": 1.0}, 5) == ["TINY"]


def test_scrub_price_claims_keeps_real_risks():
    text = "Volatile. I have not seen its price. Oil price swings matter. It is not cheap at this price."
    assert scrub_price_claims(text) == "Volatile. Oil price swings matter. It is not cheap at this price."


def test_telegram_never_splits_inside_a_pick():
    pick = "CLS.TO  $100\n  Why: " + "x" * 300 + "\n  Risks: y\n"
    parts = _chunks(pick * 20)
    assert len(parts) > 1 and all(p.startswith("CLS.TO") for p in parts)


def test_earnings_reaction_from_prices():
    idx = pd.DatetimeIndex(["2026-11-04", "2026-11-05", "2026-11-06"], tz="America/Toronto")
    close = pd.Series([100.0, 95.0, 90.0], index=idx)
    df = pd.DataFrame({"EPS Estimate": [1.0], "Reported EPS": [1.1], "Surprise(%)": [10.0]},
                      index=pd.DatetimeIndex(["2026-11-05 16:05"], tz="America/Toronto"))
    q = _pe(df, pd.Timestamp("2026-12-20", tz="UTC"), close=close)["recent_quarters"][0]
    assert q["price_move_pct"] == -10.0


def test_whole_shares_keeps_safety_at_or_above_target():
    # Last brief's case: safety ended at $2439 of $2500 because leftovers went to growth.
    plan = build_plan(5000, 0.7, 0.5, 0, {
        "safety": {"CBIL.TO": 1.5, "XSB.TO": 1},
        "long_etf": {"XEC.TO": 1, "ZEO.TO": 1},
        "long_stock": {"CCO.TO": 1, "NXE.TO": 1, "CNQ.TO": 1, "IONQ": 1, "QBTS": 1}})
    prices = {"CBIL.TO": 50.08, "XSB.TO": 26.68, "XEC.TO": 39.77, "ZEO.TO": 108.03, "CCO.TO": 97.88,
              "NXE.TO": 10.90, "CNQ.TO": 64.10, "IONQ": 53.70, "QBTS": 15.24}
    shares, cash, _ = whole_shares(plan, prices)
    s = plan["sleeves"]
    assert 2500 <= s["safety"]["amount"] < 2500 + 50.08
    spent = sum(n * prices[t] for t, n in shares.items())
    assert round(spent + cash, 2) == 5000 and 0 <= cash < 10.90
    assert s["long_etf"]["amount"] <= 1000 + 1e-6 or s["long_stock"]["amount"] <= 1500 + 1e-6
