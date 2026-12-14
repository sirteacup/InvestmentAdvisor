"""Entry point. Run with: python -m src.main [--dry-run]"""

import argparse
import json
import logging
from datetime import date

from dotenv import load_dotenv

from .allocate import build_plan, etf_share
from .config import ROOT, load_config
from .data import get_snapshots, yahoo_symbol
from .notify import send_telegram
from .research import Research, run_research

DISCLAIMER = "Research tool output, not financial advice. Verify before trading."


def _price(snapshots: dict, tk: str) -> str:
    s = snapshots.get(tk) or {}
    if "price" not in s:
        return ""
    return f"  (price {s['price']:.2f} {s.get('currency') or ''})".replace(" )", ")")


def format_message(cfg: dict, plan: dict, research: Research, failed: list[str],
                   snapshots: dict) -> str:
    reasons = {e.ticker: e.reason for e in research.etfs}
    stocks = {s.ticker: s for s in research.stocks}
    lines = [
        f"TFSA brief for {date.today():%b %d, %Y}",
        f"Contribution ${cfg['contribution_cad']:.2f} CAD",
        f"ETFs {plan['etf_share']:.0%} (${plan['etf_total']:.2f}), "
        f"stocks {1 - plan['etf_share']:.0%} (${plan['stock_total']:.2f})",
        "",
        "ETFS",
    ]
    for tk, amt in plan["etfs"].items():
        lines += [f"{tk}  ${amt:.2f}{_price(snapshots, tk)}", f"  {reasons[tk]}"]
    if plan["stocks"]:
        lines += ["", "STOCKS"]
        for tk, amt in plan["stocks"].items():
            s = stocks[tk]
            lines += [f"{tk}  ${amt:.2f}{_price(snapshots, tk)}",
                      f"  Thesis: {s.thesis}", f"  Risks: {s.risks}"]
    lines += ["", "MARKET", research.market_summary]
    if failed:
        lines += ["", f"Dropped or no data (ticker not found): {', '.join(failed)}"]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def run(dry_run: bool) -> str:
    cfg = load_config()
    tickers = (cfg.get("etf_universe") or []) + (cfg.get("stock_watchlist") or [])
    snapshots, failed = get_snapshots(tickers)
    research = run_research(cfg, snapshots)

    # Verify every pick is a real ticker; drop the ones yfinance can't find.
    for p in [*research.etfs, *research.stocks]:
        p.ticker = yahoo_symbol(p.ticker)
    picks = [e.ticker for e in research.etfs] + [s.ticker for s in research.stocks]
    new_snaps, bad = get_snapshots([t for t in picks if t not in snapshots])
    snapshots.update(new_snaps)
    failed += bad
    research.etfs = [e for e in research.etfs if e.ticker in snapshots]
    research.stocks = [s for s in research.stocks if s.ticker in snapshots]

    lo, hi = cfg["etf_share"]["min"], cfg["etf_share"]["max"]
    share = etf_share(cfg["risk_level"], lo, hi)
    if research.etf_share is not None:
        share = round(min(max(research.etf_share, lo), hi), 4)
    plan = build_plan(
        cfg["contribution_cad"], share,
        {e.ticker: e.weight for e in research.etfs},
        {s.ticker: s.weight for s in research.stocks},
        cfg.get("min_pick_cad", 10),
    )
    msg = format_message(cfg, plan, research, failed, snapshots)

    history = ROOT / "history"
    history.mkdir(exist_ok=True)
    (history / f"{date.today().isoformat()}.json").write_text(
        json.dumps({"plan": plan, "research": research.model_dump(), "failed": failed}, indent=2),
        encoding="utf-8",
    )
    if dry_run:
        print(msg)
    else:
        send_telegram(msg)
    return msg


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="print instead of sending")
    run(parser.parse_args().dry_run)
