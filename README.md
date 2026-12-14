# InvestingAdvisor

A small agent that sends a TFSA investment brief to Telegram twice a month. It fetches market data with yfinance, asks Claude to research ETFs and individual stocks, and computes the dollar split in plain Python.

> Research tool only. Not financial advice.

## How it works

1. `data.py` pulls a one year snapshot for each ticker, with retries and a daily cache.
2. `research.py` sends the snapshot and your profile to Claude, which returns picks and relative weights as JSON.
3. `allocate.py` turns your contribution into dollar amounts. The model never does the math.
4. `notify.py` sends the brief to Telegram.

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
