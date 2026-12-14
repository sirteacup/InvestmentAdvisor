"""Market data from yfinance with retries and a daily on-disk cache."""

import json
import logging
import time
from datetime import date
from pathlib import Path

import yfinance as yf

from .config import ROOT

log = logging.getLogger(__name__)
CACHE_DIR = ROOT / ".cache"
RETRY_DELAYS = (5, 15, 45)
INFO_FIELDS = ("longName", "currency", "sector", "trailingPE", "forwardPE",
               "dividendYield", "marketCap", "beta")


def yahoo_symbol(ticker: str) -> str:
    """Canadian class/unit suffixes use a dash on Yahoo: BIP.UN.TO -> BIP-UN.TO."""
    t = ticker.strip().upper()
    if t.count(".") > 1:
        base, exch = t.rsplit(".", 1)
        return f"{base.replace('.', '-')}.{exch}"
    return t


def _cache_path(ticker: str) -> Path:
    return CACHE_DIR / date.today().isoformat() / f"{ticker}.json"


def _fetch(ticker: str) -> dict:
    t = yf.Ticker(ticker)
    hist = t.history(period="1y", auto_adjust=True)
    if hist.empty:
        raise ValueError(f"No price history for {ticker}")
    close = hist["Close"]
    last, first = float(close.iloc[-1]), float(close.iloc[0])
    high, low = float(close.max()), float(close.min())
    snap = {
        "ticker": ticker,
        "price": round(last, 2),
        "return_1y_pct": round((last / first - 1) * 100, 2),
        "high_52w": round(high, 2),
        "low_52w": round(low, 2),
        "off_high_pct": round((last / high - 1) * 100, 2),
    }
    try:
        info = t.info or {}
        snap.update({k: info.get(k) for k in INFO_FIELDS if info.get(k) is not None})
    except Exception as e:  # info endpoint is flakier than history
        log.warning("info failed for %s: %s", ticker, e)
    return snap


def get_snapshot(ticker: str) -> dict | None:
    path = _cache_path(ticker)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt, delay in enumerate((0, *RETRY_DELAYS)):
        time.sleep(delay)
        try:
            snap = _fetch(ticker)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(snap), encoding="utf-8")
            return snap
        except Exception as e:
            log.warning("fetch %s attempt %d failed: %s", ticker, attempt + 1, e)
    return None


def get_snapshots(tickers: list[str]) -> tuple[dict[str, dict], list[str]]:
    """Return (snapshots by ticker, tickers that failed)."""
    snaps, failed = {}, []
    for tk in dict.fromkeys(tickers):
        snap = get_snapshot(tk)
        if snap:
            snaps[tk] = snap
        else:
            failed.append(tk)
        time.sleep(1)
    return snaps, failed
