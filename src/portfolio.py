"""Numbers on your current holdings. Code does the math; the model only reflects on it.

Values are in each ticker's own currency and summed as is, so a mix of CAD and USD
listings is approximate. Prefer CAD listings.
"""

from .config import Holding


def summarize(holdings: list[Holding], snapshots: dict[str, dict]) -> dict | None:
    if not holdings:
        return None
    positions, missing = [], []
    for h in holdings:
        snap = snapshots.get(h.ticker)
        if not snap or "price" not in snap:
            missing.append(h.ticker)
            continue
        value = h.shares * snap["price"]
        cost = h.shares * h.avg_cost
        positions.append({
            "ticker": h.ticker,
            "value": round(value, 2),
            "gain_pct": round((value / cost - 1) * 100, 2) if cost else None,
            "sector": snap.get("sector") or ("ETF" if snap.get("quoteType") == "ETF" else "other"),
            "_cost": cost,
        })
    total = sum(p["value"] for p in positions)
    cost = sum(p["_cost"] for p in positions)
    sectors: dict[str, float] = {}
    for p in positions:
        p["weight_pct"] = round(p["value"] / total * 100, 1) if total else 0.0
        sectors[p["sector"]] = sectors.get(p["sector"], 0) + p["weight_pct"]
        del p["_cost"]
    positions.sort(key=lambda p: p["value"], reverse=True)
    return {
        "total_value": round(total, 2),
        "total_cost": round(cost, 2),
        "gain_pct": round((total / cost - 1) * 100, 2) if cost else None,
        "positions": positions,
        "sector_weights_pct": {k: round(v, 1) for k, v in sorted(sectors.items(), key=lambda kv: -kv[1])},
        "missing_prices": missing,
    }
