"""Long-run academic premiums (Ken French's data library, 1963 on), the baseline regression.py shrinks toward.

The library includes delisted companies, which this project's panel does not. Its factors are built differently from ours
(long-short portfolios, not z-score slopes), so base() rescales them; read them as a rough prior.
load() reads the local copy and downloads it when missing; monthly.py calls refresh().
"""
import io
import os
import urllib.request
import zipfile

import numpy as np
import pandas as pd

PATH = "academic_factors.parquet"
URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/{}_CSV.zip"


def _table(name, section=None):
    """Monthly table from one of the library's CSV files, in percent. section = title line of the wanted block."""
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(URL.format(name), timeout=60).read()))
    lines = z.read(z.namelist()[0]).decode("latin1").splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip().startswith(section)) if section else 0
    head = next(i for i in range(start, len(lines)) if lines[i].startswith(","))
    rows = []
    for line in lines[head + 1:]:
        p = [x.strip() for x in line.split(",")]
        if not (p[0].isdigit() and len(p[0]) == 6):
            break  # the monthly block ends here
        rows.append(p)
    d = pd.DataFrame(rows, columns=["date"] + [c.strip() for c in lines[head].split(",")[1:]])
    d = d.set_index("date").astype(float)
    d.index = pd.to_datetime(d.index, format="%Y%m") + pd.offsets.MonthEnd(0)
    return d.where(d > -99)  # -99.99 marks missing


def refresh():
    """Download and store one column per factor, decimal per month, signed like our z-scores, plus rf (1-month T-bill) and
    mkt (US market minus rf)."""
    ff = _table("F-F_Research_Data_5_Factors_2x3")
    mom = _table("F-F_Momentum_Factor").iloc[:, 0]
    beta = _table("Portfolios_Formed_on_BETA", "Equal Weighted Returns -- Monthly")
    var = _table("Portfolios_Formed_on_VAR", "Equal Weighted Returns -- Monthly")
    risk = ((beta["Hi 20"] - beta["Lo 20"]) + (var["Hi 20"] - var["Lo 20"])) / 2
    out = pd.DataFrame({"quality_z": ff.RMW, "risk_z": risk, "size_z": -ff.SMB,  # size_z is high for BIG companies
                        "value_z": ff.HML, "momentum_z": mom, "rf": ff.RF, "mkt": ff["Mkt-RF"]}).dropna() / 100
    out.to_parquet(PATH)
    return out


def load():
    if os.path.exists(PATH):
        stored = pd.read_parquet(PATH)
        if "mkt" in stored:  # copies from before 2026-12-23 lack the market column
            return stored
    return refresh()


def above_market(A):
    """The factors minus beta x market. Beta at each month uses earlier months only; the first 120 are lost to it."""
    out = A.copy()
    for k in out.columns.difference(["rf", "mkt"]):
        beta = A[k].expanding(120).cov(A["mkt"]) / A["mkt"].expanding(120).var()
        out[k] = A[k] - beta.shift(1) * A["mkt"]
    return out.iloc[120:]


def base(coefficients, fcols, A=None):
    """(base, base_se): the long-run premium and its standard error per 1 z-score, for every month-end of coefficients.
    Each date uses only months up to that date. Units: multiplied by the volatility of our monthly premium over the
    volatility of the academic factor in the same months."""
    A = (load() if A is None else A)[fcols]
    mean = A.expanding(120).mean()
    se = A.expanding(120).std().div(np.sqrt(A.expanding().count()))

    ours = coefficients.dropna()[fcols]
    same_months = A.copy()
    same_months.index = same_months.index - pd.offsets.MonthEnd(1)  # our coefficient dated t earns month t+1
    ratio = ours.expanding(36).std() / same_months.reindex(ours.index).expanding(36).std()
    ratio = ratio.reindex(coefficients.index).ffill().shift(1)  # the coefficient dated t is not known at t

    dates = coefficients.index
    return mean.reindex(dates, method="ffill") * ratio, se.reindex(dates, method="ffill") * ratio
