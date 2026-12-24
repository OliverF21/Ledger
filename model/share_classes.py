"""Share counts of companies with several share classes (Visa, Berkshire, Tyson, Constellation ...).

The EDGAR facts feed leaves out numbers that are split by share class, so these companies have no share count and no market
cap. Their filings do list every class on the cover page. This module adds the classes up, one row per filing, and keeps
the result in data/share_classes.csv (committed, so each filing is downloaded once).

panel_history.merge calls fill(): a cover-page count is used only where the feed has none, and only from its filing date on.
Classes are added one for one, which is right for most of them. Berkshire is not: see CONVERT. A count that does not fit
the company's price and assets is still blanked afterwards by panel_history.fix_share_scale.
Needs SEC_CONTACT to download; without it the stored file is used as it is.
"""
import html
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

PATH = Path("data/share_classes.csv")
MAX_AGE = pd.Timedelta(days=365)     # like fq.MAX_STALE_DAYS, counted from the filing date
LOOK_BACK = pd.Timedelta(days=140)   # a gap needs the filings of the months before it, not the whole past
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}
CONVERT = {1067983: {"class a": 1500}}  # Berkshire: one A share is worth 1,500 B shares, and the panel's price is B's
LISTING = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={}&type=10-&dateb=&owner=include"
           "&count=100&start={}&output=atom")
COVER = "https://www.sec.gov/Archives/edgar/data/{}/{}/R1.htm"

_lock, _next = threading.Lock(), [0.0]


def _get(url):
    """One request, at most 8 a second over all threads (the SEC allows 10). None if the page does not exist."""
    for attempt in range(4):
        with _lock:
            wait = _next[0] - time.monotonic()
            _next[0] = max(_next[0], time.monotonic()) + 0.125
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get(url, headers={"User-Agent": os.environ["SEC_CONTACT"]}, timeout=30)
        except requests.RequestException:
            r = None
        if r is not None and r.status_code == 404:
            return None
        if r is not None and r.ok:
            return r.text
        time.sleep(2 ** attempt)
    raise OSError(f"no answer from {url}")


def filings(cik):
    """[(accession number, filing date)] of a company's annual and quarterly reports since 2009."""
    out = []
    for start in range(0, 400, 100):
        page = _get(LISTING.format(cik, start)) or ""
        found = re.findall(r"<accession-number>([\d-]+)<.*?<filing-date>([\d-]+)<.*?<filing-type>([^<]+)<", page, re.S)
        out += [(a, pd.Timestamp(d)) for a, d, form in found if form in FORMS]
        if len(found) < 100 or found[-1][1] < "2009":
            break
    return [x for x in out if x[1] >= pd.Timestamp("2009-01-01")]


def _cells(row):
    return [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]


def _number(text):
    return float(text.replace(",", "")) if re.fullmatch(r"[\d,]+(\.\d+)?", text) else None


def cover_shares(page, cik=None):
    """(total shares, number of classes) on a filing's cover page, (NaN, 0) if it lists none. Two layouts exist: one row
    per class under the class's name, or one row with a column per class."""
    page = page.split('class="authRefData"')[0]  # what follows is the definitions
    head = re.search(r"shares in (thousands|millions)", page[:5000], re.I)
    unit = {"thousands": 1e3, "millions": 1e6}[head.group(1).lower()] if head else 1
    rows = [_cells(r) for r in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)]
    counts, title, titles = [], "", []
    for r in rows:
        if not r:
            continue
        if r[0].startswith("Entity Common Stock") and "Outstanding" in r[0]:
            values = [_number(c) for c in r[1:]]
            many = sum(v is not None for v in values) > 1
            for i, v in enumerate(values):
                if v is not None:
                    # with a column per class, the column titles are the last header cells
                    counts.append((titles[i - len(values)] if many and len(titles) >= len(values) else title, v))
        elif len(r) > 1 and not any(r[1:]) and "[" not in r[0].replace("[Member]", ""):  # not "... [Line Items]"
            title = r[0]
        elif not counts and any("Member]" in c for c in r):
            titles = r
    total = 0.0
    for name, v in counts:
        rates = CONVERT.get(cik, {})
        total += v * next((x for k, x in rates.items() if k in name.lower()), 1)
    values = [v for _, v in counts]
    if len(values) > 2 and max(values) == sum(values) - max(values):  # a total next to its parts
        total = max(values)
    return (total * unit, len(values)) if total > 0 else (np.nan, 0)


def load():
    if not PATH.exists():
        return pd.DataFrame({"cik": pd.Series(dtype=int), "accession": pd.Series(dtype=str),
                             "filed": pd.Series(dtype="datetime64[ns]"), "shares": pd.Series(dtype=float),
                             "classes": pd.Series(dtype=int)})
    return pd.read_csv(PATH, parse_dates=["filed"])


def update(history):
    """Download the covers of the filings that matter for the months without a share count. history: cik, date, shares,
    assets (companies without assets file no 10-K, e.g. foreign ones, and are skipped)."""
    have = load()
    if not os.environ.get("SEC_CONTACT"):
        print(f"  SEC_CONTACT is not set: using the {len(have)} stored cover pages")
        return have
    gaps = history[history.shares.isna() & history.assets.notna()].groupby("cik").date.apply(list)
    known = set(have.accession)

    def wanted(cik):
        dates = pd.DatetimeIndex(gaps[cik])
        return [(cik, a, filed) for a, filed in filings(cik) if a not in known
                and ((dates >= filed) & (dates <= filed + LOOK_BACK)).any()]

    def one(job):
        cik, accession, filed = job
        page = _get(COVER.format(cik, accession.replace("-", "")))
        shares, n = cover_shares(page, cik) if page else (np.nan, 0)
        return {"cik": cik, "accession": accession, "filed": filed, "shares": shares, "classes": n}

    def attempt(f, x):
        try:
            return f(x)
        except OSError as e:  # one company less; the next run tries again
            print(f"  {e}")

    with ThreadPoolExecutor(8) as pool:
        jobs = [j for js in pool.map(lambda c: attempt(wanted, c), gaps.index) for j in js or []]
        rows = [r for r in pool.map(lambda j: attempt(one, j), jobs) if r]
    print(f"  share classes: {len(gaps)} companies with gaps, {len(rows)} new cover pages")
    if rows:
        have = pd.concat([have, pd.DataFrame(rows)], ignore_index=True).sort_values(["cik", "filed", "accession"])
        PATH.parent.mkdir(exist_ok=True)
        have.to_csv(PATH, index=False)
    return have


def fill(df, covers):
    """Use the newest cover-page count filed by each month-end (MAX_AGE at most) where df has no shares. Returns (df,
    filled rows as a boolean Series)."""
    c = covers.dropna(subset=["shares"])[["cik", "filed", "shares"]].sort_values("filed")
    c = c.astype({"cik": df.cik.dtype}).rename(columns={"filed": "cover_filed", "shares": "cover_shares"})
    left = df[["cik", "date"]].reset_index().sort_values("date")
    left["date"], c["cover_filed"] = left.date.astype("datetime64[ns]"), c.cover_filed.astype("datetime64[ns]")
    m = pd.merge_asof(left, c, left_on="date", right_on="cover_filed", by="cik", tolerance=MAX_AGE).set_index("index")
    filled = df.shares.isna() & m.cover_shares.reindex(df.index).notna()
    df = df.copy()
    df.loc[filled, "shares"] = m.cover_shares.reindex(df.index)[filled]
    df["shares_filed"] = df.shares_filed.where(~filled, m.cover_filed.reindex(df.index).astype(df.shares_filed.dtype))
    return df, filled
