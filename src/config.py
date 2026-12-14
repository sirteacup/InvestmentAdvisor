"""Loads settings from the CONFIG_YAML env var, config.yaml, or config.example.yaml."""

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    raw = os.getenv("CONFIG_YAML")
    if raw:
        return yaml.safe_load(raw)
    for name in ("config.yaml", "config.example.yaml"):
        path = ROOT / name
        if path.exists():
            return yaml.safe_load(path.read_text(encoding="utf-8"))
    raise FileNotFoundError("No config found. Copy config.example.yaml to config.yaml.")
