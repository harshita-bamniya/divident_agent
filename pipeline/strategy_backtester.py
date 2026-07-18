"""
Strategy Backtester — aggregates dividend_windows into strategy_summary.

Groups all trades by (entry_day, exit_day, yield_bucket, sector) and
computes win rate, avg return, Sharpe ratio, drawdown, etc.
"""

import sys
import time
from pathlib import Path

import numpy as np
from rich.console import Console

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()


def run_backtester() -> None:
    console.rule("[bold cyan]Phase 3: Strategy Backtester[/bold cyan]")
    t0 = time.time()
    con = get_connection()

    rows = con.execute("SELECT COUNT(*) FROM dividend_windows").fetchone()[0]
    console.print(f"Building strategy summaries from {rows:,} window rows...")

    con.execute("DROP TABLE IF EXISTS strategy_summary")
    con.execute("""
        CREATE TABLE strategy_summary AS
        WITH base AS (
            SELECT
                entry_day,
                exit_day,
                COALESCE(yield_bucket, 'unknown') AS yield_bucket,
                COALESCE(sector, 'Unknown')        AS sector,
                gross_return_pct,
                max_drawdown_pct,
                is_profitable,
                exceeds_2pct,
                exceeds_5pct
            FROM dividend_windows
        ),
        agg AS (
            SELECT
                entry_day,
                exit_day,
                yield_bucket,
                sector,
                COUNT(*)                                                    AS total_trades,
                SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)             AS win_count,
                SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
                AVG(gross_return_pct)                                       AS avg_return,
                MEDIAN(gross_return_pct)                                    AS median_return,
                STDDEV(gross_return_pct)                                    AS std_return,
                AVG(max_drawdown_pct)                                       AS avg_max_drawdown,
                SUM(CASE WHEN exceeds_2pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_2pct,
                SUM(CASE WHEN exceeds_5pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_5pct,
                MAX(gross_return_pct)                                       AS best_return,
                MIN(gross_return_pct)                                       AS worst_return,
                PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY gross_return_pct) AS var_5pct,
                PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY gross_return_pct) AS q25_return,
                PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gross_return_pct) AS q75_return
            FROM base
            GROUP BY entry_day, exit_day, yield_bucket, sector
        )
        SELECT *,
               CASE
                   WHEN std_return > 0 THEN avg_return / std_return
                   ELSE NULL
               END AS sharpe_ratio
        FROM agg
        WHERE total_trades >= 5
    """)

    # Cross-sector rollup (sector = 'ALL', per yield bucket)
    con.execute("""
        INSERT INTO strategy_summary
        WITH base AS (
            SELECT entry_day, exit_day,
                   COALESCE(yield_bucket, 'unknown') AS yield_bucket,
                   gross_return_pct, max_drawdown_pct,
                   is_profitable, exceeds_2pct, exceeds_5pct
            FROM dividend_windows
        )
        SELECT
            entry_day, exit_day, yield_bucket,
            'ALL' AS sector,
            COUNT(*) AS total_trades,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END) AS win_count,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
            AVG(gross_return_pct) AS avg_return,
            MEDIAN(gross_return_pct) AS median_return,
            STDDEV(gross_return_pct) AS std_return,
            AVG(max_drawdown_pct) AS avg_max_drawdown,
            SUM(CASE WHEN exceeds_2pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_2pct,
            SUM(CASE WHEN exceeds_5pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_5pct,
            MAX(gross_return_pct) AS best_return,
            MIN(gross_return_pct) AS worst_return,
            PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY gross_return_pct) AS var_5pct,
            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY gross_return_pct) AS q25_return,
            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gross_return_pct) AS q75_return,
            CASE WHEN STDDEV(gross_return_pct) > 0
                 THEN AVG(gross_return_pct) / STDDEV(gross_return_pct)
                 ELSE NULL END AS sharpe_ratio
        FROM base
        GROUP BY entry_day, exit_day, yield_bucket
        HAVING COUNT(*) >= 10
    """)

    # Cross-yield-bucket rollup (yield_bucket = 'ALL', per sector)
    con.execute("""
        INSERT INTO strategy_summary
        WITH base AS (
            SELECT entry_day, exit_day,
                   COALESCE(sector, 'Unknown') AS sector,
                   gross_return_pct, max_drawdown_pct,
                   is_profitable, exceeds_2pct, exceeds_5pct
            FROM dividend_windows
        )
        SELECT
            entry_day, exit_day,
            'ALL' AS yield_bucket,
            sector,
            COUNT(*) AS total_trades,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END) AS win_count,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
            AVG(gross_return_pct) AS avg_return,
            MEDIAN(gross_return_pct) AS median_return,
            STDDEV(gross_return_pct) AS std_return,
            AVG(max_drawdown_pct) AS avg_max_drawdown,
            SUM(CASE WHEN exceeds_2pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_2pct,
            SUM(CASE WHEN exceeds_5pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_5pct,
            MAX(gross_return_pct) AS best_return,
            MIN(gross_return_pct) AS worst_return,
            PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY gross_return_pct) AS var_5pct,
            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY gross_return_pct) AS q25_return,
            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gross_return_pct) AS q75_return,
            CASE WHEN STDDEV(gross_return_pct) > 0
                 THEN AVG(gross_return_pct) / STDDEV(gross_return_pct)
                 ELSE NULL END AS sharpe_ratio
        FROM base
        GROUP BY entry_day, exit_day, sector
        HAVING COUNT(*) >= 10
    """)

    # Grand total rollup (yield_bucket = 'ALL', sector = 'ALL')
    con.execute("""
        INSERT INTO strategy_summary
        SELECT
            entry_day, exit_day,
            'ALL' AS yield_bucket,
            'ALL' AS sector,
            COUNT(*) AS total_trades,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END) AS win_count,
            SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
            AVG(gross_return_pct) AS avg_return,
            MEDIAN(gross_return_pct) AS median_return,
            STDDEV(gross_return_pct) AS std_return,
            AVG(max_drawdown_pct) AS avg_max_drawdown,
            SUM(CASE WHEN exceeds_2pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_2pct,
            SUM(CASE WHEN exceeds_5pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_exceeds_5pct,
            MAX(gross_return_pct) AS best_return,
            MIN(gross_return_pct) AS worst_return,
            PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY gross_return_pct) AS var_5pct,
            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY gross_return_pct) AS q25_return,
            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gross_return_pct) AS q75_return,
            CASE WHEN STDDEV(gross_return_pct) > 0
                 THEN AVG(gross_return_pct) / STDDEV(gross_return_pct)
                 ELSE NULL END AS sharpe_ratio
        FROM dividend_windows
        GROUP BY entry_day, exit_day
        HAVING COUNT(*) >= 10
    """)

    n = con.execute("SELECT COUNT(*) FROM strategy_summary").fetchone()[0]
    top = con.execute("""
        SELECT entry_day, exit_day, yield_bucket, sector,
               total_trades, ROUND(win_rate*100,1) as win_pct,
               ROUND(avg_return,2) as avg_ret, ROUND(pct_exceeds_2pct*100,1) as pct_2pct
        FROM strategy_summary
        WHERE sector = 'ALL' AND total_trades >= 30
        ORDER BY win_rate DESC, avg_return DESC
        LIMIT 10
    """).df()

    con.close()
    elapsed = time.time() - t0

    console.print(f"\n[bold green]Backtesting complete in {elapsed:.1f}s[/bold green]")
    console.print(f"  strategy_summary rows: {n:,}")
    console.print("\n[bold]Top 10 Strategies (All Sectors, All Yield Buckets):[/bold]")
    console.print(top.to_string(index=False))


if __name__ == "__main__":
    run_backtester()
