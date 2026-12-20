"""Telegram delivery as HTML, split under the 4096 character limit.

Tickers like XEC.TO are wrapped in <code> so Telegram does not turn them into links
to .to (Tonga) web domains.
"""

import html
import os
import re

import requests

LIMIT = 4000
TICKER = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9-]*\.(?:TO|V|NE|CN|to|v|ne|cn)\b")


def to_html(text: str) -> str:
    return TICKER.sub(lambda m: f"<code>{m.group(0)}</code>", html.escape(text, quote=False))


def _chunks(text: str) -> list[str]:
    parts, buf = [], ""
    for line in text.splitlines(keepends=True):
        if len(buf) + len(line) > LIMIT:
            parts.append(buf)
            buf = ""
        buf += line
    if buf:
        parts.append(buf)
    return parts


def send_telegram(text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for part in _chunks(to_html(text)):
        r = requests.post(url, json={"chat_id": chat_id, "text": part, "parse_mode": "HTML",
                                     "link_preview_options": {"is_disabled": True}}, timeout=30)
        r.raise_for_status()
