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

Roughly $1 to $3 USD per month in Claude API usage. Everything else is free.

## Known limits

yfinance is unofficial and Yahoo can rate limit it without notice. Swap `data.py` for a keyed API if it breaks.
