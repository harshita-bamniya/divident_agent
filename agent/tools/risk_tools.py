"""Agent tools: risk analysis."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from db import queries


def get_risk_metrics(entry_day: int, exit_day: int,
                     yield_bucket: str | None = None,
                     symbol: str | None = None) -> str:
    """
    Get risk metrics for a strategy or specific stock.
    entry_day: days before ex-date (negative)
    exit_day: days after ex-date
    yield_bucket: 'low', 'mid', 'high' or None
    symbol: specific stock symbol or None for all stocks
    Returns: VaR, max drawdown, worst-case return, percentile distribution.
    """
    if symbol:
        from db.loader import get_connection
        symbol = symbol.upper().strip()
        con = get_connection(read_only=True)
        row = con.execute("""
            SELECT
                COUNT(*) as n,
                AVG(gross_return_pct) as avg_return,
                STDDEV(gross_return_pct) as std_return,
                MIN(gross_return_pct) as worst_return,
                MAX(gross_return_pct) as best_return,
                AVG(max_drawdown_pct) as avg_drawdown,
                MIN(max_drawdown_pct) as worst_drawdown,
                PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY gross_return_pct) as var_5pct,
                PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY gross_return_pct) as q25,
                PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gross_return_pct) as q75
            FROM dividend_windows
            WHERE symbol = ? AND entry_day = ? AND exit_day = ?
        """, [symbol, entry_day, exit_day]).df()
        con.close()
        if row.empty or row["n"].iloc[0] == 0:
            return json.dumps({"error": f"No data for {symbol} with entry={entry_day}, exit={exit_day}"})
        return row.iloc[0].to_json(indent=2)

    metrics = queries.get_risk_metrics(entry_day, exit_day, yield_bucket)
    if not metrics or metrics.get("n", 0) == 0:
        return json.dumps({"error": "No data found. Run pipeline first."})
    return json.dumps(metrics, indent=2, default=str)


def get_drawdown_analysis(top_n_worst: int = 10) -> str:
    """
    Find the worst historical scenarios across all strategies.
    top_n_worst: number of worst events to return
    Returns the biggest losing events with stock, date, and context.
    """
    from db.loader import get_connection
    con = get_connection(read_only=True)
    df = con.execute("""
        SELECT symbol, ex_date, dividend_yield, yield_bucket,
               entry_day, exit_day,
               gross_return_pct, max_drawdown_pct,
               entry_price, exit_price
        FROM dividend_windows
        WHERE entry_day = -7 AND exit_day = 1
        ORDER BY gross_return_pct ASC
        LIMIT ?
    """, [top_n_worst]).df()
    con.close()
    if df.empty:
        return json.dumps({"error": "No data. Run pipeline first."})
    return df.to_json(orient="records", indent=2)
