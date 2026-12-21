"""Saves each brief's picks and scores past picks against today's prices.

The repo is public and the workflow commits history/, so a record holds only the
date, ticker, sleeve and price of each pick: no dollar amounts, holdings or notes.
Dry runs save to history/dry/, which is gitignored.
"""

import json
import logging
from datetime import date, timedelta
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)
HISTORY_DIR = ROOT / "history"
MIN_AGE_DAYS = 14   # younger briefs have barely moved, so scoring them says nothing


def save(plan: dict, snapshots: dict[str, dict], dry_run: bool, today: date | None = None) -> Path:
    today = today or date.today()
    picks = [
        {"ticker": tk, "sleeve": name, "price": (snapshots.get(tk) or {}).get("price")}
        for name, sleeve in plan["sleeves"].items() for tk in sleeve["picks"]
    ]
    folder = HISTORY_DIR / "dry" if dry_run else HISTORY_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{today.isoformat()}.json"
    path.write_text(json.dumps({"date": today.isoformat(), "picks": picks}, indent=1), encoding="utf-8")
    return path


def load_past(runs: int, before: date | None = None, folder: Path = HISTORY_DIR) -> list[dict]:
    """Picks from the last `runs` saved briefs at least MIN_AGE_DAYS before `before`.
    Old format or odd files are skipped."""
    before = (before or date.today()) - timedelta(days=MIN_AGE_DAYS - 1)
    out = []
    for path in sorted(folder.glob("*.json"), reverse=True):
        if len({p["date"] for p in out}) >= runs:
            break
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            if date.fromisoformat(rec["date"]) >= before:
                continue
            out += [{"date": rec["date"], **p} for p in rec["picks"] if p.get("price")]
        except (KeyError, TypeError, ValueError) as e:
            log.info("skipping %s: %s", path.name, e)
    return out


def score(past: list[dict], snapshots: dict[str, dict]) -> dict | None:
    """Return since each past pick, plus a summary. Picks with no price today are left out."""
    scored = []
    for p in past:
        now = (snapshots.get(p["ticker"]) or {}).get("price")
        if now:
            scored.append({**p, "now": now, "return_pct": round((now / p["price"] - 1) * 100, 2)})
    if not scored:
        return None
    scored.sort(key=lambda p: p["return_pct"], reverse=True)
    return {
        "runs": len({p["date"] for p in scored}),
        "count": len(scored),
        "avg_return_pct": round(sum(p["return_pct"] for p in scored) / len(scored), 2),
        "best": scored[0],
        "worst": scored[-1],
        "picks": [{k: p[k] for k in ("date", "ticker", "sleeve", "return_pct")} for p in scored],
    }
