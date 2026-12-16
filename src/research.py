"""Claude research step. Returns validated picks and relative weights, never dollar amounts.

The prompt is built from the config, so new rules belong in config.yaml first.
Rules are enforced again in code by rules.py.
"""

import json
import logging
import os
from typing import Literal

import anthropic
from pydantic import BaseModel, Field, field_validator

from .config import Config
from .tickers import normalize

log = logging.getLogger(__name__)


class Pick(BaseModel):
    ticker: str
    kind: Literal["etf", "stock"]
    horizon: Literal["long", "short"] = "long"
    safety: bool = False
    rationale: str
    risks: str = ""
    weight: float = Field(ge=0)
    exit_target: str = ""
    stop_loss: str = ""

    @field_validator("ticker")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize(v)


class Research(BaseModel):
    market_summary: str
    etf_share: float | None = None
    short_term_share: float | None = None
    watch_items: list[str] = []
    picks: list[Pick]


SCHEMA = """{
  "market_summary": "2 to 4 sentences",
  "etf_share": 0.65,
  "short_term_share": 0.05,
  "watch_items": ["Opportunities not ready yet, with what would trigger an entry"],
  "picks": [
    {"ticker": "XEC.TO", "kind": "etf", "horizon": "long", "rationale": "...", "risks": "...", "weight": 1},
    {"ticker": "ZAG.TO", "kind": "etf", "horizon": "long", "safety": true, "rationale": "...", "weight": 1},
    {"ticker": "ABC.TO", "kind": "stock", "horizon": "short", "rationale": "...", "risks": "...",
     "weight": 1, "exit_target": "price level", "stop_loss": "price level"}
  ]
}"""


def _indent(lines: list[str]) -> str:
    return "\n".join("  " + line for line in lines)


def build_prompt(cfg: Config, snapshots: dict[str, dict], shares: dict[str, float]) -> str:
    lo, hi = cfg.etf_share.min, cfg.etf_share.max
    if cfg.etf_universe:
        etf_rule = "ETF picks must come from this list (tags in brackets):\n" + _indent([
            f"{t.ticker} [{', '.join(t.tags)}]" + (f" {t.note}" if t.note else "")
            for t in cfg.etf_universe
        ])
    else:
        etf_rule = "ETFs: any ETF, chosen by you."

    sleeves = [f"etf_share: pick a value from {lo} to {hi} based on current conditions "
               "(lower when stock opportunities are strong, higher when not). "
               "It covers all ETFs, safety included."]
    if shares["safety"]:
        sleeves.append(f"Safety ETFs: {shares['safety']:.0%} of the contribution. Include at least one, "
                       "marked safety true (bonds, cash, gold bullion or similar).")
    if shares["short"]:
        sleeves.append(f"short_term_share: pick a value from 0 to {shares['short']} for short term "
                       "plays, sized to how strong they are. Use 0 if none are worth it. "
                       "Unused money goes to long term stocks.")
    sleeves.append("Long term individual stocks: the rest.")

    stock_cap = cfg.max_single_stocks if cfg.max_single_stocks is not None else "no limit"
    rules = [
        "Prefer Canadian listed securities (.TO) to avoid currency conversion.",
        "US dividends face 15% withholding tax in a TFSA, which is not recoverable.",
        "No options, margin, short selling, or penny stocks.",
        f"Long term individual stocks: {stock_cap}.",
    ]
    if shares["short"]:
        rules += [
            f"At most {cfg.max_short_term_picks} picks may use horizon short. Each needs exit_target "
            "and stop_loss as price levels grounded in the data provided.",
            "Leveraged ETFs reset daily and decay over time. Use them only as short picks.",
            "Short plays should be occasional. Frequent trading in a TFSA can be taxed as business income.",
        ]
    else:
        rules.append("Every pick must use horizon long. Do not pick leveraged ETFs.")

    return f"""You are a research assistant for a Canadian investor's TFSA. You suggest what to
buy with a contribution. Code computes all dollar amounts, so you choose tickers,
a horizon, relative weights, and the ETF share only. Weights are relative within
each sleeve.

Investor profile
  Risk level: {cfg.risk_level}
  Horizon: {cfg.horizon_years} years
  Direction: {cfg.direction.strip() or 'none'}

Sleeves
{_indent(sleeves)}

{etf_rule}
Stock watchlist (optional starting points): {', '.join(cfg.stock_watchlist) or 'none'}
Exclude (tickers or sectors): {', '.join(cfg.exclude) or 'none'}

Rules
{_indent(rules)}

Market data fetched today (trust these numbers over memory):
{json.dumps(snapshots, indent=1)}

Before choosing, you must run web searches: current market conditions, recent news
and earnings for the themes above, and current prices or valuations of your top
candidates. Base picks on what the searches show, not on memory alone.
Do not state figures you have not seen in the data above or in search results.

List only securities to buy now (weight above 0); leave out anything you rejected.
Put ideas that are not ready yet in watch_items.
Reply with only a JSON object in this shape:
{SCHEMA}"""


def _extract_json(text: str) -> dict:
    """Return the last JSON object in text that has a "picks" key (else the last object)."""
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
    return next((o for o in reversed(found) if "picks" in o), found[-1])


def run_research(cfg: Config, snapshots: dict[str, dict], shares: dict[str, float]) -> Research:
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    tools = []
    if cfg.web_search:
        tools.append({"type": cfg.web_search_tool, "name": "web_search",
                      "max_uses": cfg.web_search_max_uses})
    resp = client.messages.create(
        model=cfg.model,
        max_tokens=cfg.max_tokens,
        output_config={"effort": cfg.effort},
        tools=tools,
        messages=[{"role": "user", "content": build_prompt(cfg, snapshots, shares)}],
    )
    log_cost(resp.usage)
    text = "".join(b.text for b in resp.content if b.type == "text")
    result = Research.model_validate(_extract_json(text))
    result.picks = [p for p in result.picks if p.weight > 0]
    return result


# Sonnet 5.5: $2 / $10 per MTok; web search $10 per 1000 searches.
def log_cost(usage) -> None:
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    cost = usage.input_tokens * 2e-6 + usage.output_tokens * 10e-6 + searches * 0.01
    log.info("API cost ~$%.3f (in %d, out %d, searches %d)",
             cost, usage.input_tokens, usage.output_tokens, searches)
