from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from src.config import Config
from src.research import Research, build_prompt
from src.rules import apply_rules, drop_unfunded_short, resolve_shares

ROOT = Path(__file__).resolve().parent.parent

BASE = {
    "contribution_cad": 500,
    "risk_level": "aggressive",
    "etf_share": {"min": 0.3, "max": 0.3},
    "safety_share": {"min": 0.1, "max": 0.2},
    "short_term_share": 0.1,
    "max_single_stocks": 2,
    "max_short_term_picks": 1,
    "etf_universe": [
        "XEC.TO",
        {"ticker": "ZAG.TO", "tags": ["safety"]},
        {"ticker": "HQU.TO", "tags": ["leveraged"]},
    ],
    "exclude": ["BAD.TO"],
}
SHARES = {"etf": 0.3, "safety": 0.1, "short": 0.1}


def cfg(**over) -> Config:
    return Config.model_validate({**BASE, **over})


def pick(ticker, kind="stock", horizon="long", weight=1, **kw):
    return {"ticker": ticker, "kind": kind, "horizon": horizon, "rationale": "r", "weight": weight, **kw}


def research(*picks) -> Research:
    return Research.model_validate({"market_summary": "m", "picks": list(picks)})


@pytest.mark.parametrize("name", ["config.example.yaml", "config.yaml", "my-configs.local.yaml"])
def test_every_saved_config_loads(name):
    path = ROOT / name
    if not path.exists():
        pytest.skip(f"{name} not present")
    for doc in yaml.safe_load_all(path.read_text(encoding="utf-8")):
        if doc:
            Config.model_validate(doc)


def test_string_universe_entries_default_to_growth():
    assert cfg().lookup("XEC.TO").tags == ["growth"]


def test_null_stock_limit_and_empty_universe_allowed():
    c = Config.model_validate({"contribution_cad": 300, "max_single_stocks": None, "etf_universe": []})
    assert c.max_single_stocks is None and c.short_term_share == 0


def test_safety_share_requires_safety_ticker_when_universe_set():
    with pytest.raises(ValidationError):
        cfg(etf_universe=["XEC.TO"])


def test_unknown_key_rejected():
    with pytest.raises(ValidationError):
        cfg(contribuion_cad=1)


def test_sorting_into_sleeves():
    sleeves, _, _ = apply_rules(cfg(), research(
        pick("XEC.TO", "etf"),
        pick("ZAG.TO", "etf"),
        pick("AAA.TO"),
        pick("BBB.TO", horizon="short", exit_target="12", stop_loss="9"),
    ))
    assert sleeves == {"long_etf": {"XEC.TO": 1}, "safety": {"ZAG.TO": 1},
                       "long_stock": {"AAA.TO": 1}, "short": {"BBB.TO": 1}}


def test_empty_universe_uses_model_safety_flag():
    c = cfg(etf_universe=[])
    sleeves, _, _ = apply_rules(c, research(pick("ANY.TO", "etf", safety=True), pick("XYZ.TO", "etf")))
    assert sleeves == {"safety": {"ANY.TO": 1}, "long_etf": {"XYZ.TO": 1}}


def test_leveraged_forced_short():
    sleeves, picks, notes = apply_rules(cfg(), research(pick("HQU.TO", "etf")))
    assert sleeves == {"short": {"HQU.TO": 1}} and picks["HQU.TO"].horizon == "short"
    assert any("moved to short term" in n for n in notes)


def test_short_plays_off_drops_short_and_leveraged():
    sleeves, _, notes = apply_rules(cfg(short_term_share=0), research(
        pick("HQU.TO", "etf"), pick("AAA.TO", horizon="short")))
    assert sleeves == {} and len(notes) == 2


def test_drops_unknown_etf_excluded_and_over_limits():
    sleeves, _, notes = apply_rules(cfg(), research(
        pick("XYZ.TO", "etf"),
        pick("BAD.TO"),
        pick("A.TO", weight=3), pick("B.TO", weight=2), pick("C.TO", weight=1),
        pick("S1.TO", horizon="short", weight=2, exit_target="1", stop_loss="1"),
        pick("S2.TO", horizon="short", weight=1, exit_target="1", stop_loss="1"),
    ))
    assert sleeves == {"long_stock": {"A.TO": 3, "B.TO": 2}, "short": {"S1.TO": 2}}
    assert len(notes) == 4


def test_no_stock_limit_keeps_all():
    sleeves, _, _ = apply_rules(cfg(max_single_stocks=None), research(
        pick("A.TO"), pick("B.TO"), pick("C.TO")))
    assert len(sleeves["long_stock"]) == 3


def test_prompt_reflects_settings():
    on = build_prompt(cfg(), {}, SHARES)
    off = build_prompt(cfg(short_term_share=0), {}, {**SHARES, "short": 0})
    any_etf = build_prompt(cfg(etf_universe=[]), {}, SHARES)
    assert "exit_target" in on and "HQU.TO [leveraged]" in on and "long term buy and hold" not in on
    assert "Every pick must use horizon long" in off
    assert "any ETF, chosen by you" in any_etf


def test_tickers_normalized_everywhere():
    c = cfg(etf_universe=["xec.to", {"ticker": "BIP.UN.TO", "tags": ["safety"]}],
            exclude=["bad.un.to"], stock_watchlist=["ry.to"])
    assert [t.ticker for t in c.etf_universe] == ["XEC.TO", "BIP-UN.TO"]
    assert c.stock_watchlist == ["RY.TO"] and c.lookup("bip.un.to") is not None
    sleeves, _, notes = apply_rules(c, research(
        pick("bip.un.to", "etf"), pick("BAD-UN.TO"), pick("BIP-UN.TO", "etf")))
    assert sleeves == {"safety": {"BIP-UN.TO": 1}}
    assert any("exclude" in n for n in notes) and any("twice" in n for n in notes)


def short_share(value):
    r = Research.model_validate({"market_summary": "m", "picks": [], "short_term_share": value})
    return resolve_shares(cfg(), r, SHARES)["short"]


def test_short_share_is_a_real_cap():
    assert short_share(0.04) == 0.04
    assert short_share(0.5) == 0.1      # clamped to the config cap
    assert short_share(-1) == 0.0
    assert short_share(None) == 0.1     # missing falls back to the cap


def test_zero_short_share_drops_short_picks():
    sleeves, notes = {"short": {"S.TO": 1}, "long_stock": {"A.TO": 1}}, []
    drop_unfunded_short(sleeves, {"short": 0.0}, notes)
    assert sleeves == {"long_stock": {"A.TO": 1}} and len(notes) == 1


def test_prompt_asks_for_short_share():
    assert "short_term_share: pick a value from 0 to 0.1" in build_prompt(cfg(), {}, SHARES)
