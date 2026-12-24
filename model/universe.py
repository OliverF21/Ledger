"""Russell 3000 universe, proxied by the iShares IWV ETF holdings file. Refresh ~twice a year."""
import io

import pandas as pd
import requests
from edgar import get_company_tickers
from sqlalchemy import delete, func, select

import fq  # noqa: F401  (sets the SEC identity edgartools needs)
from cache import UniverseMember, _write_lock

# If this stops working, open the IWV product page and copy the "Download Holdings CSV" link.
IWV_URL = "https://www.ishares.com/us/products/239714/ishares-russell-3000-etf/latest-holdings.csv"
BAD_EXCHANGES = ("NO MARKET (E.G. UNLISTED)", "Non-Nms Quotation Service (Nnqs)")
# CIKs left out of every panel. Each needs a reason a reader can verify.
EXCLUDE = {
    1720592: "RPAY: 10-Qs since 2023-05 tag share counts with scale=3 (88.6B instead of 88.6M); no plain cover-page "
             "count to repair from, and panel_history's centered windows spread the error back to 2019",
}


def fetch_iwv_holdings():
    """Download + clean IWV holdings: listed common stocks only, tickers in EDGAR/yfinance form ("BRK B" -> "BRK-B"),
    one row per company (CIK), keeping the share class with the larger weight (GOOGL over GOOG).
    Returns columns: ticker, cik, name, sector, industry, weight, snapshot_date."""
    r = requests.get(IWV_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    r.raise_for_status()
    text = r.text
    header = text.splitlines()
    asof = next(l for l in header if l.startswith("Fund Holdings as of")).split(",", 1)[1].strip().strip('"')
    start = next(i for i, l in enumerate(header) if l.startswith("Ticker,"))
    raw = pd.read_csv(io.StringIO(text), skiprows=start, thousands=",")

    df = raw[(raw["Asset Class"] == "Equity") & ~raw["Exchange"].isin(BAD_EXCHANGES)].copy()
    df = df[df["Ticker"].astype(str).str.fullmatch(r"[A-Z]{1,5}( [A-Z])?")]
    df["ticker"] = df["Ticker"].str.replace(" ", "-")

    ciks = get_company_tickers()[["ticker", "cik"]].drop_duplicates("ticker")
    df = df.merge(ciks, on="ticker", how="left")
    missing = df["cik"].isna().sum()
    if missing:
        print(f"  universe: {missing} holdings have no EDGAR CIK, dropped: {df.loc[df.cik.isna(), 'ticker'].tolist()[:20]}")
    df = df.dropna(subset=["cik"])
    df = df.sort_values("Weight (%)", ascending=False).drop_duplicates("cik")

    return pd.DataFrame({
        "ticker": df["ticker"], "cik": df["cik"].astype(int), "name": df["Name"], "sector": df["Sector"],
        "industry": None,  # IWV's file has no industry field; add a yfinance backfill only if it's needed
        "weight": df["Weight (%)"], "snapshot_date": pd.Timestamp(asof),
    }).reset_index(drop=True)


def refresh_universe(engine):
    """Store a new membership snapshot (replacing any snapshot with the same holdings date)."""
    df = fetch_iwv_holdings()
    snap = df["snapshot_date"].iloc[0]
    with _write_lock, engine.begin() as conn:
        conn.execute(delete(UniverseMember).where(UniverseMember.snapshot_date == snap.to_pydatetime()))
        df.to_sql("universe_membership", conn, if_exists="append", index=False)
    print(f"  universe: {len(df)} stocks, snapshot {snap.date()}")
    return df


def get_universe(engine, asof=None, with_info=False):
    """Tickers in the most recent snapshot at/before asof (latest if None), minus EXCLUDE. with_info=True returns the
    full DataFrame."""
    with engine.connect() as conn:
        q = select(func.max(UniverseMember.snapshot_date))
        if asof is not None:
            q = q.where(UniverseMember.snapshot_date <= pd.Timestamp(asof).to_pydatetime())
        snap = conn.execute(q).scalar()
    if snap is None:
        raise ValueError(f"No universe snapshot at/before {asof}; run refresh_universe(engine) first.")
    df = pd.read_sql(select(UniverseMember).where(UniverseMember.snapshot_date == snap), engine)
    df = df[~df.cik.isin(EXCLUDE)].drop(columns="id").sort_values("weight", ascending=False, ignore_index=True)
    return df if with_info else df["ticker"].tolist()


def get_members(engine):
    """Every company in any stored snapshot (minus EXCLUDE), one row per CIK with its newest snapshot's details, plus
    last_seen (date of that snapshot) and current (True if it is in the latest one). Companies that left the index stay
    here, so the panel keeps their history."""
    df = pd.read_sql(select(UniverseMember), engine).drop(columns="id")
    if df.empty:
        raise ValueError("No universe snapshot stored; run refresh_universe(engine) first.")
    return members_of(df)


def members_of(snapshots):
    """get_members for snapshots already in a frame (monthly.py reads them from data/universe/)."""
    df = snapshots[~snapshots.cik.isin(EXCLUDE)].sort_values("snapshot_date", kind="stable")
    df = df.drop_duplicates("cik", keep="last").rename(columns={"snapshot_date": "last_seen"})
    df["current"] = df.last_seen == df.last_seen.max()
    return df.sort_values(["current", "weight"], ascending=False, ignore_index=True)


def to_refresh(members, days=100):
    """Members whose data is still worth fetching: the current ones, plus those that left in the last `days` (their
    last month in the panel needs the next month's price). Later on, an old ticker may belong to another company.
    A ticker already used by a current member is skipped for the same reason."""
    recent = members.last_seen >= members.last_seen.max() - pd.Timedelta(days=days)
    reused = ~members.current & members.ticker.isin(members.ticker[members.current])
    out = members[(members.current | recent) & ~reused]
    return out.drop_duplicates("ticker").reset_index(drop=True)  # current members sort first
