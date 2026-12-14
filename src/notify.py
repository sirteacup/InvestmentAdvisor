"""Telegram delivery. Plain text, split under the 4096 character limit."""

import os

import requests

LIMIT = 4000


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
    for part in _chunks(text):
        r = requests.post(url, json={"chat_id": chat_id, "text": part}, timeout=30)
        r.raise_for_status()
