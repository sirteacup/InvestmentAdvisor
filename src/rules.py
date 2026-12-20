"""Enforces config rules on the model's picks and sorts them into sleeves."""

from .config import Config
from .research import Pick, Research
from .tickers import normalize


def apply_rules(cfg: Config, research: Research) -> tuple[dict[str, dict[str, float]], dict[str, Pick], list[str]]:
    """Return (sleeves of ticker weights, picks by ticker, notes on anything changed or dropped).

    Tags in etf_universe override the model: safety tagged ETFs go to safety,
    leveraged tagged ETFs go to short term. With an empty universe the model's
    own safety flag decides.
    """
    notes: list[str] = []
    excluded = {normalize(x) for x in cfg.exclude}
    short_on = cfg.short_term_share > 0
    safety_on = cfg.safety_share.max > 0
    kept: dict[str, tuple[str, Pick]] = {}

    for p in research.picks:
        if p.ticker in kept:
            notes.append(f"{p.ticker} picked twice, kept the first")
            continue
        if p.ticker in excluded:
            notes.append(f"{p.ticker} dropped, on exclude list")
            continue

        meta = cfg.lookup(p.ticker)
        if p.kind == "etf" and cfg.etf_universe and meta is None:
            notes.append(f"{p.ticker} dropped, ETF not in etf_universe")
            continue

        if meta and meta.is_leveraged:
            if not short_on:
                notes.append(f"{p.ticker} dropped, leveraged and short term plays are off")
                continue
            if p.horizon != "short":
                notes.append(f"{p.ticker} moved to short term, leveraged ETFs are short term only")
                p.horizon = "short"

        if meta and not p.theme:
            p.theme = next((t for t in meta.tags if t not in ("growth", "safety", "leveraged")), "")
        is_safety = meta.is_safety if meta else (p.safety and p.kind == "etf")
        if p.horizon == "short":
            if not short_on:
                notes.append(f"{p.ticker} dropped, short term plays are off")
                continue
            sleeve = "short"
        elif is_safety and safety_on:
            sleeve = "safety"
        else:
            sleeve = "long_etf" if p.kind == "etf" else "long_stock"
        kept[p.ticker] = (sleeve, p)

    if cfg.max_single_stocks is not None:
        _cap(kept, "long_stock", cfg.max_single_stocks, "max_single_stocks", notes)
    _cap(kept, "short", cfg.max_short_term_picks, "max_short_term_picks", notes)

    for tk, (sleeve, p) in kept.items():
        if sleeve == "short" and not (p.exit_target and p.stop_loss):
            notes.append(f"{tk} short term pick is missing an exit or stop level")

    sleeves: dict[str, dict[str, float]] = {}
    for tk, (sleeve, p) in kept.items():
        sleeves.setdefault(sleeve, {})[tk] = p.weight
    return sleeves, {tk: p for tk, (_, p) in kept.items()}, notes


def _cap(kept: dict, sleeve: str, limit: int, label: str, notes: list[str]) -> None:
    members = sorted((tk for tk, (s, _) in kept.items() if s == sleeve),
                     key=lambda tk: kept[tk][1].weight, reverse=True)
    for tk in members[limit:]:
        del kept[tk]
        notes.append(f"{tk} dropped, over {label} ({limit})")


def _clamp(value: float | None, lo: float, hi: float, default: float) -> float:
    return round(min(max(default if value is None else value, lo), hi), 4)


def resolve_shares(cfg: Config, research: Research, base: dict[str, float]) -> dict[str, float]:
    """Final shares. The model proposes etf and short term shares; code clamps them to
    the config. A missing value falls back to the config default (short: the cap)."""
    return {
        "etf": _clamp(research.etf_share, cfg.etf_share.min, cfg.etf_share.max, base["etf"]),
        "safety": base["safety"],
        "short": _clamp(research.short_term_share, 0.0, cfg.short_term_share, cfg.short_term_share),
    }


def drop_unfunded_short(sleeves: dict, shares: dict[str, float], notes: list[str]) -> None:
    """With a short term share of 0, short picks get no money, so drop them with a note."""
    if shares["short"] == 0 and sleeves.get("short"):
        for tk in sleeves.pop("short"):
            notes.append(f"{tk} dropped, short term share set to 0")
