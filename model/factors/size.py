"""Size: log market cap at the month-end (market cap = shares x close x splits since the share count's filing,
panel_history.build)."""
import numpy as np


def size(market_cap):
    return np.log(market_cap.where(market_cap > 0))
