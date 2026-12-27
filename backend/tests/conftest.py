from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Some environments set DATABASE_URL to the literal "DATABASE_URL=sqlite:///...",
# which is not a SQLAlchemy URL and breaks any test that imports app.database.
_raw_db_url = os.environ.get("DATABASE_URL")
if _raw_db_url and _raw_db_url.startswith("DATABASE_URL="):
    os.environ["DATABASE_URL"] = _raw_db_url.split("=", 1)[1]

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_market_data_at_startup(monkeypatch):
    """A test that starts the whole app does not download prices."""
    import app.scheduler

    monkeypatch.setattr(app.scheduler, "market_data_check_job", lambda: None)


@pytest.fixture(autouse=True)
def _no_model_download(monkeypatch, tmp_path_factory):
    """No test downloads the model file or reads or writes the real app's copy."""
    from app.services import model_file_service

    folder = tmp_path_factory.mktemp("model-file")
    monkeypatch.setattr(model_file_service, "URL", "http://127.0.0.1:9/nothing")
    monkeypatch.setattr(model_file_service, "app_data_dir", lambda: folder)
