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
    theme: str = ""
    earnings_quarter: str = ""
    earnings_verified: bool = True

    @field_validator("theme")
    @classmethod
    def _theme(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("earnings_quarter")
    @classmethod
    def _quarter(cls, v: str) -> str:
        v = v.strip()
        return "" if v.lower() in ("not found", "none", "n/a", "unknown", "unverified") else v

    @field_validator("ticker")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize(v)


class Research(BaseModel):
    market_summary: str
    etf_share: float | None = None
    short_term_share: float | None = None
    watch_items: list[str] = []
    reflection: str = ""
    picks: list[Pick]


class CostCapError(RuntimeError):
    """The run's worst case cost is over max_cost_usd even after shrinking it."""


SCHEMA = """{
  "market_summary": "2 to 4 sentences",
  "etf_share": 0.65,
  "short_term_share": 0.05,
  "watch_items": ["Opportunities not ready yet, with what would trigger an entry"],
  "reflection": "2 to 4 sentences on the portfolio and past picks, or empty if none given",
  "picks": [
    {"ticker": "XEC.TO", "kind": "etf", "horizon": "long", "theme": "emerging markets",
     "rationale": "...", "risks": "...", "weight": 1},
    {"ticker": "ZAG.TO", "kind": "etf", "horizon": "long", "safety": true, "theme": "bonds",
     "rationale": "...", "weight": 1},
    {"ticker": "ABC.TO", "kind": "stock", "horizon": "long", "theme": "uranium", "rationale": "...",
     "risks": "...", "weight": 1, "earnings_quarter": "Q3 2026", "earnings_verified": true},
    {"ticker": "DEF.TO", "kind": "stock", "horizon": "short", "theme": "gold", "rationale": "...",
     "risks": "...", "weight": 1, "exit_target": "12.50 CAD", "stop_loss": "10.80 CAD",
     "earnings_quarter": "Q3 2026", "earnings_verified": true}
  ]
}"""


def _indent(lines: list[str]) -> str:
    return "\n".join("  " + line for line in lines)


# Fields kept when the prompt has to shrink to fit the cost cap.
COMPACT_FIELDS = ("price", "currency", "last_trade", "financialCurrency", "return_1y_pct",
                  "return_1m_pct", "off_high_pct", "volatility_20d_pct", "forwardPE", "sector",
                  "earnings")


def _compact(snapshots: dict[str, dict]) -> dict[str, dict]:
    return {tk: {k: v for k, v in s.items() if k in COMPACT_FIELDS} for tk, s in snapshots.items()}


def build_prompt(cfg: Config, snapshots: dict[str, dict], shares: dict[str, float],
                 portfolio: dict | None = None, past: dict | None = None,
                 compact: bool = False) -> str:
    if compact:
        snapshots = _compact(snapshots)
        if past:
            past = {k: v for k, v in past.items() if k != "picks"}
    lo, hi = cfg.etf_share.min, cfg.etf_share.max
    if cfg.etf_universe:
        etf_rule = "ETF picks must come from this list (tags in brackets):\n" + _indent([
            f"{t.ticker} [{', '.join(t.tags)}]" + (f" {t.note}" if t.note else "")
            for t in cfg.etf_universe
        ])
    else:
        etf_rule = "ETFs: any ETF, chosen by you."

    if lo == hi:
        sleeves = [f"etf_share is fixed at {lo:.0%} by the investor (safety included). Return {lo} "
                   "and do not discuss choosing a point in a range."]
    else:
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
        "Every price, EPS or dollar figure you write must name its currency and listing, "
        "e.g. 97.88 CAD (TSX) or 0.33 USD EPS. For a pick's price, use the price field in the "
        "market data, which is in that listing's currency. Never quote another listing's price "
        "(such as the NYSE USD price of a TSX stock) as if it were the pick's price.",
        "Earnings are reported in financialCurrency, which can differ from the trading currency.",
        "Round prices and EPS to 2 decimals.",
        "If the market data has a price for a ticker, do not say its price could not be found.",
        "Code fetches prices for picks that are not in the market data after you reply and shows "
        "them in the brief. Never write that you have not seen, found or verified a price; just "
        "do not quote a price you have not seen.",
        "Write for the investor in plain words. Do not name internal fields or their values "
        "(etf_share, safety_share, weight, earnings_verified); say for example 'half goes to safety'.",
        "Earnings quarters may include price_move_pct: the stock's move from the close before the "
        "report to the close after it. Use it to describe how the stock reacted.",
        f"Each currency conversion costs about {cfg.fx_fee_pct}% each way. Use a non CAD listing "
        "only when no CAD listing gives the same exposure, and say so in that pick's risks.",
        f"Stocks priced under {cfg.min_stock_price_cad:g} CAD count as penny stocks and are dropped by code.",
        "Give every pick a short theme label (e.g. uranium, oil and gas, semiconductors, "
        "emerging markets). Use the same label for picks on the same theme.",
        f"Keep any one theme under {cfg.max_theme_share:.0%} of the non safety money unless the "
        "direction clearly asks for it, and spread the rest across themes.",
        "Do not pick two ETFs that do the same job (two cash ETFs, two emerging market ETFs). "
        "Pick one unless the second adds something distinct, and say what.",
        "Avoid stocks that are a top holding of an ETF you also pick, unless you say why.",
        "In market_summary, say whether the picks include a broad market core (a total market "
        "or global index ETF) and why or why not.",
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
    if not cfg.fractional_shares:
        rules.append("The investor can buy whole shares only. Code rounds each pick to whole "
                     "shares and drops picks that cannot afford one, so avoid small amounts in "
                     "high priced shares. Any staged buying plan must split by picks, not by "
                     "fractions of a pick.")
    if shares["short"] and cfg.earnings:
        rules.append("Check next_earnings before a short term play. Avoid holding one through "
                     "earnings unless the earnings move is the thesis.")

    context = []
    if portfolio:
        context.append("Current portfolio (computed by code from the investor's holdings):\n"
                       + json.dumps(portfolio, indent=1))
    if past:
        context.append("Past picks from earlier briefs, scored against today's prices:\n"
                       + json.dumps(past, indent=1))
    if context:
        context.append("Use these in reflection: what is working, what is concentrated or "
                       "missing, and what this contribution should add to. Picks may add to "
                       "existing holdings. Do not chase past winners or sell to cover losers.")
    if portfolio:
        context.append("Keep the plan stable: prefer adding to stocks already held over "
                       "new names. Replace a held stock only if something material changed "
                       "(earnings, guidance, thesis broken), and name the change.")
    context_block = "\n\n".join(context) + "\n\n" if context else ""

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

{context_block}Market data fetched today (trust these numbers over memory). Stocks may include
earnings: next date and recent quarters, EPS reported against estimate:
{json.dumps(snapshots, indent=1)}

Before choosing, you must run web searches: current market conditions, recent news
for the themes above, and current prices or valuations of your top candidates.
For each individual stock you pick, search its most recent earnings call:
guidance, management commentary, and how the stock reacted. Set earnings_quarter
to the quarter you found. The latest quarter is the newest date in recent_quarters
(or results released in the last 3 months). If you could not find that quarter's
results, set earnings_verified false and say so in risks; never present an older
quarter as current.
Base picks on what the searches show, not on memory alone.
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


# USD per million tokens (input, output). Unknown models are priced high on purpose.
PRICES = {
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
FALLBACK_PRICE = (10.0, 50.0)
SEARCH_USD = 0.01           # per web search
# Assumed result tokens each search adds to the context. Calibrated on 2026-12-20:
# 5 searches on a 11.9k prompt used 84.7k input in total, about 1k per search beyond
# re-reading the prompt each turn. 3k keeps a 3x margin.
SEARCH_TOKENS = 3000


def price(model: str) -> tuple[float, float]:
    return PRICES.get(model, FALLBACK_PRICE)


def worst_case_cost(model: str, prompt_tokens: int, searches: int, max_tokens: int) -> float:
    """Upper estimate. With web search the server loop re-reads the growing context each
    turn, so input is summed over turns: (S+1) * prompt + search results piling up."""
    inp, out = price(model)
    input_tokens = (searches + 1) * prompt_tokens + SEARCH_TOKENS * searches * (searches + 1) // 2
    return input_tokens * inp / 1e6 + max_tokens * out / 1e6 + searches * SEARCH_USD


def _tools(cfg: Config, searches: int) -> list[dict]:
    if not (cfg.web_search and searches):
        return []
    return [{"type": cfg.web_search_tool, "name": "web_search", "max_uses": searches}]


def _count_tokens(client, cfg: Config, prompt: str, tools: list[dict]) -> int:
    try:
        return client.messages.count_tokens(
            model=cfg.model, tools=tools, messages=[{"role": "user", "content": prompt}]
        ).input_tokens
    except Exception as e:  # counting is a guard, not a requirement
        log.warning("count_tokens failed (%s), estimating from length", e)
        return len(prompt) // 3 + 2000


def fit_to_budget(cfg: Config, build, count) -> tuple[str, int, float]:
    """Try smaller runs until the worst case fits max_cost_usd. Returns (prompt, searches, cost).
    build(compact) makes the prompt and count(prompt, searches) counts its tokens."""
    full = cfg.web_search_max_uses if cfg.web_search else 0
    steps = [(False, full), (True, full), (True, max(1, full // 2)), (True, 1)]
    if not full:
        steps = [(False, 0), (True, 0)]
    for compact, searches in dict.fromkeys(steps):
        prompt = build(compact)
        cost = worst_case_cost(cfg.model, count(prompt, searches), searches, cfg.max_tokens)
        if cost <= cfg.max_cost_usd:
            if compact or searches < full:
                log.info("shrunk run to fit cost cap: compact=%s searches=%d", compact, searches)
            return prompt, searches, cost
    raise CostCapError(f"Worst case ~${cost:.2f} is over max_cost_usd ${cfg.max_cost_usd:.2f}")


def run_research(cfg: Config, snapshots: dict[str, dict], shares: dict[str, float],
                 portfolio: dict | None = None, past: dict | None = None) -> tuple[Research, float]:
    """Return (research, actual cost in USD)."""
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    prompt, searches, worst = fit_to_budget(
        cfg,
        lambda compact: build_prompt(cfg, snapshots, shares, portfolio, past, compact),
        lambda prompt, n: _count_tokens(client, cfg, prompt, _tools(cfg, n)),
    )
    log.info("worst case cost ~$%.2f (cap $%.2f)", worst, cfg.max_cost_usd)
    resp = client.messages.create(
        model=cfg.model,
        max_tokens=cfg.max_tokens,
        output_config={"effort": cfg.effort},
        tools=_tools(cfg, searches),
        messages=[{"role": "user", "content": prompt}],
    )
    cost = actual_cost(cfg.model, resp.usage)
    text = "".join(b.text for b in resp.content if b.type == "text")
    result = Research.model_validate(_extract_json(text))
    result.picks = [p for p in result.picks if p.weight > 0]
    return result, cost


def actual_cost(model: str, usage) -> float:
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    inp, out = price(model)
    cost = usage.input_tokens * inp / 1e6 + usage.output_tokens * out / 1e6 + searches * SEARCH_USD
    log.info("API cost ~$%.3f (in %d, out %d, searches %d)",
             cost, usage.input_tokens, usage.output_tokens, searches)
    return cost
