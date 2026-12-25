"""Unit-scale repair for EDGAR facts. Some filers tag a value without applying its scale (LUV's 2011-06 10-Q reports
Assets as 18,945 instead of 18,945,000,000; SENEA tags share counts in thousands until a restatement a year later).
The SEC feed passes these through untouched, so every consumer must see the same repaired units.

A scale error sits ~10^(3k) (k != 0) away from the company's other filings. Real changes (growth, splits, an IPO) do not
land within +-0.3 decades of an exact power of 1000 *and* come back, so two kinds of evidence are accepted:
  1. Isolated glitch: periods before and after the value agree with each other (within 0.5 decade) and it alone is off
     by 10^(3k). A one-way step (QXO: a $20M shell that became a $16B company) is real growth and is left alone.
     A value at the very start of the history is judged against the periods after it; a value at the very end is never
     judged on neighbours alone (there is nothing after it to confirm).
  2. Share counts only: the cover-page count (dei) is rarely wrong, so weighted-average and balance-sheet counts within
     400 days of it are checked against it.
A restated duplicate (same period, 10^(3k) apart) is NOT used: SNEX's later filing carries the wrong comparatives and
SENEA's 2016 originals were right while the restatement was wrong, so neither filing is reliably the correct one.
  3. A whole balance sheet far below the company's level in a short run (shell registrants, placeholders) is removed so
     the lookup falls back to the last valid one; see _drop_bad_balances.
Assets are tested per filing; if a filing's Assets are off, every USD fact in that filing (flows, equity, debt) was tagged
on the same wrong scale and is corrected together. Equity, debt and flows are not tested on their own: they cross zero, so
a legit small value can look like a scale error. What is left (a filer wrong for its whole history, or a wrong newest
filing) needs an outside anchor; panel_history.fix_share_scale() checks share counts against price for that.

fix_scale() is applied in cache._read_facts / cache._write_facts; the SQLite cache stays raw so the raw value is auditable.
"""
import numpy as np
import pandas as pd

import fq

WINDOW = 1100   # days either side of a period end used as the reference
TOL = 0.3       # decades of slack around an exact 10^(3k)
SHELL_DEC = 2.0  # decades below the company's own level before a balance sheet is treated as a shell registrant's
MAX_RUN = 4       # consecutive filings; a longer stretch is a different company, not a glitch
GAP = 30        # days: other filings of the same period are pairs, not neighbours


def _k(dev, tol=TOL):
    k = np.round(dev / 3)
    return k if k != 0 and abs(dev - 3 * k) < tol else 0


def _votes(d, window=WINDOW):
    """Per row of one tag's facts: k where value * 10**(-3k) fits the surrounding periods, 0 where it already does,
    NaN where the rows around it cannot confirm anything (too few, or a step rather than a glitch)."""
    val = d.value.to_numpy()
    v = np.log10(np.where(val > 0, val, np.nan))
    e = d.end.to_numpy().astype("datetime64[D]").astype("int64")
    fid = pd.factorize(d.form.astype(str) + d.filed.astype(str))[0]
    ok = ~np.isnan(v)
    out = np.full(len(d), np.nan)
    for i in np.flatnonzero(ok):
        use = ok & (fid != fid[i]) & (np.abs(e - e[i]) <= window)
        before, after = v[use & (e < e[i] - GAP)], v[use & (e > e[i] + GAP)]
        if len(before) and len(after):
            if abs(np.median(before) - np.median(after)) >= 0.5:
                continue  # the company itself changed scale here
            ref = np.median(np.concatenate([before, after]))
        elif not len(before) and len(after) >= 3 and np.ptp(after) < 1:
            ref = np.median(after)  # start of history
        else:
            continue
        out[i] = _k(v[i] - ref)
    return out


def _fix_assets(out):
    """Evidence 2 on Assets, applied to the whole filing. Returns the number of filings rescaled."""
    a = out[(out.tag == "Assets") & out.end.notna()]
    if a.empty:
        return 0
    k = pd.Series(_votes(a), index=a.index)
    n = 0
    for _, idx in a.groupby(a.form.astype(str) + "|" + a.filed.astype(str)).groups.items():
        vk = k.loc[idx].dropna()
        if len(vk) and vk.nunique() == 1 and vk.iloc[0] != 0:  # all of this filing's Assets agree it is mis-scaled
            first = out.loc[idx[0]]
            same = (out.form == first.form) & (out.filed == first.filed) & ~out.tag.isin(fq.SHARE_TAGS)
            out.loc[same, "value"] *= 10.0 ** (-3 * vk.iloc[0])
            n += 1
    return n


def _drop_bad_balances(out):
    """Evidence 3: a whole balance sheet that is not the company's (a registrant that is still an empty holding shell:
    AMCR $130, ARES $1,000, SW $108; or a placeholder like OGS $1). These are not unit errors, so no rescaling fits.
    Assets sit >= SHELL_DEC decades below the other filings' level, in a short run with a normal balance sheet before
    (if any) and after it, and those two agree. Every balance-sheet fact of that (filing, period end) is removed, not just
    Assets, so fq.balance() falls back to the latest *valid* balance sheet and all balance tags (assets, equity, debt)
    come from the same filing: the balance-sheet identity survives and nothing is invented or taken from the future.
    Returns the index of the rows to drop."""
    a = out[(out.tag == "Assets") & (out.value > 0) & out.end.notna()].sort_values(["end", "filed"])
    if len(a) < 5:
        return out.index[:0]
    v = np.log10(a.value.to_numpy())
    e = a.end.to_numpy().astype("datetime64[D]").astype("int64")
    fid = pd.factorize(a.form.astype(str) + a.filed.astype(str))[0]
    low = np.zeros(len(a), bool)
    for i in range(len(a)):
        use = (fid != fid[i]) & (np.abs(e - e[i]) <= WINDOW) & (np.abs(e - e[i]) > GAP)
        if use.sum() >= 3:
            low[i] = v[i] < np.median(v[use]) - SHELL_DEC
    bad = np.zeros(len(a), bool)
    i = 0
    while i < len(a):
        if not low[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(a) and low[j + 1]:
            j += 1
        near = lambda idx: [k for k in idx if not low[k] and abs(e[k] - e[i]) <= WINDOW]
        before, after = near(range(max(0, i - 6), i)), near(range(j + 1, min(len(a), j + 7)))
        agree = not before or abs(np.median(v[before]) - np.median(v[after])) < 0.7
        if j - i + 1 <= MAX_RUN and after and agree:
            bad[i:j + 1] = True
        i = j + 1
    keys = set(zip(a.form[bad], a.filed[bad], a.end[bad]))
    if not keys:
        return out.index[:0]
    inst = out.start.isna() | (out.days == 0)
    hit = pd.Series([(f, d, en) in keys for f, d, en in zip(out.form, out.filed, out.end)], index=out.index)
    return out.index[inst & hit]


def _vs_anchor(out, tag, anchors, window=400, tol=0.5):
    """Evidence 3: rows of `tag` against the anchor tags' rows with period ends within `window` days. Share counts move
    by tens of percent in a year, never by 10^3."""
    s = out[(out.tag == tag) & (out.value > 0)]
    a = out[out.tag.isin(anchors) & (out.value > 0)]
    if s.empty or a.empty:
        return 0
    ae = a.end.to_numpy().astype("datetime64[D]").astype("int64")
    av = np.log10(a.value.to_numpy())
    n = 0
    for i, r in s.iterrows():
        near = np.abs(ae - np.datetime64(r.end, "D").astype("int64")) <= window
        if near.any():
            k = _k(np.log10(r.value) - np.median(av[near]), tol)
            if k:
                out.at[i, "value"] = r.value * 10.0 ** (-3 * k)
                n += 1
    return n


def _fix_shares(out):
    """Cover-page count by its own neighbours (its errors are sporadic), then the other counts against it."""
    dei, common, wavg = fq.SHARE_TAGS
    n = 0
    s = out[out.tag == dei]
    k = pd.Series(_votes(s), index=s.index) if len(s) else pd.Series(dtype=float)
    bad = k[k.notna() & (k != 0)]
    out.loc[bad.index, "value"] *= 10.0 ** (-3 * bad)
    n += len(bad)
    for tag, anchors in ((common, (dei,)), (wavg, (dei, common))):
        n += _vs_anchor(out, tag, anchors)
    return n


def fix_scale(df, log=False):
    """Copy of one company's facts frame (fq.load schema) with scale errors repaired and shell balance sheets removed. With
    log=True also returns a table of changed rows (tag, end, form, filed, raw value, fixed value; fixed is NaN where the
    row was removed)."""
    out = df.copy()
    out["value"] = out["value"].astype(float)
    _fix_assets(out)
    _fix_shares(out)
    gone = _drop_bad_balances(out)
    if log:
        changed = out.value.to_numpy() != df.value.astype(float).to_numpy()
        tab = out.loc[changed, ["tag", "end", "form", "filed"]].assign(raw=df.value[changed], fixed=out.value[changed])
        tab = pd.concat([tab, df.loc[gone, ["tag", "end", "form", "filed"]].assign(raw=df.value[gone], fixed=np.nan)])
    out = out.drop(index=gone)
    return (out, tab) if log else out
