"""
The model file (ledger_model.json): beta, factor tilt and industry per stock and fund, plus the market premium. A monthly job
in model/ publishes it to the public repo. The app ships with a copy and downloads a newer one at most once a week.

The download sends nothing about the user: no tickers and no identifier. Any failure keeps the file the app already has.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import requests

from app.paths import app_data_dir

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/OliverF21/Ledger/main/model/data/ledger_model.json"
NAME = "ledger_model.json"
VERSION = 1
CHECK_EVERY_SECONDS = 7 * 24 * 3600
MAX_BYTES = 10_000_000  # the file is about 350 KB


def shipped_path() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)  # set in the desktop build (ledger.spec)
    base = Path(bundle) / "app" if bundle else Path(__file__).resolve().parent.parent
    return base / "data" / NAME


def downloaded_path() -> Path:
    return app_data_dir() / NAME


def _checked_path() -> Path:
    return app_data_dir() / "ledger_model.checked"


def validate(model) -> dict:
    """Return `model` if it has everything the optimizer reads, otherwise raise ValueError."""
    if not isinstance(model, dict) or model.get("version") != VERSION:
        raise ValueError("not a version 1 model file")
    for key in ("premium", "cash"):
        if not isinstance(model.get(key), (int, float)):
            raise ValueError(f"{key} is missing")
    for key in ("stocks", "funds", "same_company"):
        if not isinstance(model.get(key), dict):
            raise ValueError(f"{key} is missing")
    for entry in model["stocks"].values():
        if not {"beta", "tilt", "industry"} <= set(entry):
            raise ValueError("a stock lacks a field")
    for entry in model["funds"].values():
        if not {"beta", "tilt", "holdings", "industries"} <= set(entry):
            raise ValueError("a fund lacks a field")
    date.fromisoformat(model.get("as_of") or "")
    return model


def _read(path: Path) -> dict | None:
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, AttributeError) as e:
        logger.warning("Ignoring model file %s: %s", path, e)
        return None


def load() -> dict | None:
    """The newest valid model file, downloaded or shipped. None only if neither can be read."""
    files = [m for m in (_read(downloaded_path()), _read(shipped_path())) if m]
    return max(files, key=lambda m: m["as_of"]) if files else None


def refresh(force: bool = False) -> bool:
    """Download the published file if a week has passed. True if a new file was saved. Never raises."""
    try:
        checked = _checked_path()
        if not force and checked.exists() and time.time() - checked.stat().st_mtime < CHECK_EVERY_SECONDS:
            return False
        response = requests.get(URL, timeout=15)
        response.raise_for_status()
        if len(response.content) > MAX_BYTES:
            raise ValueError("the file is far too large")
        new = validate(json.loads(response.content))
        current = load()
        checked.touch()
        if current and new["as_of"] < current["as_of"]:
            return False
        handle, temporary = tempfile.mkstemp(dir=downloaded_path().parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(response.content)
            os.replace(temporary, downloaded_path())
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return True
    except Exception as e:  # a page or a start-up must never break over this
        logger.warning("Model file not updated: %s", e)
        return False
