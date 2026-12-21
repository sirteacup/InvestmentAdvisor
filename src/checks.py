"""Data quality checks on picks after research. They warn, drop or clean text, never change amounts."""

import re
from datetime import date

from .research import Pick

MAX_PRICE_AGE_DAYS = 7       # a week covers weekends and holidays
MAX_EARNINGS_AGE_DAYS = 120  # one quarter plus a month for the report to land


def _age(day: str | None, today: date) -> int | None:
    try:
        return (today - date.fromisoformat(day)).days if day else None
    except ValueError:
        return None


def stale_prices(tickers: list[str], snapshots: dict, today: date) -> list[str]:
    """Tickers whose last trade is older than MAX_PRICE_AGE_DAYS."""
    out = []
    for tk in tickers:
        age = _age((snapshots.get(tk) or {}).get("last_trade"), today)
        if age is not None and age > MAX_PRICE_AGE_DAYS:
            out.append(tk)
    return out


def earnings_flag(pick: Pick, snapshot: dict, today: date) -> tuple[str, str] | None:
    """(label, reason) when a stock pick's earnings basis needs a look, else None.
    UNVERIFIED: the research itself could not confirm the latest quarter.
    CHECK: the research names a quarter, but Yahoo's data is old or missing, so the
    two could not be cross checked (Yahoo's TSX earnings data is often behind)."""
    if pick.kind != "stock":
        return None
    if not pick.earnings_verified or not pick.earnings_quarter:
        return "UNVERIFIED", "the research could not confirm the latest quarter's results"
    quarters = ((snapshot or {}).get("earnings") or {}).get("recent_quarters") or []
    latest = quarters[0]["date"] if quarters else None
    age = _age(latest, today)
    if age is not None and age > MAX_EARNINGS_AGE_DAYS:
        return "CHECK", f"Yahoo earnings data ends {latest}; research cites {pick.earnings_quarter}"
    if latest is None:
        return "CHECK", f"no Yahoo earnings data; research cites {pick.earnings_quarter}"
    return None


def theme_warnings(plan: dict, picks: dict[str, Pick], limit: float) -> list[str]:
    """Warn when one theme takes more than limit of the non safety money."""
    themes: dict[str, float] = {}
    growth = 0.0
    for name, sleeve in plan["sleeves"].items():
        if name == "safety":
            continue
        for tk, amt in sleeve["picks"].items():
            growth += amt
            theme = picks[tk].theme or "unlabelled"
            themes[theme] = themes.get(theme, 0.0) + amt
    if not growth:
        return []
    return [f"Theme {theme} is {amt / growth:.0%} of growth money (${amt:,.2f} of ${growth:,.2f}), "
            f"over the {limit:.0%} warning level"
            for theme, amt in sorted(themes.items(), key=lambda x: -x[1])
            if theme != "unlabelled" and amt / growth > limit]


def share_counts(amount: float, price: float) -> tuple[float, int, float]:
    """(fractional shares, whole shares, cost of the whole shares)."""
    if price <= 0:
        return 0.0, 0, 0.0
    whole = int(amount // price)
    return round(amount / price, 2), whole, round(whole * price, 2)


def penny_stocks(picks: list[Pick], cad_prices: dict[str, float | None], floor: float) -> list[str]:
    """Stock picks priced below floor CAD. ETFs and picks with no price are left alone."""
    return [p.ticker for p in picks if p.kind == "stock"
            and cad_prices.get(p.ticker) is not None and cad_prices[p.ticker] < floor]


_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_PRICE_CLAIM = re.compile(
    r"\b(?:not|never|unable to|couldn't|didn't|haven't)\b[^.!?]{0,15}"
    r"\b(?:seen|see|found|find|verif\w*|retriev\w*|confirm\w*|get|got)\b[^.!?]{0,25}\bprices?\b"
    r"|\bno (?:current |confirmed |live )?prices? (?:in|for|from|data)\b"
    r"|\bprices? (?:is |was )?(?:unknown|unavailable|not available)\b",
    re.IGNORECASE)


def scrub_price_claims(text: str) -> str:
    """Drop sentences claiming a price was not seen. Code shows the price in the brief, so
    those sentences are always wrong there."""
    kept = [s for s in _SENTENCE.split(text) if not _PRICE_CLAIM.search(s)]
    return " ".join(kept)
