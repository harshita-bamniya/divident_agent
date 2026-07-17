"""Reusable parameterised queries over the analytical DuckDB."""

import duckdb
import pandas as pd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection


def fetch(sql: str, params: list | None = None) -> pd.DataFrame:
    con = get_connection(read_only=True)
    try:
        if params:
            return con.execute(sql, params).df()
        return con.execute(sql).df()
    finally:
        con.close()


# ── Strategy queries ───────────────────────────────────────────────────────────

def get_strategy_performance(entry_day: int, exit_day: int,
                              yield_bucket: str | None = None,
                              sector: str | None = None) -> pd.DataFrame:
    filters = ["entry_day = ? AND exit_day = ?"]
    params = [entry_day, exit_day]
    if yield_bucket:
        filters.append("yield_bucket = ?")
        params.append(yield_bucket)
    if sector:
        filters.append("sector = ?")
        params.append(sector)
    where = " AND ".join(filters)
    return fetch(f"SELECT * FROM strategy_summary WHERE {where}", params)


def get_best_strategies(min_win_rate: float = 0.60,
                        min_sample: int = 30,
                        target_return: float = 2.0,
                        top_n: int = 20) -> pd.DataFrame:
    return fetch("""
        SELECT * FROM strategy_summary
        WHERE win_rate >= ?
          AND total_trades >= ?
          AND avg_return >= ?
        ORDER BY win_rate DESC, avg_return DESC
        LIMIT ?
    """, [min_win_rate, min_sample, target_return, top_n])


def get_all_strategies_ranked() -> pd.DataFrame:
    return fetch("""
        SELECT *,
               win_rate * avg_return / NULLIF(std_return, 0) AS composite_score
        FROM strategy_summary
        WHERE total_trades >= 30
        ORDER BY composite_score DESC
    """)


# ── Pattern / rule queries ─────────────────────────────────────────────────────

def get_discovered_rules(min_win_rate: float = 0.60,
                         min_sample: int = 30) -> pd.DataFrame:
    return fetch("""
        SELECT * FROM discovered_rules
        WHERE win_rate >= ? AND sample_size >= ?
        ORDER BY win_rate DESC, avg_return DESC
    """, [min_win_rate, min_sample])


# ── Stock-level queries ────────────────────────────────────────────────────────

def get_stock_dividend_history(symbol: str) -> pd.DataFrame:
    # Return one row per event (best window only) to keep payload small
    return fetch("""
        SELECT de.ex_dividend_date, de.dividend_amount, de.dividend_yield,
               de.dividend_type, de.yield_bucket,
               MAX(dw.gross_return_pct) AS best_return_pct,
               MIN(dw.max_drawdown_pct) AS worst_drawdown_pct
        FROM v_dividend_events de
        LEFT JOIN dividend_windows dw ON de.event_id = dw.event_id
        WHERE de.symbol = ?
        GROUP BY de.ex_dividend_date, de.dividend_amount, de.dividend_yield,
                 de.dividend_type, de.yield_bucket
        ORDER BY de.ex_dividend_date DESC
        LIMIT 20
    """, [symbol])


def get_stock_best_strategy(symbol: str) -> pd.DataFrame:
    return fetch("""
        SELECT dw.entry_day, dw.exit_day,
               COUNT(*) as n,
               AVG(dw.gross_return_pct) as avg_return,
               SUM(CASE WHEN dw.gross_return_pct > 0 THEN 1 ELSE 0 END)*1.0/COUNT(*) as win_rate,
               MIN(dw.max_drawdown_pct) as worst_drawdown
        FROM dividend_windows dw
        JOIN v_dividend_events de ON dw.event_id = de.event_id
        WHERE de.symbol = ?
        GROUP BY dw.entry_day, dw.exit_day
        HAVING COUNT(*) >= 3
        ORDER BY win_rate DESC, avg_return DESC
        LIMIT 10
    """, [symbol])


# ── Sector queries ─────────────────────────────────────────────────────────────

def get_sector_analysis(entry_day: int = -7, exit_day: int = 1) -> pd.DataFrame:
    return fetch("""
        SELECT de.sector,
               COUNT(*) as n,
               AVG(dw.gross_return_pct) as avg_return,
               MEDIAN(dw.gross_return_pct) as median_return,
               SUM(CASE WHEN dw.gross_return_pct > 0 THEN 1 ELSE 0 END)*1.0/COUNT(*) as win_rate,
               SUM(CASE WHEN dw.gross_return_pct > 2 THEN 1 ELSE 0 END)*1.0/COUNT(*) as pct_exceeds_2pct,
               MIN(dw.max_drawdown_pct) as worst_drawdown,
               STDDEV(dw.gross_return_pct) as volatility
        FROM dividend_windows dw
        JOIN v_dividend_events de ON dw.event_id = de.event_id
        WHERE dw.entry_day = ? AND dw.exit_day = ?
          AND de.sector IS NOT NULL
        GROUP BY de.sector
        HAVING COUNT(*) >= 20
        ORDER BY win_rate DESC
    """, [entry_day, exit_day])


# ── Risk queries ───────────────────────────────────────────────────────────────

def get_risk_metrics(entry_day: int, exit_day: int,
                     yield_bucket: str | None = None) -> dict:
    filters = "dw.entry_day = ? AND dw.exit_day = ?"
    params = [entry_day, exit_day]
    if yield_bucket:
        filters += " AND de.yield_bucket = ?"
        params.append(yield_bucket)

    row = fetch(f"""
        SELECT
            COUNT(*) as n,
            AVG(dw.gross_return_pct) as avg_return,
            STDDEV(dw.gross_return_pct) as std_return,
            MIN(dw.gross_return_pct) as worst_return,
            MAX(dw.gross_return_pct) as best_return,
            AVG(dw.max_drawdown_pct) as avg_drawdown,
            MIN(dw.max_drawdown_pct) as worst_drawdown,
            PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY dw.gross_return_pct) as var_5pct,
            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY dw.gross_return_pct) as q25,
            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY dw.gross_return_pct) as q75
        FROM dividend_windows dw
        JOIN v_dividend_events de ON dw.event_id = de.event_id
        WHERE {filters}
    """, params)

    return row.iloc[0].to_dict() if not row.empty else {}


# ── Top-N stock queries ────────────────────────────────────────────────────────

def get_top_stocks_by_metric(metric: str = "avg_return",
                              entry_day: int = -7,
                              exit_day: int = 1,
                              min_events: int = 5,
                              top_n: int = 15) -> pd.DataFrame:
    """
    metric: avg_return | win_rate | pct_exceeds_2pct | best_return
    """
    valid = {"avg_return", "win_rate", "pct_exceeds_2pct", "best_return"}
    if metric not in valid:
        metric = "avg_return"

    order_col = {
        "avg_return":       "avg_return",
        "win_rate":         "win_rate",
        "pct_exceeds_2pct": "pct_2pct",
        "best_return":      "best_return",
    }[metric]

    return fetch(f"""
        SELECT
            symbol,
            COUNT(DISTINCT event_id)                                            AS total_events,
            ROUND(AVG(gross_return_pct), 2)                                     AS avg_return,
            ROUND(MAX(gross_return_pct), 2)                                     AS best_return,
            ROUND(MIN(gross_return_pct), 2)                                     AS worst_return,
            ROUND(SUM(CASE WHEN is_profitable  THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate,
            ROUND(SUM(CASE WHEN exceeds_2pct   THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_2pct,
            ROUND(MIN(max_drawdown_pct), 2)                                     AS worst_drawdown
        FROM dividend_windows
        WHERE entry_day = ? AND exit_day = ?
        GROUP BY symbol
        HAVING COUNT(DISTINCT event_id) >= ?
        ORDER BY {order_col} DESC
        LIMIT ?
    """, [entry_day, exit_day, min_events, top_n])


# ── Ranking queries ────────────────────────────────────────────────────────────

def get_stock_scores() -> pd.DataFrame:
    """Pre-computed score for every stock based on best strategy performance."""
    return fetch("""
        SELECT
            de.symbol,
            de.sector,
            de.yield_bucket,
            COUNT(DISTINCT de.event_id) as total_events,
            AVG(dw.gross_return_pct) as avg_return,
            MEDIAN(dw.gross_return_pct) as median_return,
            SUM(CASE WHEN dw.gross_return_pct > 0 THEN 1 ELSE 0 END)*1.0/COUNT(*) as win_rate,
            SUM(CASE WHEN dw.gross_return_pct > 2 THEN 1 ELSE 0 END)*1.0/COUNT(*) as pct_exceeds_2pct,
            MIN(dw.max_drawdown_pct) as worst_drawdown,
            AVG(dw.max_drawdown_pct) as avg_drawdown,
            STDDEV(dw.gross_return_pct) as return_volatility,
            -- best entry/exit for this stock
            MODE() WITHIN GROUP (ORDER BY dw.entry_day) as modal_entry_day,
            MODE() WITHIN GROUP (ORDER BY dw.exit_day) as modal_exit_day
        FROM dividend_windows dw
        JOIN v_dividend_events de ON dw.event_id = de.event_id
        GROUP BY de.symbol, de.sector, de.yield_bucket
        HAVING COUNT(DISTINCT de.event_id) >= 3
        ORDER BY win_rate DESC, avg_return DESC
    """)
