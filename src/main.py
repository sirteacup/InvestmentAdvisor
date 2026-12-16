"""Entry point. Run with: python -m src.main [--dry-run]"""

import argparse
import json
import logging
from datetime import date

from dotenv import load_dotenv

from .allocate import build_plan, pick_in_range
from .config import ROOT, Config, load_config
from .data import get_snapshots
from .notify import send_telegram
from .research import Pick, Research, run_research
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


def _price(snapshots: dict, tk: str) -> str:
    s = snapshots.get(tk) or {}
    if "price" not in s:
        return ""
    return f"  (price {s['price']:.2f} {s.get('currency') or ''})".replace(" )", ")")


def format_message(plan: dict, research: Research, picks: dict[str, Pick], notes: list[str],
                   failed: list[str], snapshots: dict) -> str:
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
            lines += [f"{tk}  ${amt:.2f}{_price(snapshots, tk)}", f"  Why: {p.rationale}"]
            if p.risks:
                lines.append(f"  Risks: {p.risks}")
            if key == "short":
                lines.append(f"  Exit: {p.exit_target or 'not given'}  Stop: {p.stop_loss or 'not given'}")
    if research.watch_items:
        lines += ["", "WATCH"] + [f"  {w}" for w in research.watch_items]
    lines += ["", "MARKET", research.market_summary]
    notes = notes + [f"No {src} picks, its money went to {dest}" for src, dest in plan["moved"]]
    if failed:
        notes.append(f"Dropped or no data (ticker not found): {', '.join(failed)}")
    if notes:
        lines += ["", "NOTES"] + [f"  {n}" for n in notes]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def run(dry_run: bool) -> str:
    cfg = load_config()
    tickers = [t.ticker for t in cfg.etf_universe] + cfg.stock_watchlist
    snapshots, failed = get_snapshots(tickers)
    shares = config_shares(cfg)
    research = run_research(cfg, snapshots, shares)

    # Verify every pick is a real ticker; drop the ones yfinance can't find.
    new_snaps, bad = get_snapshots([p.ticker for p in research.picks if p.ticker not in snapshots])
    snapshots.update(new_snaps)
    failed += bad
    research.picks = [p for p in research.picks if p.ticker in snapshots]

    shares = resolve_shares(cfg, research, shares)
    sleeves, picks, notes = apply_rules(cfg, research)
    drop_unfunded_short(sleeves, shares, notes)
    plan = build_plan(cfg.contribution_cad, shares["etf"], shares["safety"], shares["short"],
                      sleeves, cfg.min_pick_cad)
    msg = format_message(plan, research, picks, notes, failed, snapshots)

    history = ROOT / "history"
    history.mkdir(exist_ok=True)
    (history / f"{date.today().isoformat()}.json").write_text(
        json.dumps({"shares": shares, "plan": plan, "research": research.model_dump(),
                    "notes": notes, "failed": failed}, indent=2),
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
