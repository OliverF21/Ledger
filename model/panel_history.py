"""Monthly panel history 2010- (ROADMAP Phase 2, steps 6-7): one row per (cik, month-end) with raw metrics and the
return over the *following* month. Built from history.py (fundamentals), prices.py (month-end prices) and the
universe table (sector). Saved as Parquet; rebuildable from the SQLite caches at any time.

A row exists where the stock has a month-end price. ret_fwd is NaN when the next month-end price is missing
(newest month, or the stock stopped trading: delisting returns are NOT modelled, see prices.py).
"""
import numpy as np
import pandas as pd

import factors
import history
import metrics
import panel
import prices
import share_classes
import universe

PATH = "panel_history.parquet"
FIRST = "2010-01-31"


def month_ends(first=FIRST):
    return pd.date_range(first, prices.LAST_COMPLETE, freq="ME")


def split_factor(shares_end, cik, sp):
    """Product of all split ratios dated after the share count's filing date (shares_end here is that date). Undoes
    yfinance's split-adjusted Close, as panel.market_cap."""
    out = np.ones(len(shares_end))
    for c, g in sp.groupby("cik"):
        sel = np.flatnonzero((cik == c) & shares_end.notna().to_numpy())
        if not len(sel):
            continue
        g = g.sort_values("date")
        suffix = np.append(np.cumprod(g.ratio.to_numpy()[::-1])[::-1], 1.0)  # suffix[i] = prod(ratio[i:])
        out[sel] = suffix[np.searchsorted(g.date.to_numpy(), shares_end.to_numpy()[sel], side="right")]
    return out


SHARE_JUMP = np.log10(20)  # decades: split-adjusted shares this far from the company's recent level need explaining
BAND = (-3.0, 3.5)  # log10(market cap / assets) outside this is not a listed company: the share count is off by 10^(3k)
PB_LOW = -2.0       # log10(market cap / book equity) below this (P/B < 0.01) is a share count in thousands, not a company
LAND = 0.7          # a real jump (a capital raise: ONDS) does not land back on the company's level after a 10^3 shift
STEP = 1.5          # decades from the company's own level before market cap / assets is treated as a glitch
SCALE_TOL = 0.5     # decades around an exact 10^(3k) for a share jump to count as a unit error
REF_ROWS = 36       # past accepted rows forming the company's market cap / assets level
SHARE_ROWS = 12     # past accepted rows forming its share-count level
NEW_LEVEL = 3       # consecutive unplaceable rows that agree with each other become the company's new level
AGREE = 0.3         # decades within which those rows must agree (shares, and market cap / assets)
# Not-absurd ranges (log10). Asymmetric: listed companies almost never trade below 3% of assets or 0.1x book, but hyped
# shells do reach 100x assets and 300x book (ALOY). A 10^3 share error sits ~3 decades out (ENSG, TEM).
LR_OK = (-1.5, 2.0)  # market cap / assets
PB_OK = (-1.0, 2.5)  # price / book
# Distressed firms reach the same ratios (AIG 2010: 0.4% of assets, P/B 0.045), so the share count must be implausible
# too: a 10^3 error leaves it below 1M (TEM 82,000) or above ~3B (ENSG 21B) for a company whose real count is in between.
SHARES_OK = (6.0, 9.5)  # log10 split-adjusted shares
MIN_MCAP = 1e6      # a listed company is never worth less: below it the count is a shell's placeholder (BKR 2017: 100 shares)


def _ordinary(x, b):
    """(market cap / assets ordinary, price / book ordinary), both in log10."""
    return LR_OK[0] <= x <= LR_OK[1], PB_OK[0] <= b <= PB_OK[1]


def _place_company(ls, lr, lpb):
    """One company's rows in date order: ls = log10 split-adjusted shares, lr = log10 market cap / assets, lpb = log10
    market cap / book (NaN where unknown). Returns (k, blank): multiply shares by 10^(3k), or blank them.

    Point-in-time: each row is judged only against the company's earlier accepted rows, and a corrected row enters the
    reference at its corrected level, so a long-running error (RPAY tagged 1,000x too many shares from 2023 on) cannot
    drag the reference along with it. The reference itself can start on the wrong scale while still inside BAND (ENSG's
    first counts are 1,000x too large, BRCC's and TEM's 1,000x too small). So when the share count's scale is in question
    (the company's first row, or a jump from its own level), its market cap / assets, price / book AND share count are
    all outside the ordinary ranges, and exactly one 10^3 rescale makes all three ordinary (_ordinary, SHARES_OK), that
    rescale wins and the reference restarts from the row. One absurd ratio is not enough (buybacks leave UI with P/B
    ~7,600), two are not either (AIG 2010 really traded at 0.4% of assets and P/B 0.045 with 135M shares), and a steady
    share count is never rescaled for an absurd valuation (ALOY, a shell quoted at ~1,000x its assets).
    A jump that is no power of 1000 is blanked, but once NEW_LEVEL consecutive such rows agree it is a real new level
    (QXO's 2024 recapitalization): the reference restarts there, and later rows are judged against it."""
    n = len(ls)
    k_out, blank = np.zeros(n), np.zeros(n, bool)
    ref_lr, ref_ls, pending = [], [], []
    for i in range(n):
        if not np.isfinite(ls[i]):
            continue
        x = lr[i]
        local = np.median(ref_lr[-REF_ROWS:]) if ref_lr else None
        k = 0
        in_question = not ref_ls  # the share count's scale is in question: first row, or a jump from its own level
        if ref_ls:
            d = ls[i] - np.median(ref_ls[-SHARE_ROWS:])  # shares vs their own recent level
            in_question = abs(d) > SHARE_JUMP
            if abs(d) > SHARE_JUMP and np.isfinite(x) and local is not None:
                kk = -np.round(d / 3)
                ratio_jumped = abs(x - local) > STEP
                if kk != 0 and abs(d + 3 * kk) < SCALE_TOL and ratio_jumped and abs(x + 3 * kk - local) < LAND:
                    k = kk  # shares and market cap / assets both jumped by 10^3: a unit error in the share count
                elif ratio_jumped:
                    pending.append((ls[i], x))  # shares and market cap / assets moved, by no power of 1000
                    run = pending[-NEW_LEVEL:]
                    agree = len(run) == NEW_LEVEL and np.ptp([r[0] for r in run]) < AGREE and np.ptp([r[1] for r in run]) < AGREE
                    if not (agree and BAND[0] <= x <= BAND[1]):
                        blank[i] = True  # unplaceable (so far)
                        continue
                    ref_ls, ref_lr = [r[0] for r in run[:-1]], [r[1] for r in run[:-1]]  # a persistent new level
                # else the ratio held (issuance with assets, dilution with the price falling: GEVO): a real change
        elif np.isfinite(x) and not BAND[0] <= x <= BAND[1]:
            k = np.round(-x / 3)  # first rows: no history, so only the band applies (assume market cap ~ assets)
        shares_ok = lambda kk: SHARES_OK[0] <= ls[i] + 3 * kk <= SHARES_OK[1]
        if in_question and np.isfinite(x) and np.isfinite(lpb[i]) and not any(_ordinary(x + 3 * k, lpb[i] + 3 * k)) \
                and not shares_ok(k):
            fits = [kk for kk in (-1, 0, 1) if all(_ordinary(x + 3 * kk, lpb[i] + 3 * kk)) and shares_ok(kk)]
            if len(fits) == 1:  # both ratios and the count absurd as placed, all ordinary after one 10^3 rescale
                k, ref_lr, ref_ls = fits[0], [], []  # the reference was on the wrong scale: restart from this row
        pending = []  # this row is placed: a run of unplaceable rows has to start again
        if np.isfinite(x):
            x = x + 3 * k
            if not BAND[0] <= x <= BAND[1]:
                blank[i] = True
                continue
            ref_lr.append(x)
        k_out[i] = k
        ref_ls.append(ls[i] + 3 * k)
    return k_out, blank


def fix_share_scale(df, sp):
    """Share counts are the one input scale.py cannot always settle from filings alone (a filer can report thousands for
    years, restate in units, and the restatement itself can be the wrong one). Price is the outside anchor: market cap /
    assets is steady for a company and never 10^3 off its own level, so a share count that jumps by ~10^3 together with
    that ratio is a unit error (_place_company). Everything is point-in-time: a row uses only earlier rows. A count that
    cannot be placed is blanked (NaN) rather than guessed. Returns (df, rows rescaled, rows blanked)."""
    df = df.sort_values(["cik", "date"], ignore_index=True)
    sf = split_factor(df.shares_filed, df.cik.to_numpy(), sp)
    # Step 1: a whole stretch of thousands-counts passes the assets band and looks steady (EVER, KRUS: market cap 0.7M vs
    # 91M assets). Price/book below PB_LOW does not exist for a listed company, so those rows are lifted before step 2.
    lpb = np.log10((df.shares * df.close * sf).where(df.shares > 0) / df.equity.where(df.equity > 0))
    up = np.ceil((PB_LOW - lpb) / 3).where(lpb < PB_LOW, 0).fillna(0).clip(0, 3)
    df["shares"] = df.shares * 10.0 ** (3 * up)
    n_pb = int((up > 0).sum())
    # Step 2: per company, in date order
    base = df.assets.where(df.assets > 0).fillna(df.equity.where(df.equity > 0))
    adj = (df.shares * sf).where(df.shares > 0)
    # Placeholder counts of a holding shell before a merger (100 or 1,000 shares on ~$1,000 of assets: BKR 2017, RBBN 2017,
    # TTGT 2024) look ordinary on both ratios because everything is tiny; no listed company is worth < MIN_MCAP.
    # (Counts tagged in thousands were already lifted by step 1, so they are not caught here.)
    shell = (adj * df.close < MIN_MCAP).to_numpy()
    adj = adj.where(~shell)
    ls = np.log10(adj).to_numpy()
    lr = np.log10(adj * df.close / base).to_numpy()
    lpb = np.log10(adj * df.close / df.equity.where(df.equity > 0)).to_numpy()
    k, blank = np.zeros(len(df)), np.zeros(len(df), bool)
    for _, idx in df.groupby("cik").indices.items():
        k[idx], blank[idx] = _place_company(ls[idx], lr[idx], lpb[idx])
    blank |= shell
    move = (k != 0) & ~blank
    df.loc[move, "shares"] = df.shares[move] * 10.0 ** (3 * k[move])
    df.loc[blank, "shares"] = np.nan
    return df, int(move.sum()) + n_pb, int(blank.sum())


def add_fwd_return(df):
    """ret_fwd = next month-end adj_close / this one - 1. NaN if the next month is missing (a gap is not a 2-month
    return) or either adj_close is not positive (yfinance's dividend adjustment breaks for huge special dividends)."""
    df = df.sort_values(["cik", "date"], ignore_index=True)
    nxt = df.groupby("cik").adj_close.shift(-1)
    nxt_date = df.groupby("cik").date.shift(-1)
    ok = (nxt_date == df.date + pd.offsets.MonthEnd(1)) & (df.adj_close > 0) & (nxt > 0)
    df["ret_fwd"] = (nxt / df.adj_close - 1).where(ok)
    return df


def drop_after_exit(df, members):
    """Remove rows dated after a company left the index: it was no longer a stock we could have picked. The month-end
    after its last snapshot stays, with its ret_fwd, because that snapshot was still the newest one known then."""
    last_seen = df.cik.map(members.set_index("cik").last_seen)
    current = df.cik.map(members.set_index("cik").current).astype(bool)
    return df[current | (df.date <= last_seen + pd.offsets.MonthEnd(0))].reset_index(drop=True)


def build(engine, first=FIRST, workers=8, ciks=None):
    info = universe.get_members(engine)  # every company ever listed in a snapshot, not only today's
    pm, sp = prices.read_prices(engine)
    ciks = sorted((set(info.cik.astype(int)) & set(pm.cik)) if ciks is None else ciks)
    dates = month_ends(first)

    f = history.build_history(ciks, dates, workers=workers)
    return merge(f, pm, sp, info, ciks, first)


def merge(f, pm, sp, info, ciks, first=FIRST):
    """Join fundamentals history `f` with month-end prices and splits (the second half of build; monthly.py runs the two
    halves as separate jobs). info = universe.get_members or to_refresh frame."""
    df = pm[pm.cik.isin(ciks) & (pm.date >= pd.Timestamp(first))].merge(f, on=["cik", "date"], how="left")

    df, filled = share_classes.fill(df, share_classes.load())
    print(f"  share counts taken from cover pages (several share classes): {int(filled.sum())} rows")
    df, n_fix, n_blank = fix_share_scale(df, sp)
    print(f"  share counts rescaled by price check: {n_fix} rows, blanked as unplaceable: {n_blank} rows")
    df["market_cap"] = df.shares * df.close * split_factor(df.shares_filed, df.cik.to_numpy(), sp)
    mc_ok = df.market_cap.where(df.market_cap > 0)
    for name, (num, den) in metrics.RATIOS.items():
        if "market_cap" in (num, den):
            df[name] = df[num] / mc_ok  # num is a base metric, den is market cap

    df = add_fwd_return(df)
    df = factors.add_price_factors(df, pm[pm.cik.isin(ciks)])  # all months: momentum and beta look back before `first`

    df = df.merge(info[["cik", "ticker", "sector"]], on="cik", how="left")
    df = drop_after_exit(df, info)  # last: ret_fwd and the price factors need the later prices
    return panel.mask_financials(df)


def carry_over(new, old):
    """Add the installed panel's rows of every company the new build does not have, as they are. A GitHub runner starts
    without stored prices, and Yahoo drops delisted companies, so the last panel is the only copy of their history.
    Returns (panel, CIKs carried over)."""
    gone = old[~old.cik.isin(new.cik) & ~old.cik.isin(universe.EXCLUDE)]
    if gone.empty:
        return new, []
    out = pd.concat([new, gone.reindex(columns=new.columns)], ignore_index=True)
    return out.sort_values(["cik", "date"], ignore_index=True), sorted(gone.cik.unique())


def save(df, path=PATH):
    df.to_parquet(path, index=False)


def load(path=PATH):
    return pd.read_parquet(path)


def coverage_by_year(df, cols=("roa", "cfa", "book_to_price", "market_cap", "roa_stability", "ret_fwd",
                               "size", "mom_12_1", "beta", "vol_12m", "ivol_12m", "roa_3y", "cfa_3y")):
    """Non-null % per metric per year, and average stocks per month: the Phase 2 'done when' view."""
    g = df.groupby(df.date.dt.year)
    out = pd.DataFrame({c: g[c].apply(lambda s: round(100 * s.notna().mean(), 1)) for c in cols})
    per_month = df.groupby("date").size().groupby(lambda d: d.year).mean().round(0)
    out.insert(0, "stocks/mo", per_month)
    return out
