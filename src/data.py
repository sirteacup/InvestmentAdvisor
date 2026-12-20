"""Market data from yfinance with retries and a daily on-disk cache."""

import json
import logging
import time
from datetime import date
from pathlib import Path

import pandas as pd
import yfinance as yf

from .config import ROOT

log = logging.getLogger(__name__)
CACHE_DIR = ROOT / ".cache"
RETRY_DELAYS = (5, 15, 45)
INFO_FIELDS = ("longName", "currency", "exchange", "financialCurrency", "sector", "trailingPE",
               "forwardPE", "dividendYield", "marketCap", "beta", "quoteType")


def _cache_path(ticker: str, kind: str = "") -> Path:
    return CACHE_DIR / date.today().isoformat() / f"{ticker}{kind}.json"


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
        "last_trade": str(hist.index[-1].date()),
        "return_1y_pct": round((last / first - 1) * 100, 2),
        "high_52w": round(high, 2),
        "low_52w": round(low, 2),
        "off_high_pct": round((last / high - 1) * 100, 2),
    }
    # Short term signals for volatility plays
    if len(close) > 21:
        snap["return_1m_pct"] = round((last / float(close.iloc[-22]) - 1) * 100, 2)
        snap["volatility_20d_pct"] = round(float(close.pct_change().tail(20).std()) * 100, 2)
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


def _num(x) -> float | None:
    return None if pd.isna(x) else round(float(x), 2)


def parse_earnings(df: pd.DataFrame | None, now: pd.Timestamp, last_n: int = 4) -> dict | None:
    """Next earnings date and the last few reported quarters (EPS vs estimate)."""
    if df is None or df.empty:
        return None
    now = now.tz_convert(df.index.tz) if df.index.tz is not None else now.tz_localize(None)
    future = df[df.index > now]
    past = df[(df.index <= now) & df["Reported EPS"].notna()].sort_index(ascending=False)
    out: dict = {}
    if len(future):
        out["next_earnings"] = str(future.index.min().date())
    out["recent_quarters"] = [
        {"date": str(i.date()), "eps_estimate": _num(r["EPS Estimate"]),
         "eps_reported": _num(r["Reported EPS"]), "surprise_pct": _num(r["Surprise(%)"])}
        for i, r in past.head(last_n).iterrows()
    ]
    return out if out["recent_quarters"] or "next_earnings" in out else None


def get_earnings(ticker: str) -> dict | None:
    """Earnings summary for a stock, cached daily. ETFs and failures return None (one try only)."""
    path = _cache_path(ticker, ".earnings")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8")) or None
    try:
        out = parse_earnings(yf.Ticker(ticker).earnings_dates, pd.Timestamp.now(tz="UTC"))
    except Exception as e:
        log.warning("earnings failed for %s: %s", ticker, e)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out or {}), encoding="utf-8")
    return out


def add_earnings(snapshots: dict[str, dict], tickers: list[str]) -> None:
    """Attach earnings to the snapshots of tickers that are stocks (skips ETFs)."""
    for tk in dict.fromkeys(tickers):
        snap = snapshots.get(tk)
        if not snap or "earnings" in snap or snap.get("quoteType") == "ETF":
            continue
        e = get_earnings(tk)
        if e:
            snap["earnings"] = e
