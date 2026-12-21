# InvestingAdvisor

A small agent that sends a TFSA investment brief to Telegram twice a month. It fetches market data with yfinance, asks Claude to research ETFs and individual stocks, and computes the dollar split in plain Python.

> Research tool only. Not financial advice.

## How it works

1. `config.py` loads and validates your settings. Typos and impossible ranges fail fast.
2. `data.py` pulls a one year snapshot for each ticker, with retries and a daily cache.
3. `research.py` builds a prompt from your config. Claude searches the web and returns picks, horizons and relative weights as JSON.
4. `main.py` checks every pick against yfinance and drops tickers that don't exist.
5. `rules.py` enforces the config on the picks and sorts them into sleeves.
6. `allocate.py` turns your contribution into dollar amounts. The model never does the math.
7. `notify.py` sends the brief to Telegram.

## Config

Each contribution is split into four sleeves.

| Sleeve | Sized by | Holds |
| --- | --- | --- |
| Safety | `safety_share` | ETFs tagged `safety`, or marked safety by the model when `etf_universe` is empty |
| Short term | `short_term_share` (0 turns it off) | Picks with an exit and stop level, plus all `leveraged` ETFs |
| Long ETFs | `etf_share` minus safety | Other ETFs |
| Long stocks | Whatever is left | Individual stocks |

A sleeve with no picks passes its money to another sleeve, and the brief says so. Picks under `min_pick_cad` are dropped. See `config.example.yaml` for every field.

## Reflection and earnings

- `holdings` in the config lists what you own. The brief shows value, gain and weights, and Claude reflects on concentration and what to add to.
- Each GitHub run commits `history/YYYY-MM-DD.json` with only the date, ticker, sleeve and price of each pick. Later runs score those picks in PAST PICKS once they are at least 14 days old. Dry runs save to `history/dry/`, which is not committed.
- Stocks get yfinance earnings data (next date, EPS against estimate), and Claude searches the latest earnings call for each stock it picks.

## Data checks

- Every figure Claude writes must name its currency and listing. Prices in the brief come from yfinance in the ticker's own currency.
- Picks whose last trade is over 7 days old are dropped.
- A stock is marked UNVERIFIED when Claude could not confirm the latest quarter, and CHECK when Claude names a quarter but Yahoo earnings data is missing or over 120 days old (Yahoo is often behind for TSX stocks).
- NOTES warns when one theme passes `max_theme_share` (default 40%) of the non safety money. It warns only, it does not change amounts.
- USD and other listings are converted to CAD at the live rate plus `fx_fee_pct`.
- With `fractional_shares: true`, picks show fractional and whole share counts, and NOTES says how much stays unspent if only whole shares can be bought. With `false`, code buys whole shares only. Safety is rounded first and never ends below its target (it can go over by part of one share). Picks that cannot afford one share are dropped, and the leftover buys more shares of the other growth picks.
- Stocks under `min_stock_price_cad` (default 5) are dropped as penny stocks.
- Earnings quarters include the price move from the close before the report to the close after it.
- Picks are rounded to whole dollars.
- Telegram tickers are sent as code, so `XEC.TO` is not turned into a link, and long briefs are split between picks.

## Cost guard

Before calling Claude, the run counts its prompt tokens and estimates the worst case cost. If that is over `max_cost_usd` (default $1), it trims the market data, then uses fewer searches, then skips the run and says so on Telegram. Each brief ends with the actual cost.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy config.example.yaml config.yaml
copy .env.example .env          # fill in your keys
python -m src.main --dry-run    # prints instead of sending
pytest
```

## GitHub Actions

Add these repository secrets under Settings, Secrets and variables, Actions.

| Secret | Value |
| --- | --- |
| `ANTHROPIC_API_KEY` | From console.anthropic.com |
| `TELEGRAM_BOT_TOKEN` | From @BotFather |
| `TELEGRAM_CHAT_ID` | Your numeric chat ID |
| `CONFIG_YAML` | Full contents of your `config.yaml` |

The workflow runs on the 1st and 15th at 9:00 Toronto time. Use **Run workflow** in the Actions tab to trigger it manually. GitHub pauses schedules on repos with no activity for 60 days.

## Cost

About $0.15 to $0.50 USD per run in Claude API usage, so under $1.50 a month at two runs. Everything else is free.

## Known limits

yfinance is unofficial and Yahoo can rate limit it without notice. Swap `data.py` for a keyed API if it breaks.
