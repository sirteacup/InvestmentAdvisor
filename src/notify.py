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


def _blocks(text: str) -> list[str]:
    """Units that must stay in one message: a pick with its indented lines, or a line.
    Telegram strips leading spaces from a message, so a split must never land
    before an indented line."""
    blocks: list[str] = []
    for line in text.splitlines(keepends=True):
        if blocks and line.startswith(" ") and line.strip():
            blocks[-1] += line
        else:
            blocks.append(line)
    return blocks


def _chunks(text: str) -> list[str]:
    parts, buf = [], ""
    for block in _blocks(text):
        if buf and len(buf) + len(block) > LIMIT:
            parts.append(buf)
            buf = ""
        while len(block) > LIMIT:      # a single huge block: hard split
            parts.append(block[:LIMIT])
            block = block[LIMIT:]
        buf += block
    if buf:
        parts.append(buf)
    return parts


def send_telegram(text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for part in [to_html(c) for c in _chunks(text)]:
        r = requests.post(url, json={"chat_id": chat_id, "text": part, "parse_mode": "HTML",
                                     "link_preview_options": {"is_disabled": True}}, timeout=30)
        r.raise_for_status()
