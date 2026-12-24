"""The industry of every company, from the SEC's four-digit industry codes (SIC) -> data/industries.csv.

Usage: SEC_CONTACT=... .venv/bin/python industries.py [TICKER ...]     adds what is missing; the file only grows

The 11 sectors are too broad for risk: chips and software are both "Information Technology". Codes are grouped into the 49
Fama-French industries (Ken French's list), which keep stocks that move together in one group far better than sectors do.
The label is what the company told the SEC, so a few are dated (Amazon: retail). Used to warn, never to predict returns.
"""
import io
import os
import re
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

FILE = Path("data/industries.csv")
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Siccodes49.zip"


def parse_groups(text):
    """[(first code, last code, industry name)] from Ken French's list."""
    groups, name = [], None
    for line in text.splitlines():
        head = re.match(r"\s*\d+\s+\w+\s+(\S.*\S)\s*$", line)
        codes = re.match(r"\s+(\d{4})-(\d{4})", line)
        if codes:
            groups.append((int(codes[1]), int(codes[2]), name))
        elif head:
            name = re.sub(r"\s+", " ", head[1])
    return groups


def industry(sic, groups):
    return next((name for a, b, name in groups if a <= sic <= b), "Other")


def _get(url, tries=3):
    for i in range(tries):
        r = requests.get(url, headers={"User-Agent": os.environ["SEC_CONTACT"]}, timeout=30)
        if r.status_code != 429:
            break
        time.sleep(10 * (i + 1))
    r.raise_for_status()
    return r


def _sic(cik):
    """The company's code, or None. Four of these run at once, so the pause keeps us under the SEC's 10 requests a second."""
    time.sleep(0.5)
    try:
        return int(_get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json").json().get("sic") or 0) or None
    except (requests.RequestException, ValueError):
        return None


def update(tickers=()):
    """Add the companies in the newest panel month, the stocks inside our funds, and any tickers asked for."""
    have = pd.read_csv(FILE) if FILE.exists() else pd.DataFrame(columns=["cik", "ticker", "sic", "industry"])
    p = pd.read_parquet("panel_history.parquet", columns=["date", "cik", "ticker"])
    want = dict(p[p["date"] == p["date"].max()][["cik", "ticker"]].itertuples(index=False))
    if Path("fund_holdings.parquet").exists():
        tickers = set(tickers) | set(pd.read_parquet("fund_holdings.parquet")["ticker"].dropna())
    others = {str(t).upper().replace(".", "-") for t in tickers} - set(want.values())
    if others:
        listed = _get("https://www.sec.gov/files/company_tickers.json").json().values()
        for c in listed:
            if c["ticker"] in others and c["cik_str"] not in want:
                want[c["cik_str"]] = c["ticker"]
    new = [c for c in want if c not in set(have["cik"])]
    if not new:
        return have, 0
    groups = parse_groups(zipfile.ZipFile(io.BytesIO(requests.get(FRENCH, timeout=30).content)).read("Siccodes49.txt").decode("latin1"))
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(_sic, new))
    rows = pd.DataFrame({"cik": new, "ticker": [want[c] for c in new], "sic": codes}).dropna(subset=["sic"])
    rows["sic"] = rows["sic"].astype(int)
    rows["industry"] = [industry(s, groups) for s in rows["sic"]]
    out = pd.concat([have, rows], ignore_index=True).sort_values("cik")
    FILE.parent.mkdir(exist_ok=True)
    out.to_csv(FILE, index=False)
    return out, len(rows)


if __name__ == "__main__":
    if not os.environ.get("SEC_CONTACT"):
        print("SEC_CONTACT is not set: the stored industries are used as they are")
    else:
        try:
            table, added = update(sys.argv[1:])
        except OSError as e:  # labels hardly change, so last month's will do
            if not FILE.exists():
                raise
            table, added = pd.read_csv(FILE), 0
            print(f"download failed ({type(e).__name__}): using the stored industries")
        print(f"{FILE}: {len(table)} companies, {added} new, {table['industry'].nunique()} industries")
