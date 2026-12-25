import warnings; warnings.filterwarnings("ignore")
import pandas as pd
from edgar import Company, set_identity
import os
if os.environ.get("SEC_CONTACT"):
    set_identity(os.environ["SEC_CONTACT"])

TAGS = {
    "net_income": ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],  # parent-only before ProfitLoss (incl. minority interest)
    "cfo": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "assets": ["Assets"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "op_income": ["OperatingIncomeLoss"],
    "gross_profit": ["GrossProfit"],
}
# Debt is split across several tags that are reported side by side (current vs noncurrent,
# borrowings vs commercial paper), so it is summed in factors.quality.debt_snapshot, not picked via pick_tag.
DEBT_TAGS = ["DebtCurrent", "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
             "ShortTermBorrowings", "CommercialPaper", "LongTermDebtNoncurrent",
             "LongTermDebtAndCapitalLeaseObligations", "LongTermDebt"]
# Used only when a filer reports none of DEBT_TAGS (convertibles, secured or senior notes, credit lines: MIRM, OLP, AKAM,
# RHP, CCS). Each family is (total tag, part tags): the total if reported, else the sum of its parts.
DEBT_FALLBACK_TOTALS = ["DebtLongtermAndShorttermCombinedAmount", "DebtInstrumentCarryingAmount"]
DEBT_FALLBACK_FAMILIES = [
    ("NotesPayable", ["LongTermNotesPayable", "NotesPayableCurrent"]),
    ("ConvertibleNotesPayable", ["ConvertibleLongTermNotesPayable", "ConvertibleNotesPayableCurrent"]),
    ("ConvertibleDebt", ["ConvertibleDebtNoncurrent", "ConvertibleDebtCurrent"]),
    ("SecuredDebt", ["SecuredLongTermDebt", "SecuredDebtCurrent"]),
    ("SeniorNotes", ["SeniorLongTermNotes", "SeniorNotesCurrent"]),
    ("LoansPayable", ["LongTermLoansPayable", "LoansPayableCurrent"]),
    ("LineOfCredit", ["LongTermLineOfCredit"]),
    ("OtherLongTermDebt", ["OtherLongTermDebtNoncurrent", "OtherLongTermDebtCurrent"]),
]
DEBT_FALLBACK_TAGS = DEBT_FALLBACK_TOTALS + [t for tot, parts in DEBT_FALLBACK_FAMILIES for t in [tot] + parts]
# Share counts (unit "shares", not USD) for point-in-time market cap; first is the dei cover-page count.
SHARE_TAGS = ["EntityCommonStockSharesOutstanding", "CommonStockSharesOutstanding",
              "WeightedAverageNumberOfSharesOutstandingBasic"]
# Balance-sheet identity: this always equals Assets, so it is a second copy of the number to repair a bad Assets fact from.
CHECK_TAGS = ["LiabilitiesAndStockholdersEquity"]
ALL = {t for v in TAGS.values() for t in v} | set(DEBT_TAGS) | set(DEBT_FALLBACK_TAGS) | set(SHARE_TAGS) | set(CHECK_TAGS)

def load(ticker):
    f = Company(ticker).get_facts()
    rows = []
    for a in (f.get_all_facts() if f is not None else []):
        if a.taxonomy not in ("us-gaap", "dei") or a.is_dimensioned: continue
        tag = a.concept.split(":")[-1]
        if tag not in ALL or a.unit not in ("USD", "shares"): continue
        rows.append(dict(tag=tag, start=a.period_start, end=a.period_end, value=a.numeric_value,
                         form=a.form_type, filed=a.filing_date, fy=a.fiscal_year, fp=a.fiscal_period, acc=a.accession))
    df = pd.DataFrame(rows, columns=["tag", "start", "end", "value", "form", "filed", "fy", "fp", "acc"])
    for c in ("start", "end", "filed"): df[c] = pd.to_datetime(df[c])
    df["days"] = (df["end"] - df["start"]).dt.days
    return df

def pit(df, asof):
    """Point-in-time: only 10-K/10-Q facts filed on or before asof; latest filing wins per (tag,start,end)."""
    d = df[df.form.isin(["10-K", "10-Q", "10-K/A", "10-Q/A"])]
    if asof is not None: d = d[d.filed <= pd.Timestamp(asof)]
    return d.sort_values("filed").drop_duplicates(["tag", "start", "end"], keep="last")

MAX_STALE_DAYS = 365  # a value whose period ended more than this before asof is treated as missing (metrics, factors)
PREFER_DAYS = 365  # an earlier-listed tag in TAGS is kept while its newest period ends within this of the newest of all

def fresh(end, asof):
    return pd.notna(end) and (pd.Timestamp(asof) - pd.Timestamp(end)).days <= MAX_STALE_DAYS

def _candidates(d, metric):
    """[(tag, rows)] for TAGS[metric] in preference order, keeping tags whose newest period end is within PREFER_DAYS
    of the newest end among all of them. Uses only the facts (never asof), so history.py and metrics.py agree."""
    c = [(t, d[d.tag == t]) for t in TAGS[metric]]
    c = [(t, s) for t, s in c if len(s)]
    if not c: return []
    newest = max(s.end.max() for _, s in c)
    return [(t, s) for t, s in c if (newest - s.end.max()).days <= PREFER_DAYS]

def pick_tag(d, metric):
    """Earliest-listed tag that is still current (see _candidates). Parent-only tags come first, so a minority-inclusive
    tag that is merely a quarter newer (10-Q-only tagging: KKR equity 19B -> 52B -> 20B) no longer replaces them. A tag
    that stopped long ago still gives way (CAT's NetIncomeLoss stops in 2011, ProfitLoss continues). The metric
    functions go one step further: a later candidate is used only while the earlier ones are stale at asof
    (metrics.ttm_flow, metrics.level_snapshot)."""
    c = _candidates(d, metric)
    return c[0] if c else (None, d.iloc[0:0])

def ttm(q):
    """(sum, end) of the last 4 single quarters in q if they are consecutive (span ~273 days), else None."""
    if len(q) < 4: return None
    last4 = q.sort_index().iloc[-4:]
    if not 250 <= (last4.index[-1] - last4.index[0]).days <= 300: return None
    return float(last4.sum()), last4.index[-1]

def flow_candidates(df, metric, asof=None):
    """[(tag, quarterly series)] for the current tags of a flow metric, in preference order (TAGS)."""
    return [(t, _flow_series(s[s.days > 0])[0]) for t, s in _candidates(pit(df, asof), metric)]

def balance_candidates(df, metric, asof=None):
    """[(tag, balance series by period end)] for the current tags of a balance metric, in preference order (TAGS)."""
    return [(t, _balance_series(s)) for t, s in _candidates(pit(df, asof), metric)]

def quarterly_flow(df, metric, asof=None):
    """Single-quarter flow values by period end (direct 3-month fact, else YTD minus prior YTD) of the tag
    metrics.ttm_flow uses: the first current tag whose TTM is fresh at asof, else the first current tag."""
    c = _candidates(pit(df, asof), metric)
    if not c: return pd.Series(dtype=float), None
    series = [(t, *_flow_series(s[s.days > 0])) for t, s in c]
    for t, ser, how in series:
        x = ttm(ser)
        if x and (asof is None or fresh(x[1], asof)): return ser, (t, how)
    t, ser, how = series[0]
    return ser, (t, how)

def _flow_series(s):
    """Quarterly series from one tag's duration facts (s.days > 0)."""
    ytd = {(r.start, r.end): r.value for r in s.itertuples()}
    out = {}
    for e in sorted(s.end.unique()):
        cand = s[s.end == e]
        q = cand[cand.days.between(80, 100)]
        if len(q):
            out[e] = (q.iloc[(q.days - 91).abs().argmin()].value, "direct"); continue  # closest to 91d, not row order (PWP has a 97d stub too)
        for r in cand[cand.days > 100].itertuples():
            prev = [(ps, pe) for (ps, pe) in ytd if ps == r.start and 80 <= (r.end - pe).days <= 100]
            if prev:
                out[e] = (r.value - ytd[prev[0]], f"ytd-diff({r.days}d)"); break
    ser = pd.Series({k: v[0] for k, v in out.items()}); how = pd.Series({k: v[1] for k, v in out.items()})
    return ser, how

def _balance_series(s):
    s = s[s.days == 0] if (s.days == 0).any() else s[s.start.isna()]
    return s.set_index("end").value.sort_index()

def balance(df, metric, asof=None):
    """Balance series of the tag metrics.level_snapshot uses: the first current tag whose latest value is fresh at
    asof, else the first current tag."""
    c = balance_candidates(df, metric, asof)
    if not c: return pd.Series(dtype=float), None
    for t, s in c:
        if len(s) and (asof is None or fresh(s.index[-1], asof)): return s, t
    return c[0][1], c[0][0]


def load_filing(filing):
    """Same row schema as load(), read from one filing's own XBRL (for filings the facts feed hasn't ingested)."""
    d = filing.xbrl().facts.to_dataframe()
    d = d[~d.is_dimensioned.fillna(False).astype(bool)]
    d = d[d.concept.str.startswith(("us-gaap:", "dei:")) & d.concept.str.split(":").str[-1].isin(ALL)]
    out = pd.DataFrame({
        "tag": d.concept.str.split(":").str[-1], "start": pd.to_datetime(d.period_start),
        "end": pd.to_datetime(d.period_end.where(d.period_end.notna(), d.period_instant)),
        "value": d.numeric_value, "form": filing.form, "filed": pd.Timestamp(filing.filing_date),
        "fy": d.fiscal_year, "fp": d.fiscal_period, "acc": filing.accession_no})
    out["days"] = (out["end"] - out["start"]).dt.days
    return out

def load_full(ticker):
    """Facts feed + per-filing fallback for any 10-K/10-Q filed after the newest fact."""
    c = Company(ticker)
    df = load(ticker)
    newest = df.filed.max()
    if pd.isna(newest):
        newest = pd.Timestamp.min  # empty feed: every filing is "after" it (a comparison with NaT is always False)
    extra = []
    for form in ("10-Q", "10-K"):
        latest = c.get_filings(form=form, amendments=False).latest(3)  # None if no filings, a bare filing if only one
        for fl in ([] if latest is None else latest if hasattr(latest, "__iter__") else [latest]):
            if pd.Timestamp(fl.filing_date) > newest and fl.accession_no not in set(df.acc):
                extra.append(load_filing(fl))
    return pd.concat([df] + extra, ignore_index=True) if extra else df
