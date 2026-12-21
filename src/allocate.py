"""Deterministic money math. The model never does arithmetic.

The contribution is split into four sleeves:
  short       short term plays, capped by short_term_share
  safety      safety ETFs, sized by safety_share
  long_etf    long term ETFs, topping ETFs up to etf_share overall
  long_stock  long term stocks, everything left
A sleeve with no picks hands its money to the next sleeve in FALLBACK.
"""

RISK_POSITION = {"conservative": 1.0, "balanced": 0.5, "aggressive": 0.0}
SLEEVES = ("long_etf", "long_stock", "safety", "short")
FALLBACK = {
    "short": ("long_stock", "long_etf", "safety"),
    "safety": ("long_etf", "long_stock"),
    "long_stock": ("long_etf", "safety"),
    "long_etf": ("long_stock", "safety"),
}


def pick_in_range(risk_level: str, lo: float, hi: float) -> float:
    """Conservative takes the top of the range, aggressive the bottom."""
    if not 0 <= lo <= hi <= 1:
        raise ValueError(f"range must satisfy 0 <= min <= max <= 1, got {lo}, {hi}")
    if risk_level not in RISK_POSITION:
        raise ValueError(f"risk_level must be one of {list(RISK_POSITION)}, got {risk_level!r}")
    return round(lo + (hi - lo) * RISK_POSITION[risk_level], 4)


def _split_cents(total: int, weights: dict[str, float]) -> dict[str, int]:
    """Whole dollars per pick (largest remainder first), stray cents to the biggest pick."""
    wsum = sum(weights.values())
    dollars = total // 100
    exact = {k: dollars * v / wsum for k, v in weights.items()}
    out = {k: int(x) for k, x in exact.items()}
    order = sorted(weights, key=lambda k: (exact[k] - out[k], weights[k]), reverse=True)
    for k in order[:dollars - sum(out.values())]:
        out[k] += 1
    out = {k: v * 100 for k, v in out.items()}
    out[max(weights, key=weights.get)] += total - sum(out.values())
    return out


def split_cents(total: int, weights: dict[str, float], min_cents: int = 0) -> dict[str, int]:
    """Split cents by weights so the parts sum to the total.
    Picks below min_cents are dropped one at a time (smallest first) and their
    money goes to the rest. The last pick is always kept."""
    weights = {k: v for k, v in weights.items() if v > 0}
    if not weights or total <= 0:
        return {}
    while True:
        out = _split_cents(total, weights)
        small = [k for k, v in out.items() if v < min_cents]
        if not small or len(weights) == 1:
            return out
        weights.pop(min(small, key=out.get))


def sleeve_targets(contribution: float, etf_share: float, safety_share: float,
                   short_share: float) -> dict[str, int]:
    """Target cents per sleeve before fallbacks."""
    total = round(contribution * 100)
    short = round(total * short_share)
    safety = round(total * safety_share)
    long_etf = min(max(0, round(total * etf_share) - safety), total - short - safety)
    return {"short": short, "safety": safety, "long_etf": long_etf,
            "long_stock": total - short - safety - long_etf}


def build_plan(contribution: float, etf_share: float, safety_share: float, short_share: float,
               sleeves: dict[str, dict[str, float]], min_amount: float = 0.0) -> dict:
    """sleeves maps sleeve name to {ticker: relative weight}. Returns dollars per sleeve and ticker."""
    cents = sleeve_targets(contribution, etf_share, safety_share, short_share)
    moved = []
    for name in ("short", "safety", "long_stock", "long_etf"):
        if cents[name] and not sleeves.get(name):
            dest = next((d for d in FALLBACK[name] if sleeves.get(d)), None)
            if dest is None:
                raise ValueError("No picks to allocate")
            cents[dest] += cents[name]
            moved.append((name, dest))
            cents[name] = 0
    min_cents = round(min_amount * 100)
    return {
        "contribution": contribution,
        "moved": moved,
        "sleeves": {
            name: {
                "amount": cents[name] / 100,
                "picks": {tk: c / 100 for tk, c in
                          split_cents(cents[name], sleeves.get(name, {}), min_cents).items()},
            }
            for name in SLEEVES
        },
    }
