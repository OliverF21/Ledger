from __future__ import annotations

import os
from cryptography.fernet import Fernet

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())

from datetime import datetime  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.models import Account, Base, Holding, Item, Security, User  # noqa: E402
from app.scheduler import market_data_check_job, sync_market_data_job  # noqa: E402


def test_sync_market_data_job_calls_price_sync_and_rate_refresh(monkeypatch):
    import app.services.price_sync_service as price_sync_module
    import app.risk_free_rate as rfr_module

    price_sync_mock = MagicMock(return_value={"tickers_synced": 3, "rows_upserted": 10})
    rate_mock = MagicMock(return_value=5.1)
    monkeypatch.setattr(price_sync_module, "sync_market_prices", price_sync_mock)
    monkeypatch.setattr(rfr_module, "fetch_and_cache_risk_free_rate", rate_mock)

    sync_market_data_job()

    price_sync_mock.assert_called_once()
    rate_mock.assert_called_once()


def test_sync_market_data_job_swallows_exceptions(monkeypatch):
    import app.services.price_sync_service as price_sync_module

    def _raise(db):
        raise RuntimeError("boom")

    monkeypatch.setattr(price_sync_module, "sync_market_prices", _raise)

    sync_market_data_job()  # must not raise


@pytest.fixture
def check(tmp_path, monkeypatch):
    """market_data_check_job on an empty database at a chosen time. Returns run(now, online) -> the syncs that ran."""
    import app.database as database
    import app.risk_free_rate as rfr_module
    import app.scheduler as scheduler_module
    import app.services.model_file_service as model_module
    import app.services.price_sync_service as price_sync_module
    import app.services.sector_sync_service as sector_module

    engine = create_engine(f"sqlite:///{tmp_path / 'check.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(model_module, "refresh", lambda: False)
    monkeypatch.setattr(rfr_module, "fetch_and_cache_risk_free_rate", lambda db: 4.0)

    def run(now, online=True):
        ran = []

        class Clock(datetime):
            @classmethod
            def now(cls):
                return now

        def prices(db):
            ran.append("prices")
            return {"tickers_synced": 1, "tickers_priced": int(online), "rows_upserted": 0}

        def sectors(db):
            ran.append("sectors")
            return {"tickers_synced": 0, "errors": 0}

        monkeypatch.setattr(scheduler_module, "datetime", Clock)
        monkeypatch.setattr(price_sync_module, "sync_market_prices", prices)
        monkeypatch.setattr(sector_module, "sync_sector_classifications", sectors)
        market_data_check_job()
        return ran

    run.db = database.SessionLocal
    return run


def test_a_missed_sync_runs_when_ledger_opens_and_only_once(check):
    both = ["prices", "sectors"]
    assert check(datetime(2026, 3, 2, 9)) == both  # never synced
    assert check(datetime(2026, 3, 2, 9, 15)) == []
    assert check(datetime(2026, 3, 3, 3, 59)) == []  # yesterday's still counts until 04:00
    assert check(datetime(2026, 3, 3, 4, 5)) == both  # open at 04:00: as before
    assert check(datetime(2026, 3, 3, 22)) == []
    assert check(datetime(2026, 3, 6, 1)) == both  # closed for days


def test_offline_leaves_sectors_alone_and_tries_again(check):
    assert check(datetime(2026, 3, 2, 9), online=False) == ["prices"]
    assert check(datetime(2026, 3, 2, 9, 15)) == ["prices", "sectors"]


def test_a_new_holding_gets_its_prices_the_same_day_and_only_once(check):
    assert check(datetime(2026, 3, 2, 9)) == ["prices", "sectors"]
    db = check.db()
    db.add(User(id=1, username="default_user"))
    db.add(Item(id=1, user_id=1, item_id="i", access_token_encrypted="x"))
    db.add(Account(id=1, item_id=1, plaid_account_id="a", name="Brokerage", type="investment"))
    db.add(Security(id=1, plaid_security_id="s", ticker_symbol="UNKNOWN-TO-YAHOO", is_cash_equivalent=False))
    db.add(Holding(account_id=1, security_id=1, quantity=1, institution_value=100))
    db.commit()
    db.close()
    assert check(datetime(2026, 3, 2, 9, 15), online=False) == ["prices"]  # failed, so again
    assert check(datetime(2026, 3, 2, 9, 30)) == ["prices", "sectors"]
    assert check(datetime(2026, 3, 2, 9, 45)) == []  # also when Yahoo has no prices for it


def test_syncing_holdings_moves_the_check_forward(monkeypatch):
    import app.scheduler as scheduler_module

    scheduler_module.check_market_data_soon()  # not running, as in tests and the MCP server: nothing happens
    running = MagicMock(running=True)
    monkeypatch.setattr(scheduler_module, "scheduler", running)
    scheduler_module.check_market_data_soon()
    job, when = running.modify_job.call_args.args[0], running.modify_job.call_args.kwargs["next_run_time"]
    assert job == "sync_market_data" and 0 < (when - datetime.now()).total_seconds() <= 10
