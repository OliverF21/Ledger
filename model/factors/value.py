"""Value: inverse price ratios, so higher = cheaper (CLAUDE.md: book/price, earnings/price, operating cash flow/price,
not P/B or P/E). Negative earnings and book value stay as they are; they get low z-scores in Phase 4.

The denominator is market cap at the month-end, so these are computed in panel_history.build once prices are joined
(metrics.get_ratio takes market_cap from the caller for a single date).
"""

# name -> (numerator, denominator); "market_cap" is supplied by the caller
RATIOS = {
    "book_to_price":     ("equity", "market_cap"),
    "earnings_to_price": ("net_income", "market_cap"),
    "ocf_to_price":      ("cfo", "market_cap"),
}
