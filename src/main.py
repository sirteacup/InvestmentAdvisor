"""Entry point. Run with: python -m src.main [--dry-run]"""

import argparse
import logging
from datetime import date

from dotenv import load_dotenv

from .allocate import build_plan, pick_in_range
from .config import ROOT, Config, load_config
from . import history
from .checks import earnings_flag, share_counts, stale_prices, theme_warnings
from .data import add_earnings, get_snapshots
from .notify import send_telegram
from .portfolio import summarize
from .research import CostCapError, Pick, Research, run_research
from .rules import apply_rules, drop_unfunded_short, resolve_shares

DISCLAIMER = "Research tool output, not financial advice. Verify before trading."
SECTIONS = (
    ("long_etf", "LONG TERM ETFS"),
    ("long_stock", "LONG TERM STOCKS"),
    ("safety", "SAFETY"),
    ("short", "SHORT TERM PLAYS"),
)
LABELS = {"long_etf": "long ETFs", "long_stock": "long stocks", "safety": "safety", "short": "short term"}


def config_shares(cfg: Config) -> dict[str, float]:
    """Shares known before research. The model may move etf within its range later."""
    return {
        "etf": pick_in_range(cfg.risk_level, cfg.etf_share.min, cfg.etf_share.max),
        "safety": pick_in_range(cfg.risk_level, cfg.safety_share.min, cfg.safety_share.max),
        "short": cfg.short_term_share,
    }


FRACTIONAL_NOTE = ("Wealthsimple allows fractional shares only on some securities. "
                   "Buying whole shares only leaves ${:,.2f} unspent.")


def _price(snapshots: dict, tk: str, amount: float) -> tuple[str, float]:
    """Price text with share counts, and the cash left over if only whole shares can be bought."""
    s = snapshots.get(tk) or {}
    if "price" not in s:
        return "", 0.0
    cur = s.get("currency") or "?"
    text = f"price {s['price']:.2f} {cur}"
    if cur != "CAD":
        return f"  ({text})", 0.0
    frac, whole, cost = share_counts(amount, s["price"])
    return f"  ({text}, {frac:g} sh, whole {whole} = ${cost:,.2f})", round(amount - cost, 2)


def _next_earnings(snapshots: dict, tk: str) -> str | None:
    return ((snapshots.get(tk) or {}).get("earnings") or {}).get("next_earnings")


def _portfolio_lines(portfolio: dict) -> list[str]:
    gain = portfolio["gain_pct"]
    lines = ["", "PORTFOLIO",
             f"Value ${portfolio['total_value']:,.2f} (cost ${portfolio['total_cost']:,.2f}"
             + (f", {gain:+.1f}%)" if gain is not None else ")")]
    for pos in portfolio["positions"][:8]:
        g = pos["gain_pct"]
        lines.append(f"  {pos['ticker']}  {pos['weight_pct']:.0f}%" + (f"  {g:+.1f}%" if g is not None else ""))
    if portfolio["missing_prices"]:
        lines.append(f"  No price for {', '.join(portfolio['missing_prices'])}")
    return lines


def _past_lines(past: dict) -> list[str]:
    b, w = past["best"], past["worst"]
    return ["", "PAST PICKS",
            f"{past['count']} picks over {past['runs']} brief{'s' if past['runs'] != 1 else ''}: avg {past['avg_return_pct']:+.1f}%, "
            f"best {b['ticker']} {b['return_pct']:+.1f}%, worst {w['ticker']} {w['return_pct']:+.1f}%"]


def format_message(plan: dict, research: Research, picks: dict[str, Pick], notes: list[str],
                   failed: list[str], snapshots: dict, portfolio: dict | None = None,
                   past: dict | None = None, cost: float | None = None,
                   flags: dict[str, tuple[str, str]] | None = None) -> str:
    flags = flags or {}
    leftover = 0.0
    total = plan["contribution"]
    split = ", ".join(f"{LABELS[k]} {plan['sleeves'][k]['amount'] / total:.0%}"
                      for k, _ in SECTIONS if plan["sleeves"][k]["amount"])
    lines = [
        f"TFSA brief for {date.today():%b %d, %Y}",
        f"Contribution ${total:.2f} CAD",
        f"Split: {split}",
    ]
    for key, title in SECTIONS:
        sleeve = plan["sleeves"][key]
        if not sleeve["picks"]:
            continue
        lines += ["", f"{title}  ${sleeve['amount']:.2f}"]
        for tk, amt in sleeve["picks"].items():
            p = picks[tk]
            price_text, left = _price(snapshots, tk, amt)
            leftover += left
            theme = f"  [{p.theme}]" if p.theme else ""
            lines += [f"{tk}  ${amt:.2f}{price_text}{theme}", f"  Why: {p.rationale}"]
            if p.risks:
                lines.append(f"  Risks: {p.risks}")
            if key == "short":
                lines.append(f"  Exit: {p.exit_target or 'not given'}  Stop: {p.stop_loss or 'not given'}")
            if p.kind == "stock" and (p.earnings_quarter or _next_earnings(snapshots, tk)):
                parts = [f"based on {p.earnings_quarter}"] if p.earnings_quarter else []
                if _next_earnings(snapshots, tk):
                    parts.append(f"next {_next_earnings(snapshots, tk)}")
                lines.append(f"  Earnings: {', '.join(parts)}")
            if tk in flags:
                label, reason = flags[tk]
                lines.append(f"  {label}: {reason}")
    if research.watch_items:
        lines += ["", "WATCH"] + [f"  {w}" for w in research.watch_items]
    if portfolio:
        lines += _portfolio_lines(portfolio)
    if past:
        lines += _past_lines(past)
    if research.reflection and (portfolio or past):
        lines += ["", "REFLECTION", research.reflection]
    lines += ["", "MARKET", research.market_summary]
    notes = notes + [f"No {src} picks, its money went to {dest}" for src, dest in plan["moved"]]
    if failed:
        notes.append(f"Dropped or no data (ticker not found): {', '.join(failed)}")
    if leftover >= 0.01:
        notes.append(FRACTIONAL_NOTE.format(leftover))
    if cost is not None:
        notes.append(f"API cost ~${cost:.2f}")
    if notes:
        lines += ["", "NOTES"] + [f"  {n}" for n in notes]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def _deliver(msg: str, dry_run: bool) -> None:
    if dry_run:
        print(msg)
    else:
        send_telegram(msg)


def run(dry_run: bool) -> str:
    cfg = load_config()
    held = [h.ticker for h in cfg.holdings]
    snapshots, failed = get_snapshots([t.ticker for t in cfg.etf_universe] + cfg.stock_watchlist + held)
    if cfg.earnings:
        add_earnings(snapshots, cfg.stock_watchlist + held)
    portfolio = summarize(cfg.holdings, snapshots)

    # Past picks need today's prices, but stay out of the prompt's market data.
    past_raw = history.load_past(cfg.history_runs) if cfg.history_runs else []
    past_prices, _ = get_snapshots([p["ticker"] for p in past_raw if p["ticker"] not in snapshots])
    past = history.score(past_raw, {**snapshots, **past_prices})

    shares = config_shares(cfg)
    try:
        research, cost = run_research(cfg, snapshots, shares, portfolio, past)
    except CostCapError as e:
        msg = f"TFSA brief skipped on {date.today():%b %d, %Y}: {e}. Lower max_tokens or web_search_max_uses."
        _deliver(msg, dry_run)
        return msg

    # Verify every pick is a real ticker; drop the ones yfinance can't find.
    new_snaps, bad = get_snapshots([p.ticker for p in research.picks if p.ticker not in snapshots])
    snapshots.update(new_snaps)
    failed += bad
    research.picks = [p for p in research.picks if p.ticker in snapshots]
    today = date.today()
    stale = stale_prices([p.ticker for p in research.picks], snapshots, today)
    research.picks = [p for p in research.picks if p.ticker not in stale]
    if cfg.earnings:
        add_earnings(snapshots, [p.ticker for p in research.picks if p.kind == "stock"])

    shares = resolve_shares(cfg, research, shares)
    sleeves, picks, notes = apply_rules(cfg, research)
    notes += [f"{tk} dropped, last trade {snapshots[tk]['last_trade']} is too old" for tk in stale]
    drop_unfunded_short(sleeves, shares, notes)
    plan = build_plan(cfg.contribution_cad, shares["etf"], shares["safety"], shares["short"],
                      sleeves, cfg.min_pick_cad)
    notes += theme_warnings(plan, picks, cfg.max_theme_share)
    flags = {tk: f for tk, p in picks.items() if (f := earnings_flag(p, snapshots.get(tk), today))}
    msg = format_message(plan, research, picks, notes, failed, snapshots, portfolio, past, cost, flags)
    history.save(plan, snapshots, dry_run)
    _deliver(msg, dry_run)
    return msg


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print instead of sending")
    run(parser.parse_args().dry_run)
