"""Config schema and loader. Sources in order: CONFIG_YAML env var, config.yaml, config.example.yaml.

Only contribution_cad is required. Every other field has a default, so older and
smaller configs keep working. Unknown keys are rejected so typos surface early.
"""

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .tickers import normalize

ROOT = Path(__file__).resolve().parent.parent

# Tags with rules attached in code. Any other tag (emerging, semis, gold...) is
# passed to the model as a label only.
SAFETY = "safety"
LEVERAGED = "leveraged"


class Range(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min: float = Field(ge=0, le=1)
    max: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self):
        if self.min > self.max:
            raise ValueError(f"min ({self.min}) must be <= max ({self.max})")
        return self


class Ticker(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticker: str
    tags: list[str] = ["growth"]
    note: str = ""

    @field_validator("ticker")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize(v)

    @property
    def is_safety(self) -> bool:
        return SAFETY in self.tags

    @property
    def is_leveraged(self) -> bool:
        return LEVERAGED in self.tags


class Holding(BaseModel):
    """A position you already own. avg_cost is per share, in the ticker's own currency."""
    model_config = ConfigDict(extra="forbid")
    ticker: str
    shares: float = Field(gt=0)
    avg_cost: float = Field(ge=0)

    @field_validator("ticker")
    @classmethod
    def _normalize(cls, v: str) -> str:
        return normalize(v)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    # Profile
    contribution_cad: float = Field(gt=0)
    risk_level: Literal["conservative", "balanced", "aggressive"] = "balanced"
    horizon_years: int = Field(10, gt=0)

    # Sleeves, as shares of the whole contribution
    etf_share: Range = Range(min=0.70, max=0.85)   # all ETFs, safety included; model picks within
    safety_share: Range = Range(min=0.0, max=0.0)  # risk_level picks within
    short_term_share: float = Field(0.0, ge=0, le=0.5)  # cap for short plays, 0 turns them off

    # Limits
    max_single_stocks: int | None = Field(3, ge=0)  # long term stocks, null = no limit
    max_short_term_picks: int = Field(2, ge=0)
    min_pick_cad: float = Field(10, ge=0)           # smaller picks are dropped
    max_theme_share: float = Field(0.4, gt=0, le=1)  # warn when one theme passes this share of growth money
    fractional_shares: bool = True                  # false = whole shares only, leftover is reallocated
    fx_fee_pct: float = Field(1.5, ge=0, le=10)     # broker fee per currency conversion
    min_stock_price_cad: float = Field(5.0, ge=0)   # stocks below this are dropped as penny stocks

    # Universe
    etf_universe: list[Ticker] = []                 # empty = model may pick any ETF
    stock_watchlist: list[str] = []
    exclude: list[str] = []
    direction: str = ""

    # Your portfolio and past briefs, for reflection
    holdings: list[Holding] = []                    # update by hand; kept private in the secret
    history_runs: int = Field(6, ge=0)              # past briefs to score, 0 turns it off
    earnings: bool = True                           # yfinance earnings data for stocks

    # Cost guard: the run is shrunk, then skipped, if its worst case could pass this
    max_cost_usd: float = Field(1.0, gt=0)

    # Model
    model: str = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high", "max"] = "medium"
    max_tokens: int = Field(8000, gt=0)
    web_search: bool = True
    web_search_tool: str = "web_search_20260318"
    web_search_max_uses: int = Field(10, ge=1)

    @field_validator("etf_universe", mode="before")
    @classmethod
    def _coerce_universe(cls, v):
        return [{"ticker": x} if isinstance(x, str) else x for x in v or []]

    @field_validator("stock_watchlist", "exclude", "holdings", mode="before")
    @classmethod
    def _none_to_list(cls, v):
        return v or []

    @field_validator("stock_watchlist")
    @classmethod
    def _normalize_watchlist(cls, v: list[str]) -> list[str]:
        return [normalize(t) for t in v]

    @model_validator(mode="after")
    def _consistent(self):
        if self.safety_share.max > self.etf_share.max:
            raise ValueError("safety_share.max cannot exceed etf_share.max, safety ETFs count as ETFs")
        if self.safety_share.max + self.short_term_share > 1:
            raise ValueError("safety_share.max + short_term_share cannot exceed 1")
        if (self.safety_share.max > 0 and self.etf_universe
                and not any(t.is_safety for t in self.etf_universe)):
            raise ValueError("safety_share is set but no ETF in etf_universe is tagged safety")
        return self

    def lookup(self, ticker: str) -> Ticker | None:
        ticker = normalize(ticker)
        return next((t for t in self.etf_universe if t.ticker == ticker), None)


def load_config() -> Config:
    raw = os.getenv("CONFIG_YAML")
    if raw:
        return Config.model_validate(yaml.safe_load(raw))
    for name in ("config.yaml", "config.example.yaml"):
        path = ROOT / name
        if path.exists():
            return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    raise FileNotFoundError("No config found. Copy config.example.yaml to config.yaml.")
