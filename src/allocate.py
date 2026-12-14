"""Deterministic split math. The model never does arithmetic."""

RISK_POSITION = {"conservative": 1.0, "balanced": 0.5, "aggressive": 0.0}


def etf_share(risk_level: str, lo: float, hi: float) -> float:
    """Pick the ETF share inside [lo, hi]. Conservative leans high, aggressive leans low."""
    if not 0 <= lo <= hi <= 1:
        raise ValueError(f"etf_share range must satisfy 0 <= min <= max <= 1, got {lo}, {hi}")
    if risk_level not in RISK_POSITION:
        raise ValueError(f"risk_level must be one of {list(RISK_POSITION)}, got {risk_level!r}")
    return round(lo + (hi - lo) * RISK_POSITION[risk_level], 4)


def split(total: float, weights: dict[str, float]) -> dict[str, float]:
    """Split a dollar total by weights, rounded to cents, summing to the total."""
    weights = {k: v for k, v in weights.items() if v > 0}
    if not weights or total <= 0:
        return {}
    total_cents = round(total * 100)
    wsum = sum(weights.values())
    cents = {k: int(total_cents * v / wsum) for k, v in weights.items()}
    largest = max(weights, key=weights.get)
    cents[largest] += total_cents - sum(cents.values())
    return {k: c / 100 for k, c in cents.items()}


def build_plan(contribution: float, share: float,
               etf_weights: dict[str, float], stock_weights: dict[str, float]) -> dict:
    """Return dollar amounts per ticker. With no stock picks, everything goes to ETFs."""
    if not stock_weights:
        share = 1.0
    etf_total = round(contribution * share, 2)
    stock_total = round(contribution - etf_total, 2)
    return {
        "etf_share": share,
        "etf_total": etf_total,
        "stock_total": stock_total,
        "etfs": split(etf_total, etf_weights),
        "stocks": split(stock_total, stock_weights),
    }
