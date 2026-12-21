"""Prices in CAD, currency fees, and whole share rounding. Pure functions, no network."""


def cad_price(snapshot: dict, fx: dict[str, float], fee_pct: float) -> float | None:
    """CAD cost of one share, including the conversion fee for non CAD listings."""
    price, cur = (snapshot or {}).get("price"), (snapshot or {}).get("currency") or "CAD"
    if not price:
        return None
    if cur == "CAD":
        return float(price)
    rate = fx.get(cur)
    return round(price * rate * (1 + fee_pct / 100), 4) if rate else None


def whole_shares(plan: dict, prices: dict[str, float]) -> tuple[dict[str, int], float, list[str]]:
    """Turn a plan's dollar targets into whole shares, in place.

    Picks that cannot afford one share are dropped and their money spread over the
    rest of the plan. Leftover cash then buys extra shares, one at a time, of the
    pick furthest below its target. Returns (shares, unspent cash, notes).
    """
    targets = {tk: amt for s in plan["sleeves"].values() for tk, amt in s["picks"].items()}
    total = sum(targets.values())
    notes = []
    for tk in [tk for tk in targets if tk not in prices]:
        notes.append(f"{tk} kept as a dollar amount, no CAD price for whole share math")
    live = {tk: amt for tk, amt in targets.items() if tk in prices}
    budget = total - sum(a for tk, a in targets.items() if tk not in prices)

    # Drop picks that cannot buy one share, smallest share of a share first, then rescale.
    while live:
        scale = budget / sum(live.values())
        worst = min(live, key=lambda tk: live[tk] * scale / prices[tk])
        if live[worst] * scale >= prices[worst] or len(live) == 1:
            break
        notes.append(f"{worst} dropped, ${live[worst]:,.2f} buys no whole share at ${prices[worst]:,.2f} CAD")
        del live[worst]
    if not live:
        return {}, round(budget, 2), notes
    scale = budget / sum(live.values())
    goal = {tk: amt * scale for tk, amt in live.items()}
    shares = {tk: int(goal[tk] // prices[tk]) for tk in live}
    cash = budget - sum(shares[tk] * prices[tk] for tk in live)
    while True:
        affordable = [tk for tk in live if prices[tk] <= cash + 1e-9]
        if not affordable:
            break
        tk = max(affordable, key=lambda t: goal[t] - shares[t] * prices[t])
        shares[tk] += 1
        cash -= prices[tk]

    for sleeve in plan["sleeves"].values():
        sleeve["picks"] = {tk: (round(shares[tk] * prices[tk], 2) if tk in shares else amt)
                           for tk, amt in sleeve["picks"].items()
                           if tk in shares or tk not in prices}
        sleeve["picks"] = {tk: a for tk, a in sleeve["picks"].items() if a > 0}
        sleeve["amount"] = round(sum(sleeve["picks"].values()), 2)
    return {tk: n for tk, n in shares.items() if n}, round(cash, 2), notes
