"""SQLite cache for EDGAR facts (and the universe table), so a monthly scan doesn't re-hit SEC."""
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
from sqlalchemy import Column, DateTime, Float, Integer, String, create_engine, delete, event, select
from sqlalchemy.orm import declarative_base

import fq
import scale

DB_PATH = "edgar_cache.db"
CUTOFF = pd.Timestamp("2009-01-01")  # facts whose period ended before this are not stored (XBRL starts 2009)
FACT_COLS = ["tag", "start", "end", "value", "form", "filed", "days"]
PIT_FORMS = ["10-K", "10-Q", "10-K/A", "10-Q/A"]  # the only forms fq.pit() reads

Base = declarative_base()


class Fact(Base):
    """One row per distinct (tag, start, end, value): the earliest filing that reported it. Later filings repeating the
    same value as comparatives add nothing for fq.pit(). A restated value is a new row."""
    __tablename__ = "facts"
    id = Column(Integer, primary_key=True)
    cik = Column(Integer, index=True, nullable=False)  # tickers change and get reused; the CIK doesn't
    tag = Column(String)
    start = Column(DateTime)
    end = Column(DateTime)
    value = Column(Float)
    form = Column(String)
    filed = Column(DateTime)
    days = Column(Float)


class FetchLog(Base):
    """Last fetch per CIK. Kept separately so a company whose fetch returned nothing still counts as fresh."""
    __tablename__ = "fetch_log"
    cik = Column(Integer, primary_key=True)
    fetched_at = Column(DateTime)
    n_rows = Column(Integer)


class UniverseMember(Base):
    __tablename__ = "universe_membership"
    id = Column(Integer, primary_key=True)
    ticker = Column(String, index=True, nullable=False)
    cik = Column(Integer)
    name = Column(String)
    sector = Column(String)
    industry = Column(String)
    weight = Column(Float)
    snapshot_date = Column(DateTime, index=True)


# SQLite allows one writer at a time; serialize writes from the thread pool.
_write_lock = threading.Lock()


def get_engine(path=DB_PATH):
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 60, "check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _wal(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")

    Base.metadata.create_all(engine)
    return engine


def cik_for(engine, key):
    """CIK for a CIK (int) or a ticker (str, looked up in universe_membership, newest snapshot wins)."""
    if not isinstance(key, str):
        return int(key)
    q = (select(UniverseMember.cik).where(UniverseMember.ticker == key)
         .order_by(UniverseMember.snapshot_date.desc()).limit(1))
    with engine.connect() as conn:
        cik = conn.execute(q).scalar()
    if cik is None:
        raise KeyError(f"{key}: not in universe_membership, pass its CIK instead")
    return int(cik)


def _read_facts(engine, cik):
    q = select(*[getattr(Fact, c) for c in FACT_COLS]).where(Fact.cik == cik).order_by(Fact.id)
    df = pd.read_sql(q, engine, parse_dates=["start", "end", "filed"])
    df["value"] = df["value"].astype(float)
    return scale.fix_scale(df)  # the SQLite rows stay raw; every consumer sees one unit scale


def _write_facts(engine, cik, df):
    """Store the trimmed facts and return exactly what was stored, so a fresh fetch and a cache hit give the same frame."""
    now = pd.Timestamp.now()
    out = df.reindex(columns=FACT_COLS).copy()
    out = out[(out["end"] >= CUTOFF) & out["form"].isin(PIT_FORMS)]  # older facts only matter for a deep backtest
    # Drop a row only if it repeats the value of the previous filing of the same (tag, start, end): a value restated
    # A -> B -> A keeps its last A, so fq.pit() ends on A (dropping every repeat would leave B as the latest).
    out = out.sort_values("filed", kind="stable")
    key = ["tag", "start", "end"]
    prev = out.groupby(key, dropna=False)["value"].shift(1)
    out = out[~(out["value"] == prev)].reset_index(drop=True)
    with _write_lock, engine.begin() as conn:
        conn.execute(delete(Fact).where(Fact.cik == cik))
        conn.execute(delete(FetchLog).where(FetchLog.cik == cik))
        if len(out):
            out.assign(cik=cik).to_sql("facts", conn, if_exists="append", index=False)
        conn.execute(FetchLog.__table__.insert().values(cik=cik, fetched_at=now.to_pydatetime(), n_rows=len(out)))
    return scale.fix_scale(out)


def _last_fetch(engine, cik):
    with engine.connect() as conn:
        return conn.execute(select(FetchLog.fetched_at).where(FetchLog.cik == cik)).scalar()


def get_facts(engine, key, max_age_days=30, force=False):
    """Facts for one company (CIK or ticker): from SQLite if fetched within max_age_days, else from EDGAR (then cached)."""
    cik = cik_for(engine, key)
    last = _last_fetch(engine, cik)
    if not force and last is not None and pd.Timestamp.now() - pd.Timestamp(last) < pd.Timedelta(days=max_age_days):
        return _read_facts(engine, cik)
    return _write_facts(engine, cik, fq.load_full(cik))


def refresh_many(engine, keys, max_workers=8, max_age_days=30):
    """Fetch/cache many companies (CIKs or tickers) in threads (edgartools' rate limiter is shared across threads,
    not processes). Returns a status table; one bad company never stops the run."""
    def one(k):
        try:
            return dict(ticker=k, ok=True, error=None, n_rows=len(get_facts(engine, k, max_age_days)))
        except Exception as e:
            return dict(ticker=k, ok=False, error=f"{type(e).__name__}: {e}"[:300], n_rows=0)

    rows = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = [ex.submit(one, k) for k in keys]
        for i, fut in enumerate(as_completed(futures), 1):
            rows.append(fut.result())
            if i % 100 == 0:
                print(f"  facts: {i}/{len(keys)}")
    return pd.DataFrame(rows).sort_values("ticker", ignore_index=True)
