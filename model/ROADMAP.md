# Roadmap: from one-date panel to better portfolios

**Goal (owner, 2026-12-23):** improve portfolios people already hold, mostly VOO plus a few stocks. This folder is the model job;
the app does not use the new optimizer yet.

| Phase | What | Status |
|---|---|---|
| 1 | One-month panel | Done |
| 2 | History without survivorship bias | Partly: companies that leave are kept since 2026-10; the past needs a paid price source |
| 3, 3b | Price factors, data fixes | Done |
| 4 | First model: regression, premiums, expected returns | Done |
| 5 | Validation and the monthly run | Done once the first scheduled run (January 2, 2027) succeeds |
| 6 | Second model: return above VOO | Built. Ranks better, does not yet beat VOO |
| 7 | Portfolio tool | New design built, passes its own test |
| 8 | Live record, then Ledger | Record starts with the first scheduled run |

Phases 1 to 5 below are the record of how it was built. Their open items that still matter are repeated in Phase 8.

---

## Phase 1 — Harden the current panel

**Goal:** a full-universe panel for one month-end that you trust, with all definitional choices written down.

1. **Full run.** `panel.refresh_panel(cache.get_engine())` over 2,547 tickers (~10–20 min, SEC rate limit).
   Triage the `refresh_many` status table: group errors by type (`CompanyNotFoundError`, empty facts, parse errors).
2. **Coverage report.** Non-null % per column, overall and by sector. Target ≥ 90% for `roa`, `cfa`, `assets`,
   `market_cap`. List the worst 20 tickers per column and inspect a handful by hand (like CAT/AMT earlier).
3. **Definition decisions (yours):**
   - Debt: include lease liabilities (`OperatingLeaseLiability*`, `FinanceLeaseLiability*`)? MSFT is 40B without vs 129B with.
   - Net income tag order: put `NetIncomeLossAvailableToCommonStockholdersBasic` ahead of `ProfitLoss`
     so minority interest is excluded when `NetIncomeLoss` is missing (CAT, AMT)?
   - Equity: parent-only (current) vs including minority interest (KO gap).
   - Financials (banks, insurers, ~460 stocks): CFO and debt/assets are not meaningful for banks. Options:
     exclude financials from quality, use sector-neutral z-scores, or drop them from the universe. Common
     practice in academic work is to exclude them.
   - Berkshire-style holdouts (no undimensioned debt/share tags): accept NaN, or add a yfinance fallback.
4. **Spot-check.** Extend `roa_check.py` to `cfa`, `debt_to_assets`, `book_to_price`; run on ~20 random
   universe tickers, not just the hand-picked sample.
5. **Document** the chosen definitions in CLAUDE.md (and update its Architecture section for the new modules).

**Done when:** coverage targets met, decisions recorded, spot-check shows no unexplained mismatches.

---

## Phase 2 — Survivorship-free history (critical path)

**Status (2026-10-08):** price source chosen = yfinance only (so NOT survivorship-free yet; steps 2 and 4's delisting
returns are open). Done: CIK keying (3), monthly prices/splits tables (4), fast history rewrite (5), `panel_history.parquet`
(6) and the t -> t+1 return (7). Open: historical universe (iShares `asOfDate` endpoint is dead), delisted names, delisting returns,
and the "known delisted company" spot-check. Everything still open needs prices for delisted companies, so it waits on
step 1; the EDGAR side is ready (delisted filers still have facts by CIK).

**Cost of staying yfinance-only:** not just inflated backtest levels. The missing names are mostly failures (small,
unprofitable, volatile), so the survivors in those groups look better than the groups were: the **quality** and
**low-volatility** premiums come out understated and the **size** premium overstated. Read those premiums' *direction*
with care, not only their level.

**Goal:** a monthly panel for ~2010–2026 whose universe at each date is what you could have known then,
plus each stock's next-month return. Needed because premiums use a rolling 60-month window and you need
years beyond that to test them.

1. **Decide the price source (yours, first).** Delisted stocks are the problem: yfinance mostly drops them.
   - *yfinance only:* free, but backtests are survivorship-biased (overstates returns, especially for small/weak firms).
   - *Paid EOD vendor with delisted coverage* (e.g. Tiingo, EODHD, Norgate): moderate monthly cost; check current pricing and delisted coverage before choosing.
   - *CRSP via WRDS:* gold standard incl. delisting returns; usually only via a university affiliation.
2. **Historical universe.** Options, in order of preference:
   - iShares historical holdings files by date (the older download endpoint accepted an `asOfDate=` parameter;
     verify it still works). Backfill semiannual snapshots into `universe_membership` (schema already supports many snapshots).
   - Rules-based fallback: every EDGAR 10-K/10-Q filer, rank by point-in-time market cap, keep the top ~3,000,
     with a liquidity filter (needs volume from the price source).
   - **Going forward (cheap, start now):** run `universe.refresh_universe` monthly instead of semiannually. Every
     snapshot is kept in `universe_membership`, so a genuinely point-in-time universe accumulates from today on; in
     five years the latest 60-month premium window is survivorship-free without a vendor.
     Done 2026-12-22: companies that leave keep their prices and panel rows (`universe.get_members`,
     `prices.keep_stored`, `panel_history.carry_over`; `keep_check.py`). Delisting returns are still not modelled.
3. **Key by CIK, not ticker** (done: facts, prices and panels are keyed by CIK; `Company(cik)` works in edgartools).
   Deferred until a vendor is chosen: a dated CIK↔ticker map for prices. Today a reused ticker splices another
   company's prices into a CIK (CHRD 2020); that touches ~1-5 rows and Phase 4's return winsorizing neutralises it.
4. **Prices + returns tables** in SQLite (done, `prices.py`): month-end rows only, `(cik, date, close, adj_close, volume,
   vol_12m, ivol_12m)` plus a small `splits` table. Daily bars are downloaded, used for anything that needs daily data
   (the 252-day volatilities; add future daily-based metrics the same way), then discarded: no daily rows are stored
  . Monthly total returns come from month-end `adj_close`, which already includes dividends.
   Open: delisting returns. Use the vendor's if available; otherwise a documented convention (e.g. −30% for
   performance-related delistings, after Shumway 1997).
5. **Speed rewrite of metrics.** Today each date recomputes `pit()` and quarterly series from scratch;
   120 dates × 2,500 stocks × `rolling_stability` would take hours. Instead compute, per ticker, one
   "known-at" history of each metric (value + the filing date it became public), then `pd.merge_asof`
   it onto all month-ends in one pass. Same point-in-time guarantee, ~100× faster.
6. **History storage.** ~300k rows is too much to rebuild per analysis. Store as `panel_history`
   (SQLite or a Parquet file; `pyarrow` is installed), rebuildable from the fact cache.
   This deliberately extends the earlier plan, which kept history only in memory.
7. **Align the target:** row at month-end *t* gets the return from *t* to *t+1*.

**Done when:** monthly panel 2010–2026, universe ~3,000 per date incl. later-delisted names, return coverage ≥ 95%,
and a spot-check that a known delisted company (e.g. a 2010s bankruptcy) appears before and disappears after.
Met: the 2010–2026 panel and return coverage (~100% in complete years). Not met: ~3,000 names per date (1,418 in 2010,
2,532 in 2026, all of them today's constituents) and the delisted-company spot-check; both need step 1.

---

## Phase 3 — Remaining factors and variants

**Status (2026-10-08):** done. All columns are built, one module per factor in `factors/` (quality, value, size,
momentum, risk), and validated: market proxy vs IWV ETF corr 0.998, momentum exact vs yfinance, beta within ~0.05,
volatility identical to an independent calculation, z-scores mean 0 / std 1 for all 16 columns at 2026-09-30.
`op_roa` (73% coverage) and `gross_prof` (38%: many filers report no gross profit) came with the 3b refetch and have
not been compared with an outside source. The parquet stays float64 (~52 MB); a smaller published copy should drop
columns, not precision. `vol_12m` and `ivol_12m` correlate 0.99: use one in Phase 4.

**Goal:** every factor CLAUDE.md lists exists as raw columns in the history panel.

1. **Size:** `log(market_cap)` (already have market cap). Column `size`.
2. **Momentum:** cumulative return from *t−12* to *t−1* (skip the latest month, the standard short-term-reversal adjustment).
   Column `mom_12_1`.
3. **Risk:** beta from 60 monthly returns vs a market proxy (cap-weighted universe return, weights at *t−1*), min 24 months
   (column `beta`, from 2012); total volatility from 252 daily returns; idiosyncratic vol = residual std of the daily
   regression on the IWV ETF (columns `vol_12m`, `ivol_12m`). Volatility is computed in `prices.fetch_monthly` while the
   daily download is in memory, so no daily rows are stored. Expect a negative premium (low-vol anomaly).
4. **Quality variants** (registry entries): 3-year averages of ROA/CFA (done: `roa_3y`, `cfa_3y`, all 3 years required),
   operating ROA (`OperatingIncomeLoss`), gross profitability (`GrossProfit` / assets). The last two need new tags,
   so they come with the Phase 3b refetch. Kept as alternate columns for Phase 5 to compare.
5. **Value check:** negative earnings and book value stay as-is (they get low z-scores), don't drop them.

**Done when:** all columns present with coverage stats per date; momentum/beta/vol spot-checked against an independent
yfinance computation for a few names; the market proxy tracks the IWV ETF.

---

## Phase 3b — Fixes before Phase 4

**Status (2026-10-08):** items 1-6 built; facts refetched (2,546/2,546, ~15 min, cache 245 -> 313 MB); full panel rebuilt
and installed as `panel_history.parquet` (2026-10-08; the previous centered build is kept as
`panel_history_old_centered_2026-10-08.parquet`). Validation vs the previous panel at 2026-09-30, non-financials:
- debt exactly 0: 558 -> 76; missing: 53 -> 389 (unknown is now NaN, not "debt-free"); all review cases fixed
  (TMUS 0.03 -> 0.41, BAX 0.04 -> 0.52, MIRM/OLP/AKAM/RHP/CCS 0 -> 0.3-0.7); `roa_check --random 20` debt matches
  yfinance on 13 of 14 (CVX 12.9% vs 11.2%: combines June short-term with December long-term debt).
- equity / net income changed > 5% on 0.6% of rows; KKR equity no longer flips (one quarter on the inclusive tag,
  2023-09, by the stale-fallback rule); net income newly present in 6,859 rows.
- `history_check`: 0 mismatches over 8,160 values after the refetch.
- share cleaning: the only market cap differing > 2x is TEM (26 rows, now correct: $4.9B -> $14.7B instead of 1/1000).
  Debugged along the way: ENSG (first counts 1,000x high), BRCC and TEM (1,000x low), UI (buybacks, P/B ~7,600),
  ALOY (shell quoted at ~1,000x assets), AIG 2010 (distressed: 0.4% of assets), shell placeholders (BKR, RBBN, TTGT).
- **Decided (2026-10-08): point-in-time cleaning installed** (option 1 below). ~430 rows (0.1%) differ in blank vs present. The point-in-time version is better on some
  (MOG-A 2012-13 restored, VTRS) and worse on others: newly present junk (LIN 2018 $4M placeholder, TRIP 2011-12 $35M,
  AI 2021-22 $160M, IHRT $18M: placeholder or single-class counts) and newly blanked good rows (HOV 2014-18, SPG
  2014-01/02, EVER, CHWY 2019-20). The centered version got these right by seeing the future. Options: (1) install the
  point-in-time version and document these as known limits (recommended: no look-ahead, Phase 4 winsorizes);
  (2) keep the centered version (look-ahead; TEM stays 1/1000 unless excluded); (3) one more guard for multi-class and
  placeholder counts (each round so far surfaced new edge cases). The rows listed above are the known limits of the
  installed panel; Phase 4's per-date winsorizing bounds their effect.
- `sharecheck.py` on the installed panel (2026-10-08): 2,462 of 2,462 compared, 0 flagged (> 10^2). Largest gaps are
  multi/single-class counts (IHRT, MIR, BATRA, CENT, LILA) and CTVA (0.82 decades: Yahoo records a 6.665 "split" on
  2026-10-01, after the panel's last date; recheck CTVA's market cap and return when 2026-10 is added).
- Still optional: lift `universe.EXCLUDE` for RPAY (needs a price refresh to fetch RPAY again).

**Goal:** the exposures that feed the regressions are not biased in one direction. Found in the 2026-10-08 bug review
(each item was reproduced against the cache; numbers are from that review).

1. **Debt = 0 instead of missing** (`metrics.debt_snapshot`). 560 of 2,034 non-financials have debt exactly 0, and roughly
   130 of them carry real debt (convertibles, secured notes, or tags that went stale: RHP, CCS, AKAM). They land at the
   "safest" end of the safety pillar. Return NaN when all debt tags are stale or absent; keep 0 only for a reported zero.
   Widen `fq.DEBT_TAGS` (convertible notes, `SecuredDebt`, `NotesPayable`/`LongTermNotesPayable`, `LineOfCredit`,
   `DebtInstrumentCarryingAmount`, `DebtLongtermAndShorttermCombinedAmount`).
2. **Debt drops the 10-K's long-term balance after a 10-Q** (`debt_snapshot` keeps only the newest period end). ~20 names
   a month are understated by > 5pp of assets (TMUS 2.9% vs 40.9%), the same filers every year. Build debt per component
   (noncurrent, current portion, short-term borrowings), each from its newest fresh period end, never adding a combined
   tag on top of a part already counted. Check `ShortTermBorrowings` that already includes current maturities (YUM).
3. **Tag choice flips to minority-inclusive values** (`fq.pick_tag`). If the inclusive equity / `ProfitLoss` tag has a
   newer period end, it wins (KKR equity 19B -> 52B -> 20B). Prefer the first tag whenever it is fresh. No refetch needed.
4. **One facts refetch** for items 1 and the Phase 3 variants (`OperatingIncomeLoss`, `GrossProfit`), then rebuild.
5. **Point-in-time share cleaning** (`panel_history.fix_share_scale`, `drop_bad_shares`). Centered rolling medians use
   future rows; RPAY showed this can spread one bad filing back over years. Judge each row against past rows only and
   treat an exact 10^3 step with no split as an error on the new side. Built as `panel_history._place_company`
   (`drop_bad_shares` removed); it handles RPAY on its own, so `universe.EXCLUDE` could be lifted. The centered
   version is kept in the session scratch dir for comparison only.
6. **Lower priority, logged:** cache dedupe keeps a value's earliest filing, so a value restated A -> B -> A ends as B
   (0.6% of keys, rarely in fresh periods); `fq.load_full` skips the fallback when the facts feed is empty (rescues none
   of today's 67 empty names: mostly 20-F filers).

**Done when:** debt zeros are explained (reported zeros only), the debt spot-check in `roa_check.py` passes on random
names, `pick_tag` no longer flips for KKR/OI, and the yfinance share check (Phase 5) finds no 10^3 mismatch.

---

## Phase 4 — The model (recommended for you to write)

**Goal:** expected returns for every stock at the latest date. Short code, high learning value.
`scipy`/`statsmodels` aren't installed: numpy is enough, and writing Newey-West by hand is a good exercise.

1. **`zscore()`**: per date, clip at the 1st/99th percentile, then `(x - mean) / std`. Apply with
   `df.groupby("date")[col].transform(zscore)`, or `["date", "sector"]` for sector-neutral. This applies to every
   metric that feeds a composite or the regression, across the whole universe; it is the baseline (z = 0 = the
   equal-weighted average stock) that holdings are later scored against. Check lumpy metrics after z-scoring (27% of
   names share debt = 0); if a distribution stays lopsided, a rank-to-normal score is the fallback.
   **Returns are not z-scored:** `ret_fwd` is only clipped at the 1st/99th percentile per date (step 4), so premiums
   stay in % per month.
2. **Sign dict:** e.g. `{"roa": +1, "cfa": +1, "debt_to_assets": -1, "roa_stability": -1, ...}`.
3. **Composites:** quality = mean of the 3 pillars (each pillar = mean of its z-scored metrics, skipping NaNs),
   then re-z-score; value likewise. Decide a minimum (e.g. ≥ 2 of 3 pillars present).
4. **Monthly cross-sectional OLS:** for each date, `r(t+1) = a + Σ b_k · z_k + e` via `np.linalg.lstsq`.
   Store one row of coefficients per month, including the intercept `a`. **Winsorize `ret_fwd` per date at 1/99 first:**
   OLS chases extreme returns on the y-side, which clipping the exposures cannot fix (CHRD's +30,991% month alone moves
   the 2020-10 ROA slope from -0.06 to -0.92 and the 197-month mean by ~50%).
5. **Premiums:** rolling 60-month mean of each `b_k`. Newey-West standard error with lag ≈ 4–6;
   t-stat = mean / NW se.
6. **Shrinkage:** `premium_used = λ · premium + (1 − λ) · baseline` (baseline 0 or long-run mean);
   start simple, e.g. λ = 0.5, or tie λ to the t-stat. Not optional for this project: the ledger model's optimizer
   amplifies noise in expected returns.
7. **Expected return:** `E[r_i] = ā + Σ premium_k · z_ik` at the latest date, where `ā` is the rolling mean of the
   intercept, so the level is a real monthly return (an optimizer needs levels, not just ranks). Save as a table.

**Claude's role:** review each function, check against a tiny hand-computed example.

**Status (2026-12-21): steps 1-7 done.**
- Step 6: λ = min(1, log1p(|t|)/log 3), t = 60-month NW t-stat; premium = λ · 60-month mean + (1 - λ) · long-run mean.
- Step 7: `regression.py` writes `expected_returns.parquet` (ex-ante E_r per stock from 2013-01) and `coefficients.parquet`.
- The 5-stock x 3-month hand check is `toy_check.py` and it matches.
- Open for the owner: λ reaches 1 at |t| >= 2, so size gets no shrinkage (cap λ, or shrink toward 0?).

**Progress notes for steps 1-5:**
- [z_score.py](z_score.py): `z_score()` (clip 1/99, then standardize) applied per date with
  `df.groupby("date")[col].transform(z_score)` to the 11 raw metrics, giving `*_z` columns; `debt_to_assets_z` and
  `roa_stability_z` sign-flipped (lines 22-23). Importing it loads the panel and runs the loop (side effect).
- [factor_z.py](factor_z.py): builds factor columns `quality_z`, `risk_z`, `size_z`, `value_z`, `mom_12_1_z`.
  Quality = mean(`roa_z`, `cfa_z`, `mean_safety`) with `mean_safety` = mean(`roa_stability_z`, `debt_to_assets_z`);
  risk = mean(`beta_z`, `vol_12m_z`); value = mean of 3 price ratios; size and momentum pass through (already z-scored
  per date). Each composite is re-z-scored **per date**. Blocks merge on `["date","cik"]` (every block keeps `ticker`; the merge drops it
  from the right-hand side so it appears once); `(date, cik)` and `(date, ticker)` are both unique today, but CIK is the reliable key (ticker reuse).
  Output `factors`: 391,752 rows = `df`; every `*_z` column has mean 0, std 1 in every month.
- Review findings fixed: (1) `drop` of a nonexistent column; (2) quality averaged `roa_stability_z` instead of
  `mean_safety`; (3) **calling `z_score()` on a bare composite pools all months** (needs `groupby("date")`, and a
  column to group on, so compute `*_raw` first); (4) NaN: `.mean(axis=1)` skips NaN so banks (`cfa` NaN) keep a quality
  score from the remaining pillars; plain `a + b + c` would NaN them; (5) `Series.mean(axis=1)` crashes; (6) dropping
  the column just re-z-scored.
- Since then (matches the code): `factor_z.py` writes `momentum_z` (not `mom_12_1_z`, factor_z.py:31-32) and already drops
  the leftover metric z-columns (`roa_z`, `cfa_z`, `beta_z`, `vol_12m_z`, factor_z.py:37). [regression.py](regression.py)
  merges `ret_fwd` on `["date","cik"]` (line 7) and covers steps 4-5 (lines 9-54): `ret_fwd` winsorized per date at 1/99,
  monthly OLS with `np.linalg.lstsq` (needs >= 100 valid stocks), rolling 60-month premium (min 36), and Newey-West t-stats
  on the last 60 months (`nw_se`, L=4; lag terms corrected to `2 * w * gamma_lag / T` on 2026-12-21).
- Open: the risk sign is not flipped (left to the regression premium, expected negative); a minimum-pillars rule for
  composites (step 3) is not decided; `SettingWithCopyWarning` on the `df[[...]]` slices (add `.copy()`).

**Done when:** a monthly coefficient table, premium table with NW t-stats, and an expected-return column exist,
and a hand-checked example on 5 stocks × 3 months reproduces the code's numbers.

---

## Phase 5 — Validation and monthly operation

**Goal:** know whether the model predicts anything, then run it every month without babysitting.

1. **Information coefficient:** Spearman rank correlation of each factor (and each variant) with next-month return,
   per month; report mean IC, IC t-stat, IC information ratio.
2. **Quintile portfolios:** equal- and value-weighted; Q5−Q1 spread per month and cumulative.
3. **Turnover:** share of each quintile replaced month to month (cost proxy).
4. **Regime stability:** premiums by subperiod (e.g. pre/post-2020, up/down markets); rolling-premium charts
   (`matplotlib` needs installing).
5. **Multicollinearity:** correlation matrix of composites (value vs quality, size vs low-vol), VIFs.
6. **Variant comparison:** annual vs 3-year-average quality, net-income vs operating ROA; keep the higher-IC version.
7. **Out-of-sample test:** regress realized returns on the model's *ex-ante* expected returns; slope near 1 is the goal.
8. **Operations:**
   - monthly job for `refresh_panel` + expected returns, with a log file: launchd on a laptop, or a scheduled GitHub
     Actions / VPS job that persists `edgar_cache.db` between runs;
   - monthly `refresh_universe` (not semiannual: each snapshot builds the point-in-time universe, Phase 2 step 2);
   - before installing a rebuilt panel, compare it with the installed one (market cap > 2x, newly blank or present):
     every share-cleaning change so far surfaced a new edge case on the full rebuild (ENSG, UI, AIG);
   - after each rebuild, compare every company's latest share count with yfinance `sharesOutstanding` and stop on a
     10^3 mismatch (this is how RPAY was confirmed; 510 companies take a few minutes). `refresh_prices` already refuses to
     replace the price tables when a run covers < 95% of the stored companies;
   - publish only the parquet to users; the SQLite cache stays on the build machine;
   - legacy files (`quality.py`, root `value.py`, `sql_connection.py`, `2.py`, `edgartools_test.py`) are already removed;
   - keep CLAUDE.md in step with the tree (rewritten 2026-12-21).

**Progress (2026-12-21):** steps 1-7 run in `validation.py` (~45 s, charts in `results/`). Step 8's run script is
`monthly.py`; its gates were tested on the two tracked parquets and its full flow with the build and Yahoo steps stubbed.

First results, 2010-01 to 2026-08, 200 months. Read directions, not levels (survivorship bias). t = Newey-West.

| Factor | Mean IC | IC t | IC IR (ann.) | EW Q5-Q1 / month | t | VW Q5-Q1 / month | t | Regression premium t (last 60 months) |
|---|---|---|---|---|---|---|---|---|
| quality | 0.019 | 2.9 | 0.68 | -0.33% | -1.1 | +0.45% | 2.0 | 0.3 |
| risk | -0.014 | -1.0 | -0.24 | +0.72% | 1.6 | +0.87% | 1.7 | 0.9 |
| size | 0.004 | 0.4 | 0.10 | -0.79% | -3.0 | -0.48% | -1.9 | -3.2 |
| value | 0.014 | 1.3 | 0.36 | -0.13% | -0.4 | -0.36% | -0.9 | -0.3 |
| momentum | 0.015 | 1.9 | 0.38 | +0.28% | 1.2 | +0.39% | 1.0 | 1.3 |

- **IC and spreads disagree in sign** for quality, risk, size and value. IC uses ranks (the typical stock); spreads and
  OLS use means (a few big winners). Smallest quintile: mean return 1.90% a month, average median 0.87%; largest: 1.12%
  and 1.03%. So the size premium comes from a small group of big winners, which is where survivorship bias is strongest.
- **Out of sample:** slope 0.65 (t vs 0: 1.7, t vs 1: -0.9, 164 months). Right sign, but too noisy to tell from 0 or 1.
  The top E_r decile earned 1.99% a month against 1.08-1.45% for the others; the bottom decile did not underperform
  (1.23% against a predicted 0.75%).
- **Regimes:** risk pays +1.12% per z in up months and -1.72% in down months, so it behaves like market exposure. Nearly
  all of its Q5-Q1 comes after 2020. The size coefficient is negative both before and after 2020.
- **Collinearity:** not a problem. Highest VIF 1.8 (quality); value vs quality correlation 0.21, size vs risk -0.33.
- **Turnover per month:** momentum ~22%, value 8-10%, quality, risk and size 3-7%.
- **Variants, same rows:** `op_roa` beats `roa` (IC 0.021 vs 0.018, t of the difference 1.8) but covers 64% of rows against
  85%. `roa_3y` and `cfa_3y` are no better than the annual versions (t 1.1 and 0.4). No strong case to switch.

Open:
- first full run of the monthly job on GitHub Actions, then merge it to `main` so the schedule starts;
- a definition change (new tags) can trip the 0.5% gate on purpose: the 2026-10-08 switch filled in `roa` on 1.7% of rows
  (market cap changes were 0.1%). Read the printed rows and install by hand in that case.

**Done when:** a short results page (IC table, quintile chart, premium t-stats) exists and the monthly job has run once unattended.

---

### Update 2026-12-22
- **Shrinkage:** premiums now shrink toward long-run academic averages, weighted by certainty. Rank IC of `E_r` went from
  -0.015 (t -1.5) to 0.017 (t 2.0), top 10% minus average from +0.62% (t 2.0) to +0.43% a month (t 2.9). Out-of-sample slope
  0.21 (t 0.6): the ranking helps, the size of the gaps is too large.
- **Portfolio test** (`portfolio_test.py`, top 50, 2013-01 to 2026-08, after 0.2% costs): Markowitz weights (Ledger's logic)
  return 16.0% a year at 23.4% volatility, Sharpe 0.68; equal weights 0.72; the cap-weighted market 0.89. No alpha (t 0.2).
- **Where the signal is weak:** IC 0.033 in the smallest third, 0.010 in the largest; the lowest-ranked 10% does not
  underperform, which fits the missing failed companies.
- **Market value instead of book value** in quality or value: no gain in either composite.
- **The bar is VOO** (`voo_test.py`, pass rule in its docstring): most holders have VOO plus a few stocks. 100% VOO: Sharpe
  0.93; 60% VOO + 15 stocks as held 0.87; with the model's better half 0.85. Among the 1,000 largest stocks, after removing
  beta x VOO, `E_r` has IC -0.003 (t -0.3): no help yet.
- **Asset growth and share issuance** (12-month change, flipped): neither passes. Growth: IC 0.00 alone. Issuance: IC 0.021
  alone in large stocks (t 3.2), but adding it moves the model's IC by 0.002 (t 1.7). Not added.
- **Fitting on returns above beta x VOO** (betas from past data, pulled toward 1; academic averages adjusted the same way):
  IC in the 1,000 largest stocks -0.003 -> 0.044 (t of the gain 3.7), best minus worst fifth +0.71% a month (t 2.7), holds before
  and after 2020. Fails the Sharpe rule: 0.92 against VOO's 0.93. For the 60/40 holder at equal risk: +0.6% a year (t 1.5).
  Nearly all of it is the risk factor turning negative (calm stocks): risk alone IC 0.054, the other four 0.002 (t 0.2).
  Not in `regression.py` yet: owner's decision.
- **Monthly job:** split into jobs on GitHub Actions, history about 9x faster. First full run of the adjusted version: open.

## Phase 6: Second model, return above VOO

Runs next to the first model, whose `E_r` is unchanged. Same five factors, monthly regressions, 60-month premiums and academic
shrinkage. Three differences: the target is return minus beta x VOO, stocks are weighted by sqrt(market cap), and value drops
book/price.

**Rule, fixed before the test:** pass = ranks better than the first model with t >= 2, **and** its portfolio beats 100% VOO on Sharpe.

Results 2014-01 to 2026-08 (`voo_test.py`; 1,000 largest stocks; 60 sample portfolios of 60% VOO + 15 stocks, set once a year, after costs):

| | Rank IC (t) | Gain over first model, t | Best minus worst fifth, a month | Sharpe, optimized |
|---|---|---|---|---|
| First model | -0.003 (-0.3) | | 0.16% | 0.86 |
| **Second model** | **0.048 (4.2)** | **3.4** | **0.82%** | 0.85 |
| Second model, equal-mix anchor | 0.046 (4.5) | 3.7 | 0.81% | 0.86 |
| 100% VOO | | | | 0.86 |
| Portfolios as held | | | | 0.81 |

- **Verdict: FAIL on the second part.** It ranks stocks well, but portfolios built on it only match VOO.
- The academic anchor stays: the equal mix is no better in either part.
- Most of the gain comes from favoring calm stocks, which shows up only after removing beta.
- About 40 variants were compared on this same history, so expect live results to be weaker.

**Can scores replace expected returns?** Nearly. Max-Sharpe weights do not change when every excess return is multiplied by the same
number, so exact returns are not needed. A meaningful zero and the size next to the market's return are, and `alpha` supplies both.

**Tried and rejected, do not retry without new data:** sector-neutral scores, momentum / volatility, sector momentum, operating ROA,
gross profit, asset growth, share issuance, market value in place of book value.

**Left to try, at most three, one at a time, same rule:** momentum net of beta, earnings surprise, shareholder yield in value.

**Share counts:** companies with several share classes had no market cap (Visa, Berkshire, Tyson, 235 in all).
`share_classes.py` now reads them from the filing covers. This closes 6,884 gaps and reaches the panel with the next monthly build.

**Side project, stock picks (`alpha_picks.py`): FAIL.** Alpha = `E_r` - (cash + beta x academic premium), VOO at 0. The top 25 above
$1 billion, held a year, 2014-2026: 0.4% a year beyond beta (t 0.1), Sharpe 0.52 against 0.85 for VOO. Lists of 25 to 200 and a
$10 billion minimum do not pass either (best t 1.0). The ranking does sort stocks (rank IC 0.036, t 4.0), but low beta alone does it
better (0.046), and most of the gap comes from the worst fifth, not the best. Not used by the model, portfolio tool or Ledger.

**Bottom-fifth warning flag for held stocks: FAIL.** Rule set beforehand: flagged stocks must trail the others beyond beta with
t <= -2, and moving them to VOO must beat moving the same number of random holdings. Held a year, real returns, 2014-2026: gap -1.5%
a year above $1 billion (t -0.6), -2.8% among the 1,000 largest (t -1.4), -2.4% among the 200 largest (t -1.0). In 150 books of half
VOO and 12 stocks: Sharpe 0.751 as held, 0.788 flagged to VOO, 0.775 random to VOO. Most of the gain is simply owning more VOO.

## Phase 7: Portfolio tool

**Design, chosen by the owner (2026-12-24).** VOO is a share you set by hand, and every S&P 500 fund (SPY, IVV) counts as VOO. Only the single stocks are optimized around it (highest Sharpe).
Expected return = cash + beta x the market's premium since 1963 (7.2% a year) + factor tilt, never past returns. At most 10% in one
company, counting what is inside funds. Other funds stay as they are. Crypto is left out completely. Risk matrix: Ledger's own.

**Test (`mix_test.py`): PASS.** Rule set beforehand: at 50% VOO, a higher Sharpe than the same stocks as held in most portfolios, and lower
swings. 1,200 portfolios of 12 random stocks, a year each, 2014-2025, after costs:

| VOO share | Sharpe held -> optimized | Yearly swings | Better in |
|---|---|---|---|
| 0% | 0.59 -> 0.62 | 18.3 -> 16.6% | 57% |
| 50% | 0.74 -> 0.76 | 15.7 -> 15.0% | 64% |
| 75% | 0.80 -> 0.81 | 15.0 -> 14.7% | 60% |
| 100% | 0.85 | 14.7% | |

- This is a different question from Phase 6: it compares with the stocks as held at the same VOO share, not with 100% VOO, which is still best.
- **The tilt adds almost nothing yet** (Sharpe +0.002 over beta alone). The gain is mostly lower risk.

**Also tested, so nobody repeats it:**
- *Risk matrix:* a plain one against Ledger's: Sharpe 1.054 and 1.047 on daily data (t 1.5). Kept Ledger's. Its concentration penalty does help
  (1.047 against 0.970, t 3.1).
- *Beta:* five years of monthly returns pulled toward 1 misses the next 3 years' beta by 0.38, unpulled by 0.42. Kept. Beta worked back from
  `E_r` is useless (miss 1.41).
- *Industry limits:* 15% or 20% caps cut swings by 0.1 to 0.2 points in concentrated portfolios and nothing in mixed ones. So industries are a
  warning, not a limit.
- *Industry labels:* the 49 Fama-French groups tie stocks together better than the 11 sectors (correlation left after the market 0.23 against 0.14).

Files: `optimizer.py` (the engine Ledger copies), `portfolio.py`, `model_file.py`, `industries.py`, `mix_test.py`.

## Phase 8: Move everything into Ledger

Goal: the January 2 run happens in the public Ledger repo.

| Step | Status on 2026-12-24 |
|---|---|
| 0. Owner: secret `SEC_CONTACT` in Ledger, rules on its `main` | open |
| 1. Copy the job to Ledger's `model/`, dry run, switch over by December 31, 18:00 UTC | workflow written (`monthly-model.yml`), not yet run on GitHub |
| 2. Check the January 2 run | waiting for 1. If 1 is late, the job here runs that day as before |
| 3. New optimizer in the app | engine ready, app unchanged |

- **Everything moves, the price history too** (owner's decision). It is one file a month in the pre-release `model-data`, not in git, which would grow by 56 MB a month.
- **One job instead of eight,** about an hour. Simpler: nothing to pass around, and no extra token.
- `live_record.py` saves every version's scores to `scores/YYYY-MM.parquet` before the returns are known, never overwrites a file, and grades
  past months. This is the only test without hindsight. Expect years, not months, before the averages mean much.
- The model goes to Ledger although Phase 6 did not pass (owner's decision). The app must say how small the tilt's effect is.

**Open:** no score for Costco, PepsiCo, AutoZone and Kroger (likely cause: 12 and 16 week quarters); a paid price source for companies that failed; the double-counted debt noted in CLAUDE.md.
