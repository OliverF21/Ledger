"""Expected return of an ETF from the stocks it holds, for any fund whose holdings list can be downloaded.

E_r is linear in the factor z-scores, so the holdings-weighted average of the stocks' E_r is exactly the E_r of a stock with
the fund's average z-scores. For each fund:
    E_r      = sum(weight x E_r of the stock) / sum(weight), over the holdings the model scores
    coverage = weight of those holdings / weight of the whole fund
A fund under MIN_COVERAGE gets no E_r (gold, bonds, foreign funds), and neither does a leveraged or option-writing fund,
whose return is not the average of its stocks. Use a fallback for these and say so ("note" gives the reason).

Holdings come from the fund company's daily list where there is one (SSGA, ISHARES), otherwise from the fund's latest
quarterly report to the SEC (form N-PORT, 1 to 4 months old), which covers nearly every US fund.
Run:  .venv/bin/python etf_scores.py            the funds listed below -> etf_scores.parquet
      .venv/bin/python etf_scores.py SMH ARKK   any other funds, printed only
The SEC wants a contact from whoever runs the download: set SEC_CONTACT. Without it only the daily lists are scored.
"""
import csv
import io
import os
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree

import pandas as pd
import requests

MIN_COVERAGE = 0.80
SSGA_URL = "https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-{}.xlsx"
SSGA = ["SPY", "SPYG", "SPYV", "DIA", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
ISHARES_URL = "https://www.ishares.com/us/products/{}/fund/latest-holdings.csv"
ISHARES = {"IWV": 239714, "IWB": 239707, "IWF": 239706, "IWD": 239708, "IWM": 239710, "IJH": 239763, "IJR": 239774,
           "ITA": 239502}
SAME_INDEX = {"VOO": "SPY", "IVV": "SPY"}
SEC = ["QQQ", "QQQM", "SCHD", "VUG", "VTV", "VTI", "VIG", "VYM", "VO", "VB", "VGT", "SCHG", "SCHX", "SMH", "SOXX", "RSP",
       "MGK", "DGRO", "COWZ", "ARKK"]
EXTRA = ["score_voo", "alpha", "beta", "E_r_voo"]  # the second model's columns, averaged like E_r
MAX_SWAPS = 0.10  # swap exposure / net assets above which a fund counts as leveraged
MAX_NOTES = 5.0   # structured notes, % of net assets: how JEPI and JEPQ sell options


def _get(url):
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    r.raise_for_status()
    return r.content


def _xlsx_rows(content):
    """Rows of the first sheet as lists of strings (openpyxl is not a dependency of this project)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(io.BytesIO(content))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iterfind(".//m:t", ns))
                  for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).iterfind("m:si", ns)]
    sheet = next(n for n in sorted(z.namelist()) if n.startswith("xl/worksheets/sheet"))
    rows = []
    for row in ElementTree.fromstring(z.read(sheet)).iterfind(".//m:row", ns):
        cells = {}
        for c in row.iterfind("m:c", ns):
            v, text = c.find("m:v", ns), "".join(t.text or "" for t in c.iterfind(".//m:t", ns))
            if v is not None:
                text = shared[int(v.text)] if c.get("t") == "s" else v.text
            cells[re.match(r"[A-Z]+", c.get("r")).group()] = text
        rows.append(cells)
    return rows


def ssga_holdings(ticker):
    rows = _xlsx_rows(_get(SSGA_URL.format(ticker.lower())))
    i = next(i for i, r in enumerate(rows) if "Ticker" in r.values() and "Weight" in r.values())
    col = {name: letter for letter, name in rows[i].items()}
    out = pd.DataFrame([{"ticker": r.get(col["Ticker"]), "name": r.get(col["Name"]), "weight": r.get(col["Weight"])}
                        for r in rows[i + 1:]])
    out["weight"] = pd.to_numeric(out["weight"], errors="coerce")
    out["cusip"] = [r.get(col.get("Identifier")) for r in rows[i + 1:]]
    cash = out["name"].fillna("").str.contains(r"US DOLLAR|STATE STREET INSTITUTIONAL|MONEY MARKET|E-?MINI", case=False)
    return out[~cash & out["ticker"].fillna("-").ne("-")]


def ishares_holdings(product):
    lines = _get(ISHARES_URL.format(product)).decode("utf-8-sig").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("Ticker,"))
    rows = [r for r in csv.DictReader(lines[start:]) if r.get("Asset Class") == "Equity"]
    # the weight column's name differs between funds, the market value's does not
    value = pd.to_numeric(pd.Series([r["Market Value"].replace(",", "") for r in rows]), errors="coerce")
    return pd.DataFrame({"ticker": [r["Ticker"] for r in rows], "name": [r["Name"] for r in rows], "weight": value})


def _sec(url):
    r = requests.get(url, headers={"User-Agent": os.environ["SEC_CONTACT"]}, timeout=60)
    r.raise_for_status()
    return r


def _text(node, tag):
    return next((n.text for n in node.iter() if n.tag.split("}")[-1] == tag and n.text), None)


def sec_holdings(ids):
    """ids = (cik, series id) of the fund. Returns (holdings without tickers, weight in % of net assets; note)."""
    cik, series = ids
    feed = _sec(f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=NPORT-P&count=10&output=atom")
    number = re.search(r"<accession-number>([\d-]+)<", feed.text).group(1).replace("-", "")
    root = ElementTree.fromstring(_sec(f"https://www.sec.gov/Archives/edgar/data/{cik}/{number}/primary_doc.xml").content)
    if _text(root, "seriesId") != series:
        raise ValueError(f"report {number} is for another fund")
    rows, swaps, notes, written = [], 0.0, 0.0, False
    for n in root.iter():
        if n.tag.split("}")[-1] != "invstOrSec":
            continue
        kinds = {x.tag.split("}")[-1]: x for x in n.iter()}
        if "swapDeriv" in kinds:
            swaps += abs(float(_text(n, "notionalAmt") or 0))
        if _text(n, "assetCat") == "SN":
            notes += float(_text(n, "pctVal"))
        written |= _text(n, "writtenOrPur") == "Written"
        if _text(n, "assetCat") == "EC" and _text(n, "payoffProfile") == "Long":
            rows.append({"name": _text(n, "name"), "cusip": _text(n, "cusip"), "weight": float(_text(n, "pctVal"))})
    note = f"as of {_text(root, 'repPdDate')}"
    if swaps > MAX_SWAPS * float(_text(root, "netAssets")):
        note = "leveraged (swaps)"
    elif written or notes > MAX_NOTES:
        note = "sells options"
    return pd.DataFrame(rows, columns=["name", "cusip", "weight"]), note


SUFFIX = (r"\b(INCORPORATED|INC|CORPORATION|CORP|COMPANY|COMPANIES|COS|CO|LIMITED|LTD|PLC|LLC|LP|NV|SA|AG|SE|HOLDINGS|HOLDING|"
          r"GROUP|TRUST|REIT|THE|NEW|DE|DEL|MD|COM|COMMON|STOCK)\b")


def _plain(name):
    name = re.sub(r"[.'’]", "", _company(name).replace(".COM", " COM")).replace("&", " AND ")
    name = re.sub(r"/[A-Z]{2,3}/?", " ", name)
    return " ".join(re.sub(SUFFIX, " ", re.sub(r"[^A-Z0-9 ]", " ", name)).split())


def add_tickers(holdings, known, titles):
    """N-PORT lists CUSIPs and names, not tickers. known: 6-character CUSIP (the issuer) -> ticker, from the SSGA files;
    titles: plain company name -> ticker, from the SEC, used for the rest."""
    h = holdings.copy()
    h["ticker"] = h["cusip"].fillna("").str[:6].map(known)
    h["ticker"] = h["ticker"].fillna(h["name"].map(_plain).map(titles)).fillna(h["name"])
    return h


def _key(ticker):
    return re.sub(r"[^A-Z]", "", str(ticker).upper())  # BRK.B, BRK-B, "BRK B" and BRKB are the same stock


def _company(name):
    return re.sub(r"\b(CLASS|CL|SERIES|SER)\b.*$", "", str(name).upper()).strip(" .-")


def score_fund(holdings, er, whole=None):
    """holdings: ticker, name, weight. er: E_r per ticker (Series), or a table with E_r and other columns that average the
    same way (alpha, beta, ...). Returns those columns, coverage and the largest unscored names."""
    h = holdings[holdings["weight"] > 0].copy()
    if isinstance(er, pd.DataFrame):
        out = score_fund(holdings, er["E_r"], whole)
        for col in er.columns.drop("E_r"):
            part = score_fund(holdings, er[col].dropna(), whole)
            out[col] = part["E_r"]
        return out
    scores = {_key(t): e for t, e in er.items()}
    h["E_r"] = h["ticker"].map(lambda t: scores.get(_key(t)))
    # the panel keeps one share class per company: give the others (GOOG) the score of the one it has (GOOGL)
    company = h["name"].map(_company)
    h["E_r"] = h["E_r"].astype(float).fillna(company.map(h.groupby(company)["E_r"].first()))
    # SEC weights are % of net assets, so bonds and cash count as unscored; daily lists are scaled to their stocks
    total, known = whole or h["weight"].sum(), h.dropna(subset=["E_r"])
    if known.empty:
        return {"E_r": None, "coverage": 0.0, "stocks": len(h), "unscored": ""}
    missing = h[h["E_r"].isna()].nlargest(4, "weight")
    coverage = known["weight"].sum() / total
    e = (known["weight"] * known["E_r"]).sum() / known["weight"].sum()
    return {"E_r": e if coverage >= MIN_COVERAGE else None, "coverage": coverage, "stocks": len(h),
            "unscored": ", ".join(f"{t} {w / total:.1%}" for t, w in zip(missing["ticker"], missing["weight"]))}


def _run(jobs):
    """{fund: result of its download}. A fund that fails is reported and left out; the rest go on."""
    out = {}
    with ThreadPoolExecutor(5) as pool:  # the SEC allows 10 requests a second
        futures = {t: pool.submit(f, a) for t, (f, a) in jobs.items()}
        for t, future in futures.items():
            try:
                out[t] = future.result()
            except Exception as e:
                print(f"  {t}: no holdings ({type(e).__name__}: {e})")
    return out


def _table(rows):
    t = pd.DataFrame(rows).T
    text = ["unscored", "note"]
    return t.astype({c: int if c == "stocks" else float for c in t.columns if c not in text}).rename_axis("fund")


def score_all(er, sec_funds=SEC, keep=None):
    """er: as in score_fund. Returns one row per fund: E_r (and er's other columns), coverage, stocks, unscored, note.
    keep: a dict that receives each fund's holdings (ticker, weight as a share of the fund), for the look-through."""
    keep = {} if keep is None else keep
    daily = _run({t: (ssga_holdings, t) for t in SSGA + ["SPTM"]} | {t: (ishares_holdings, p) for t, p in ISHARES.items()})
    rows = {t: score_fund(h, er) | {"note": "daily list"} for t, h in daily.items()}
    keep |= {t: h.assign(weight=h["weight"] / h["weight"].sum())[["ticker", "weight"]] for t, h in daily.items()}
    rows |= {t: rows[same] for t, same in SAME_INDEX.items() if same in rows}
    keep |= {t: keep[same] for t, same in SAME_INDEX.items() if same in keep}

    if not os.environ.get("SEC_CONTACT"):
        print(f"  SEC_CONTACT is not set: {len(sec_funds)} funds that need the SEC are left out")
        return _table(rows)
    funds = {r[3]: (r[0], r[1]) for r in _sec("https://www.sec.gov/files/company_tickers_mf.json").json()["data"]}
    for t in set(sec_funds) - set(funds):
        rows[t] = {"E_r": None, "coverage": 0.0, "stocks": 0, "unscored": "", "note": "files no holdings with the SEC"}
    issuers = pd.concat([h for h in daily.values() if "cusip" in h]).dropna(subset=["cusip"])
    scored = {_key(t) for t in er.index}
    issuers = issuers.sort_values("ticker", key=lambda s: s.map(lambda t: _key(t) in scored), kind="stable")
    known = dict(zip(issuers["cusip"].str[:6], issuers["ticker"]))  # the last one wins: the share class the model scores
    titles = {}
    for c in _sec("https://www.sec.gov/files/company_tickers.json").json().values():
        name = _plain(c["title"])  # a company's first ticker is its main one; prefer the one the model scores
        if name not in titles or (_key(titles[name]) not in scored and _key(c["ticker"]) in scored):
            titles[name] = c["ticker"]
    for t, (h, note) in _run({t: (sec_holdings, funds[t]) for t in sec_funds if t in funds}).items():
        h = add_tickers(h, known, titles)
        keep[t] = h.assign(weight=h["weight"] / 100)[["ticker", "weight"]]
        rows[t] = score_fund(h, er, whole=100) | {"note": note}
        if not note.startswith("as of"):
            rows[t] |= dict.fromkeys(["E_r"] + [c for c in EXTRA if c in rows[t]])
    return _table(rows)


if __name__ == "__main__":
    e = pd.read_parquet("expected_returns.parquet")
    date = e["date"].max()
    er = e[e["date"] == date].set_index("ticker")[["E_r"] + EXTRA]
    asked = [t.upper() for t in sys.argv[1:]]
    holdings = {}
    table = score_all(er, asked or SEC, holdings)
    if asked:
        table = table.loc[[t for t in asked if t in table.index]]
    else:
        table["date"] = date
        table.to_parquet("etf_scores.parquet")
        pd.concat(holdings, names=["fund"]).reset_index(level=0).to_parquet("fund_holdings.parquet", index=False)
    print(f"scores of {date.date()}, {len(er)} stocks, median E_r {er["E_r"].median():.2%} a month")
    show = table.drop(columns="date", errors="ignore").sort_values("E_r", ascending=False)
    percent = {c: show[c].map("{:.2%}".format) for c in ["E_r", "alpha", "E_r_voo"]}
    print(show.assign(**percent, coverage=show["coverage"].map("{:.0%}".format)).round(2).to_string())
