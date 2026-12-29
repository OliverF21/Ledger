"""
The model file (ledger_model.json): beta, factor tilt and industry per stock and fund, plus the market premium. A monthly job
in model/ publishes it to the public repo. The app ships with a copy and downloads a newer one at most once a week.

The download sends nothing about the user: no tickers and no identifier. Any failure keeps the file the app already has.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

import requests

from app.paths import app_data_dir

logger = logging.getLogger(__name__)

URL = "https://raw.githubusercontent.com/OliverF21/Ledger/main/model/data/ledger_model.json"
NAME = "ledger_model.json"
VERSION = 1
CHECK_EVERY_SECONDS = 7 * 24 * 3600
MAX_BYTES = 10_000_000  # the file is about 350 KB
# Wide on purpose: they stop a broken file, not an unusual month. One value outside refuses the whole file
PREMIUM, CASH = (0.0, 0.2), (-0.05, 0.3)  # a year
BETA, TILT = (-10, 10), (-2, 2)
SHARE, SHARES = (-1.5, 1.5), 1.5  # of a fund: one holding or industry, and all of them together


def shipped_path() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)  # set in the desktop build (ledger.spec)
    base = Path(bundle) / "app" if bundle else Path(__file__).resolve().parent.parent
    return base / "data" / NAME


def downloaded_path() -> Path:
    return app_data_dir() / NAME


def _checked_path() -> Path:
    return app_data_dir() / "ledger_model.checked"


def _check_number(value, limits: tuple[float, float], name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} is not a number")
    if not limits[0] <= value <= limits[1]:
        raise ValueError(f"{name} is {value}, which cannot be right")


def _check_scores(entry, name: str) -> None:
    for key, limits in (("beta", BETA), ("tilt", TILT)):
        if entry[key] is not None:  # None: the model has no score for it
            _check_number(entry[key], limits, f"{key} of {name}")


def validate(model) -> dict:
    """Return `model` if it has everything the optimizer reads, with believable values, otherwise raise ValueError."""
    if not isinstance(model, dict) or model.get("version") != VERSION:
        raise ValueError("not a version 1 model file")
    _check_number(model.get("premium"), PREMIUM, "premium")
    _check_number(model.get("cash"), CASH, "cash")
    for key in ("stocks", "funds", "same_company"):
        if not isinstance(model.get(key), dict):
            raise ValueError(f"{key} is missing")
    if not all(isinstance(name, str) for name in model["same_company"].values()):
        raise ValueError("same_company is not a list of names")
    for ticker, entry in model["stocks"].items():
        if not {"beta", "tilt", "industry"} <= set(entry):
            raise ValueError("a stock lacks a field")
        _check_scores(entry, ticker)
        if not isinstance(entry["industry"], (str, type(None))):
            raise ValueError(f"industry of {ticker} is not a name")
    for ticker, entry in model["funds"].items():
        if not {"beta", "tilt", "holdings", "industries"} <= set(entry):
            raise ValueError("a fund lacks a field")
        _check_scores(entry, ticker)
        for key in ("holdings", "industries"):
            if not isinstance(entry[key], dict):
                raise ValueError(f"{key} of {ticker} are missing")
            for name, share in entry[key].items():
                _check_number(share, SHARE, f"{name} in {ticker}")
            _check_number(sum(entry[key].values()), (-SHARES, SHARES), f"the sum of {key} of {ticker}")
    date.fromisoformat(model.get("as_of") or "")
    return model


def _from_the_future(model: dict) -> bool:
    """Such a file would look newer than every correct one after it. One day is allowed for time zones. Only for downloads:
    on a computer whose clock is behind, the shipped file must still work."""
    return date.fromisoformat(model["as_of"]) > date.today() + timedelta(days=1)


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
    downloaded = _read(downloaded_path())
    if downloaded and _from_the_future(downloaded):
        downloaded = None
    files = [m for m in (downloaded, _read(shipped_path())) if m]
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
        if _from_the_future(new):
            raise ValueError(f"the file is dated {new['as_of']}")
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
