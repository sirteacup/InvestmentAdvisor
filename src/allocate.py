"""Deterministic split math. The model never does arithmetic."""

RISK_POSITION = {"conservative": 1.0, "balanced": 0.5, "aggressive": 0.0}


def etf_share(risk_level: str, lo: float, hi: float) -> float:
    """Pick the ETF share inside [lo, hi]. Conservative leans high, aggressive leans low."""
    if not 0 <= lo <= hi <= 1:
        raise ValueError(f"etf_share range must satisfy 0 <= min <= max <= 1, got {lo}, {hi}")
    if risk_level not in RISK_POSITION:
        raise ValueError(f"risk_level must be one of {list(RISK_POSITION)}, got {risk_level!r}")
    return round(lo + (hi - lo) * RISK_POSITION[risk_level], 4)


def _split(total: float, weights: dict[str, float]) -> dict[str, float]:
    total_cents = round(total * 100)
    wsum = sum(weights.values())
    cents = {k: int(total_cents * v / wsum) for k, v in weights.items()}
    largest = max(weights, key=weights.get)
    cents[largest] += total_cents - sum(cents.values())
    return {k: c / 100 for k, c in cents.items()}


def split(total: float, weights: dict[str, float], min_amount: float = 0.0) -> dict[str, float]:
    """Split a dollar total by weights, rounded to cents, summing to the total.
    Picks below min_amount are dropped one at a time (smallest first) and their
    money goes to the rest. The last pick is always kept."""
    weights = {k: v for k, v in weights.items() if v > 0}
    if not weights or total <= 0:
        return {}
    while True:
        out = _split(total, weights)
        small = [k for k, v in out.items() if v < min_amount]
        if not small or len(weights) == 1:
            return out
        weights.pop(min(small, key=out.get))


def build_plan(contribution: float, share: float, etf_weights: dict[str, float],
               stock_weights: dict[str, float], min_amount: float = 0.0) -> dict:
    """Return dollar amounts per ticker. If one side has no picks, the other gets everything."""
    if not etf_weights and not stock_weights:
        raise ValueError("No picks to allocate")
    if not stock_weights:
        share = 1.0
    elif not etf_weights:
        share = 0.0
    etf_total = round(contribution * share, 2)
    stock_total = round(contribution - etf_total, 2)
    return {
        "etf_share": share,
        "etf_total": etf_total,
        "stock_total": stock_total,
        "etfs": split(etf_total, etf_weights, min_amount),
        "stocks": split(stock_total, stock_weights, min_amount),
    }
