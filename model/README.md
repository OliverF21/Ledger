# Monthly model

Scores US stocks and funds on quality, value, momentum, size and risk, and writes `data/ledger_model.json`. It never sees
anyone's portfolio. It runs on the 2nd of each month at 11:17 UTC (`.github/workflows/monthly-model.yml`), about an hour.

| Output | Where |
|---|---|
| Model file and dated scores | `data/ledger_model.json`, `scores/`, committed to `main` |
| Price and factor history | the pre-release `model-data`, one file per month, never deleted. It must stay a pre-release, or the app's updater breaks |

## Check a run

- Green, with one new commit, "Monthly model".
- `model-data` holds the new `panel_history_YYYY-MM.parquet`, and the latest release is still the app's.
- `scores/` has one new file and no changed ones. `as_of` in `data/ledger_model.json` is the last month-end.
- In the log of `merge`, read the example rows of changed market caps.

GitHub may start a run an hour or more late. If nothing has started by 15:00 UTC, press "Run workflow". Never run it by hand
otherwise: scores saved after their returns are known prove nothing.

## When it fails

| Step | Stops when |
|---|---|
| `universe` | the iShares download or its format fails |
| `facts` | under 98% of companies can be fetched from the SEC, or under 95% have facts |
| `prices` | under 95% of companies have Yahoo prices |
| `history_check.py` | the fast fundamentals code disagrees with the slow reference |
| `merge` | over 0.5% of rows are gone or changed, the newest month has under 95% of companies, or share counts are far from Yahoo's |
| `model` | one of its scripts fails |

- A download hiccup: run it again the same day.
- The 0.5% limit: the stored history is untouched. Read the printed rows and find the cause. Never raise a limit to get a green run.
- `toy_check.py`: a real bug. Fix the code, not the expected value.
- Never edit or backfill a file in `scores/`.

GitHub stops schedules in public repos after 60 days without activity, so keep the failure emails on.
