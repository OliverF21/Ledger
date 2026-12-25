"""Quality: profitability, earnings quality and safety (CLAUDE.md). Three pillars, averaged in Phase 4.

  profitability    roa (TTM net income / assets), op_roa, gross_prof; 3-year variant roa_3y
  earnings quality cfa (TTM operating cash flow / assets); 3-year variant cfa_3y
  safety           debt_to_assets (flipped in Phase 4), roa_stability (std of yearly ROA, flipped)

Ratio sides are metrics.BASE_METRICS names; metrics.py and history.py evaluate the registries below. Debt is the one
base quantity built here, because summing debt tags is a quality-specific definition.
"""
import pandas as pd

import fq

# name -> (numerator, denominator)
RATIOS = {
    "roa":            ("net_income", "assets"),
    "cfa":            ("cfo", "assets"),
    "debt_to_assets": ("debt", "assets"),
    "op_roa":         ("op_income", "assets"),
    "gross_prof":     ("gross_profit", "assets"),
}

# column -> (metric name, years): std over asof, asof-1y, ... (min 3 values)
STABILITY = {
    "roa_stability": ("roa", 5),
}

# column -> (metric name, years): mean over asof, asof-1y, ...; all years required
AVERAGES = {
    "roa_3y": ("roa", 3),
    "cfa_3y": ("cfa", 3),
}


# Debt components: A = noncurrent long-term debt, B = current portion of long-term debt, C = short-term borrowings / CP.
def _end_measures(v):
    """Measures one period end supports, from that end's tags only (so LongTermDebt - LongTermDebtCurrent never mixes
    ends): the parts A, B, C where reported or derivable, else the combined totals AB (LongTermDebt), BC (DebtCurrent)."""
    def first(*tags):
        return next((float(v[t]) for t in tags if t in v), None)
    m = {}
    b = first("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent")
    a = first("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
    c = first("ShortTermBorrowings", "CommercialPaper")
    ltd, dc = first("LongTermDebt"), first("DebtCurrent")
    if a is None and ltd is not None and b is not None:
        a = ltd - b
    if dc is not None and b is not None:
        c = max(dc - b, 0.0)  # DebtCurrent is the balance-sheet total of B + C, so it beats ShortTermBorrowings/CP
    m.update({k: x for k, x in (("A", a), ("B", b), ("C", c)) if x is not None})
    if ltd is not None and ("A" not in m or "B" not in m):
        m["AB"] = ltd
    if dc is not None and ("B" not in m or "C" not in m):
        m["BC"] = dc
    return m


def _primary_debt(debt):
    """Walk period ends newest -> oldest. At each end take every measure none of whose components is already covered,
    parts before combined totals, so each component comes from the newest end that reports it and a combined tag is
    never added on top of a part already taken (TMUS: June short-term borrowings + December long-term debt)."""
    covered, total = set(), 0.0
    for end in sorted(debt.end.unique(), reverse=True):
        m = _end_measures(debt[debt.end == end].groupby("tag").value.last())
        for comp in ("A", "B", "C", "AB", "BC"):
            if comp not in m or set(comp) & covered:
                continue
            if len(comp) == 2 and any(p in m and p not in covered for p in comp):
                continue  # the parts at this end are taken instead
            total += m[comp]
            covered |= set(comp)
        if covered >= {"A", "B", "C"}:
            break
    return total


def _fallback_debt(alt):
    """Filers using none of fq.DEBT_TAGS: at their newest period end, a combined total if reported, else per family
    (notes, convertibles, secured, senior, loans, credit line, other) the total tag or the sum of its parts."""
    v = alt[alt.end == alt.end.max()].groupby("tag").value.last()
    tot = next((float(v[t]) for t in fq.DEBT_FALLBACK_TOTALS if t in v), None)
    if tot is not None:
        return tot
    total = 0.0
    for fam_total, parts in fq.DEBT_FALLBACK_FAMILIES:
        if fam_total in v:
            total += float(v[fam_total])
        else:
            total += sum(float(v[p]) for p in parts if p in v)
    return total


def debt_parts(facts, asof):
    """(debt, newest Assets end, newest debt end) known at asof, before staleness; None if there is no Assets or no
    debt fact at all. Components are taken from period ends within fq.MAX_STALE_DAYS of the newest debt end, which
    depends only on the facts, so history.py can evaluate this once per filing and apply staleness at lookup."""
    return debt_parts_known(fq.pit(facts, asof))


def debt_parts_known(d):
    """debt_parts on facts already filtered by fq.pit."""
    d = d[d.start.isna() | (d.days == 0)]
    assets = d[d.tag == "Assets"]
    prim, alt = d[d.tag.isin(fq.DEBT_TAGS)], d[d.tag.isin(fq.DEBT_FALLBACK_TAGS)]
    if assets.empty or (prim.empty and alt.empty):
        return None
    newest = max(x for x in (prim.end.max(), alt.end.max()) if pd.notna(x))
    prim = prim[prim.end >= newest - pd.Timedelta(days=fq.MAX_STALE_DAYS)]
    value = _primary_debt(prim) if len(prim) else _fallback_debt(alt)
    return value, assets.end.max(), newest


def debt_snapshot(facts, asof):
    """Total financial debt (no leases) at asof. None when Assets or the newest debt fact is stale, or no debt tag was
    ever reported: missing, not zero, so an unknown balance never scores as debt-free. 0.0 only for a reported zero."""
    p = debt_parts(facts, asof)
    if p is None or not fq.fresh(p[1], asof) or not fq.fresh(p[2], asof):
        return None
    return p[0]
