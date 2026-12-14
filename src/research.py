"""Claude research step. Returns validated picks and weights, never dollar amounts."""

import json
import logging
import os

import anthropic
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


class EtfPick(BaseModel):
    ticker: str
    reason: str
    weight: float = Field(ge=0)


class StockPick(BaseModel):
    ticker: str
    thesis: str
    risks: str
    weight: float = Field(ge=0)


class Research(BaseModel):
    market_summary: str
    etf_share: float | None = None
    etfs: list[EtfPick]
    stocks: list[StockPick] = []


SCHEMA = """{
  "market_summary": "2 to 4 sentences",
  "etf_share": 0.65,
  "etfs": [{"ticker": "XEQT.TO", "reason": "...", "weight": 0.6}],
  "stocks": [{"ticker": "RY.TO", "thesis": "...", "risks": "...", "weight": 0.5}]
}"""


def build_prompt(cfg: dict, snapshots: dict[str, dict]) -> str:
    universe = cfg.get("etf_universe") or []
    etf_rule = (f"choose only from these: {', '.join(universe)}" if universe
                else "any ETF, chosen by you")
    lo, hi = cfg["etf_share"]["min"], cfg["etf_share"]["max"]
    return f"""You are a research assistant for a Canadian investor's TFSA. You suggest
which ETFs and individual stocks to buy with a biweekly contribution. Code
computes all dollar amounts, so you only choose tickers, relative weights, and
the ETF share.

Investor profile
Risk level: {cfg['risk_level']}
Horizon: {cfg['horizon_years']} years
Max individual stocks: {cfg.get('max_single_stocks') or 'no limit'}
ETF share of this contribution: pick a value from {lo} to {hi} based on current
conditions (lower when stock opportunities are strong, higher when not)
ETFs: {etf_rule}
Stock watchlist (optional starting points): {', '.join(cfg.get('stock_watchlist') or []) or 'none'}
Exclude: {', '.join(cfg.get('exclude') or []) or 'none'}
Direction from the investor: {cfg.get('direction') or 'none'}

TFSA rules to respect
Prefer Canadian listed securities (.TO) to avoid currency conversion.
US dividends face 15% withholding tax in a TFSA, which is not recoverable.
No day trading or options. Long term buy and hold only.

Market data fetched today (trust these numbers over memory):
{json.dumps(snapshots, indent=1)}

Before choosing, you must run web searches: current market conditions, recent news
and earnings for the themes above, and current prices or valuations of your top
candidates. Base picks on what the searches show, not on memory alone.
Do not state figures you have not seen in the data above or in search results.

List only securities to buy now (weight above 0); leave out anything you rejected.
Reply with only a JSON object in this shape, weights within each list are relative:
{SCHEMA}"""


def _extract_json(text: str) -> dict:
    """Return the last JSON object in text that has an "etfs" key (else the last object)."""
    decoder, found, i = json.JSONDecoder(), [], text.find("{")
    while i != -1:
        try:
            obj, end = decoder.raw_decode(text, i)
            if isinstance(obj, dict):
                found.append(obj)
            i = text.find("{", end)
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
    if not found:
        raise ValueError("No JSON object in model reply")
    return next((o for o in reversed(found) if "etfs" in o), found[-1])


def run_research(cfg: dict, snapshots: dict[str, dict]) -> Research:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    tools = []
    if cfg.get("web_search", True):
        tools.append({"type": cfg.get("web_search_tool", "web_search_20260318"),
                      "name": "web_search", "max_uses": cfg.get("web_search_max_uses", 5)})
    resp = client.messages.create(
        model=cfg.get("model", "claude-sonnet-5-5"),
        max_tokens=cfg.get("max_tokens", 8000),
        output_config={"effort": cfg.get("effort", "medium")},
        tools=tools,
        messages=[{"role": "user", "content": build_prompt(cfg, snapshots)}],
    )
    log_cost(resp.usage)
    text = "".join(b.text for b in resp.content if b.type == "text")
    result = Research.model_validate(_extract_json(text))
    result.etfs = [e for e in result.etfs if e.weight > 0]
    result.stocks = [s for s in result.stocks if s.weight > 0]
    allowed = set(cfg.get("etf_universe") or [])
    if allowed:
        result.etfs = [e for e in result.etfs if e.ticker in allowed]
    excluded = set(cfg.get("exclude") or [])
    result.stocks = [s for s in result.stocks if s.ticker not in excluded]
    if cfg.get("max_single_stocks"):
        result.stocks = result.stocks[: cfg["max_single_stocks"]]
    return result


# Sonnet 5.5: $2 / $10 per MTok; web search $10 per 1000 searches.
def log_cost(usage) -> None:
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    cost = usage.input_tokens * 2e-6 + usage.output_tokens * 10e-6 + searches * 0.01
    log.info("API cost ~$%.3f (in %d, out %d, searches %d)",
             cost, usage.input_tokens, usage.output_tokens, searches)
