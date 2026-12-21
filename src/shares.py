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


def _drop_unaffordable(goal: dict[str, float], budget: float, prices: dict[str, float],
                       notes: list[str]) -> dict[str, float]:
    """Drop picks that cannot buy one share, worst first, rescaling the rest to budget."""
    goal = dict(goal)
    while goal:
        scale = budget / sum(goal.values())
        worst = min(goal, key=lambda tk: goal[tk] * scale / prices[tk])
        if goal[worst] * scale >= prices[worst]:
            break
        notes.append(f"{worst} dropped, ${goal[worst] * scale:,.2f} buys no whole share "
                     f"at ${prices[worst]:,.2f} CAD")
        del goal[worst]
    if not goal:
        return {}
    scale = budget / sum(goal.values())
    return {tk: v * scale for tk, v in goal.items()}


def _fill(goal: dict[str, float], prices: dict[str, float], cash: float,
          shares: dict[str, int]) -> float:
    """Spend cash on extra shares, one at a time, the pick furthest below its goal first.
    Stops when no pick below its goal is affordable. Returns the cash left."""
    while True:
        below = [tk for tk in goal if prices[tk] <= cash + 1e-9
                 and goal[tk] - shares[tk] * prices[tk] > 1e-9]
        if not below:
            return cash
        tk = max(below, key=lambda t: goal[t] - shares[t] * prices[t])
        shares[tk] += 1
        cash -= prices[tk]


def _value(goal: dict[str, float], prices: dict[str, float], shares: dict[str, int]) -> float:
    return sum(shares[tk] * prices[tk] for tk in goal)


def whole_shares(plan: dict, prices: dict[str, float]) -> tuple[dict[str, int], float, list[str]]:
    """Turn a plan's dollar targets into whole shares, in place.

    Safety is rounded first and never ends below its target: it may go over by at
    most one share. The other sleeves share what is left, each rounded within its
    own budget. Picks that cannot afford one share are dropped and their money stays
    in their sleeve. Spare cash then buys extra shares of picks below target.
    Picks with no CAD price stay as dollar amounts. Returns (shares, unspent cash, notes).
    """
    sleeves = plan["sleeves"]
    notes: list[str] = []
    fixed = {tk: a for s in sleeves.values() for tk, a in s["picks"].items() if tk not in prices}
    for tk in fixed:
        notes.append(f"{tk} kept as a dollar amount, no CAD price for whole share math")
    live = {n: {tk: a for tk, a in s["picks"].items() if tk in prices} for n, s in sleeves.items()}
    cash = sum(sum(v.values()) for v in live.values())
    shares: dict[str, int] = {}
    goals: dict[str, dict[str, float]] = {}

    def start(name: str, budget: float) -> None:
        goals[name] = _drop_unaffordable(live[name], budget, prices, notes) if budget > 0 else {}
        for tk, g in goals[name].items():
            shares[tk] = int(g // prices[tk])

    # Safety first, at or above its target.
    s_target = sum(live.get("safety", {}).values())
    if s_target:
        start("safety", s_target)
        g = goals["safety"]
        while g and (short := s_target - _value(g, prices, shares)) > 1e-9:
            closing = [t for t in g if prices[t] >= short]      # one share closes the gap
            tk = (min(closing, key=prices.get) if closing
                  else max(g, key=lambda t: g[t] - shares[t] * prices[t]))
            shares[tk] += 1
        cash -= _value(g, prices, shares)

    # Other sleeves share the rest in proportion to their targets.
    others = {n: sum(v.values()) for n, v in live.items() if n != "safety" and v}
    o_total = sum(others.values())
    pool = cash if not o_total else 0.0
    for name, target in others.items():
        budget = cash * target / o_total
        start(name, budget)
        pool += _fill(goals[name], prices, budget - _value(goals[name], prices, shares), shares)

    # Spare cash from all sleeves tops up picks still below target, safety first.
    for name in sorted(goals, key=lambda n: n != "safety"):
        pool = _fill(goals[name], prices, pool, shares)
    # Whatever is still left buys growth shares, most underweight first, even past
    # target, so little cash sits idle. Safety is already at or above its target.
    every = {tk: g for name in goals if name != "safety" for tk, g in goals[name].items()}
    while True:
        fits = [tk for tk in every if prices[tk] <= pool + 1e-9]
        if not fits:
            break
        tk = min(fits, key=lambda t: shares[t] * prices[t] / every[t])
        shares[tk] += 1
        pool -= prices[tk]

    for sleeve in sleeves.values():
        sleeve["picks"] = {tk: (round(shares.get(tk, 0) * prices[tk], 2) if tk in prices else a)
                           for tk, a in sleeve["picks"].items()}
        sleeve["picks"] = {tk: a for tk, a in sleeve["picks"].items() if a > 0}
        sleeve["amount"] = round(sum(sleeve["picks"].values()), 2)
    return {tk: n for tk, n in shares.items() if n}, round(pool, 2), notes
