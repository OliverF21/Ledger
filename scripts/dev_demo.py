"""
Run the whole app on a made-up portfolio, to work on the Investments page with real calculations:

    python scripts/dev_demo.py        (with the backend's Python environment active)

It never opens your own Ledger data: the databases are new, in a temporary folder that is deleted when you stop it, and
Plaid and email keys are left out. Prices are real, so it needs an internet connection (Yahoo). `npm run dev:demo` is the
version without a backend, where the numbers are fixed.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = 8010

# (ticker, name, type, dollars bought, days ago, sold days ago)
TRADES = [
    ("VOO", "Vanguard S&P 500 ETF", "etf", 22_000, 420, None),
    ("AAPL", "Apple", "equity", 4_500, 419, None),
    ("NVDA", "NVIDIA", "equity", 4_000, 419, None),
    ("MSFT", "Microsoft", "equity", 4_000, 400, None),
    ("NFLX", "Netflix", "equity", 4_000, 419, 100),  # split 10-for-1 in November 2025 and sold later
    ("JPM", "JPMorgan Chase", "equity", 2_500, 300, None),
    ("XOM", "Exxon Mobil", "equity", 2_000, 300, None),
    ("KO", "Coca-Cola", "equity", 2_000, 200, None),
    ("DIS", "Walt Disney", "equity", 1_500, 200, None),
    ("JNJ", "Johnson & Johnson", "equity", 2_000, 90, None),
    ("COST", "Costco", "equity", 1_500, 90, None),
    ("AMD", "AMD", "equity", 1_000, 60, None),
]
DEPOSITS = {421: 41_500, 301: 5_000, 201: 4_000, 91: 1_500}  # {days ago: dollars}


def use_a_new_database(folder: Path) -> None:
    """Before anything of the app is imported: it reads these once, and backend/.env does not replace what is set here."""
    from cryptography.fernet import Fernet

    os.environ.update({
        "LEDGER_APPDATA": str(folder), "ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "DATABASE_URL": f"sqlite:///{(folder / 'ledger.db').as_posix()}",
        "BUDGETS_DATABASE_URL": f"sqlite:///{(folder / 'budgets.db').as_posix()}",
        "LEDGER_USE_APPDATA": "", "LEDGER_DESKTOP": "", "PLAID_CLIENT_ID": "", "PLAID_SANDBOX_SECRET": "",
        "PLAID_PROD_SECRET": "", "PLAID_ENV": "sandbox", "RESEND_API_KEY": "", "ALERT_WEBHOOK_URL": "", "ALCHEMY_API_KEY": "",
        "PORT": str(PORT),
    })
    os.chdir(ROOT / "backend")
    sys.path.insert(0, str(ROOT / "backend"))


def fill(folder: Path) -> None:
    from app import app_config
    from app.database import SessionLocal, engine, init_db
    from app.models import Account, BalanceSnapshot, Holding, InvestmentTransaction, Item, MarketPrice, Security, User
    from app.services.price_sync_service import sync_market_prices

    if folder.name not in str(engine.url):
        sys.exit(f"Stopped: this would have used {engine.url} instead of the temporary database.")
    init_db()
    db = SessionLocal()
    today = date.today()
    db.add(User(id=1, username="default_user", local_only=True))
    db.add(Item(id=1, user_id=1, item_id="demo", institution_name="Example Brokerage", access_token_encrypted=""))
    account = Account(id=1, item_id=1, plaid_account_id="demo", name="Example account", type="investment", subtype="brokerage")
    db.add(account)
    app_config.set(db, app_config.WIZARD_DONE, "1")
    app_config.set(db, app_config.SYNC_FREQUENCY_HOURS, "0")  # there is no bank to sync with
    securities = {t[0]: Security(plaid_security_id=t[0], ticker_symbol=t[0], name=t[1], type=t[2], is_cash_equivalent=False) for t in TRADES}
    db.add_all(securities.values())
    db.flush()

    def record(kind, days_ago, amount, security=None, quantity=0.0, price=None):
        row = InvestmentTransaction(
            account_id=1, plaid_investment_transaction_id=f"{kind}-{days_ago}-{security.ticker_symbol if security else ''}",
            security_id=security.id if security else None, name=kind.capitalize(), type="cash" if kind == "deposit" else kind,
            subtype=kind, amount=amount, quantity=quantity, price=price, date=today - timedelta(days=days_ago),
        )
        db.add(row)
        return row

    rows = [(t, record("buy", t[4], 0, securities[t[0]]), t[5] and record("sell", t[5], 0, securities[t[0]])) for t in TRADES]
    db.commit()
    print("Downloading prices...")
    if not sync_market_prices(db)["tickers_priced"]:
        sys.exit("Yahoo could not be reached, so there are no prices. Check your connection and try again.")

    def price(ticker, days_ago):
        row = (
            db.query(MarketPrice)
            .filter(MarketPrice.ticker == ticker, MarketPrice.price_date <= today - timedelta(days=days_ago))
            .order_by(MarketPrice.price_date.desc()).first()
        )
        return float(row.actual_close), float(row.split_factor)

    cash = 0.0
    for days_ago, dollars in DEPOSITS.items():
        record("deposit", days_ago, -dollars)
        cash += dollars
    for (ticker, _, _, dollars, bought, sold), buy, sell in rows:
        close, factor = price(ticker, bought)
        shares = dollars / close  # today's shares; the trade itself was in the shares of that day
        buy.amount, buy.quantity, buy.price = dollars, shares / factor, close * factor
        cash -= dollars
        close, factor = price(ticker, sold or 0)
        if sold:
            sell.amount, sell.quantity, sell.price = -shares * close, -shares / factor, close * factor
            cash += shares * close
        else:
            db.add(Holding(account_id=1, security_id=securities[ticker].id, quantity=shares, institution_price=close,
                           institution_value=shares * close, cost_basis=dollars, iso_currency_code="USD"))
    db.flush()
    account.current_balance = cash + sum(float(h.institution_value) for h in db.query(Holding))
    db.add(BalanceSnapshot(account_id=1, balance=account.current_balance, snapshot_date=today))
    db.commit()
    db.close()
    engine.dispose()


def main() -> None:
    node, vite_js = shutil.which("node"), ROOT / "frontend" / "node_modules" / "vite" / "bin" / "vite.js"
    if not node or not vite_js.exists():
        sys.exit("First run `npm install` in the frontend folder.")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # so that the clean-up below also runs then
    folder = Path(tempfile.mkdtemp(prefix="ledger-demo-"))
    vite = None
    try:
        use_a_new_database(folder)
        fill(folder)
        import uvicorn

        env = {**os.environ, "VITE_API_BASE_URL": f"http://127.0.0.1:{PORT}", "VITE_MOCK_API": ""}
        vite = subprocess.Popen([node, str(vite_js)], cwd=ROOT / "frontend", env=env)
        print("Open the Local address below, then Investments. Ctrl+C stops it.")
        uvicorn.run("main:app", host="127.0.0.1", port=PORT, log_level="warning")
    finally:
        if vite:
            vite.terminate()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except ImportError as error:
        sys.exit(f"{error}. Activate the backend's environment and run `pip install -r backend/requirements.txt`.")
