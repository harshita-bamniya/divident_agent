"""
Post Ex-Date Fall Analysis

Analyses what happens to stock prices AFTER ex-dividend date.
Answers:
  - How much do stocks fall after ex-date? (1d, 3d, 5d, 7d, 10d, 15d)
  - What % of the time do they fall?
  - Short-selling opportunity: win rate and avg profit going SHORT after ex-date
  - Which stocks fall most consistently after ex-date?
  - Leverage-adjusted return potential
"""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()

EXIT_DAYS_SHORT = [1, 3, 5, 7, 10, 15]   # days after ex-date to cover short


def run_post_exdate_analysis() -> None:
    console.rule("[bold cyan]Post Ex-Date Fall Analysis (Short Side)[/bold cyan]")
    t0 = time.time()
    con = get_connection()

    # ── 1. Build post_exdate_windows table ────────────────────────────────────
    console.print("Computing post ex-date price movements...")

    con.execute("DROP TABLE IF EXISTS post_exdate_windows")
    con.execute("""
        CREATE TABLE post_exdate_windows AS
        WITH ex_prices AS (
            -- price ON ex-date (this is our short entry point)
            SELECT
                de.event_id,
                de.symbol,
                de.ex_dividend_date  AS ex_date,
                de.dividend_amount,
                de.dividend_yield,
                de.yield_bucket,
                CAST(de.sector AS VARCHAR) AS sector,
                p.adjusted_close     AS ex_date_close,
                p.open               AS ex_date_open,
                p.high               AS ex_date_high,
                p.low                AS ex_date_low,
                p.volume             AS ex_date_volume,
                -- day before ex-date (to measure overnight gap)
                LAG(p.adjusted_close) OVER (PARTITION BY p.symbol ORDER BY p.trading_date) AS prev_close
            FROM v_dividend_events de
            JOIN raw_daily_prices p
                ON de.symbol = p.symbol
                AND p.trading_date = de.ex_dividend_date
        )
        SELECT * FROM ex_prices
        WHERE ex_date_close IS NOT NULL AND ex_date_close > 0
    """)

    n = con.execute("SELECT COUNT(*) FROM post_exdate_windows").fetchone()[0]
    console.print(f"  Ex-date base rows: {n:,}")

    # ── 2. Compute returns for each exit window ────────────────────────────────
    console.print("Computing post ex-date returns for each exit window...")

    con.execute("DROP TABLE IF EXISTS post_exdate_returns")
    con.execute(f"""
        CREATE TABLE post_exdate_returns AS
        WITH base AS (
            SELECT pw.*,
                   tc.day_idx AS ex_day_idx
            FROM post_exdate_windows pw
            JOIN v_trading_calendar tc
                ON pw.symbol = tc.symbol
                AND tc.trading_date = pw.ex_date
        )
        SELECT
            b.event_id,
            b.symbol,
            b.ex_date,
            b.dividend_amount,
            b.dividend_yield,
            b.yield_bucket,
            b.sector,
            b.ex_date_close,
            b.prev_close,
            -- overnight gap on ex-date (stock drops by ~dividend on open)
            ROUND((b.ex_date_open - b.prev_close) / b.prev_close * 100, 4) AS gap_open_pct,
            ROUND((b.ex_date_close - b.prev_close) / b.prev_close * 100, 4) AS gap_close_pct,
            -- exit prices at each window
            p1.adjusted_close   AS price_1d,
            p3.adjusted_close   AS price_3d,
            p5.adjusted_close   AS price_5d,
            p7.adjusted_close   AS price_7d,
            p10.adjusted_close  AS price_10d,
            p15.adjusted_close  AS price_15d,
            -- SHORT returns: positive = stock fell (profit for short seller)
            ROUND((b.ex_date_close - p1.adjusted_close)  / b.ex_date_close * 100, 4) AS short_return_1d,
            ROUND((b.ex_date_close - p3.adjusted_close)  / b.ex_date_close * 100, 4) AS short_return_3d,
            ROUND((b.ex_date_close - p5.adjusted_close)  / b.ex_date_close * 100, 4) AS short_return_5d,
            ROUND((b.ex_date_close - p7.adjusted_close)  / b.ex_date_close * 100, 4) AS short_return_7d,
            ROUND((b.ex_date_close - p10.adjusted_close) / b.ex_date_close * 100, 4) AS short_return_10d,
            ROUND((b.ex_date_close - p15.adjusted_close) / b.ex_date_close * 100, 4) AS short_return_15d
        FROM base b
        -- join future prices using trading calendar day index
        LEFT JOIN v_trading_calendar tc1  ON b.symbol = tc1.symbol  AND tc1.day_idx = b.ex_day_idx + 1
        LEFT JOIN raw_daily_prices p1     ON tc1.symbol = p1.symbol AND tc1.trading_date = p1.trading_date
        LEFT JOIN v_trading_calendar tc3  ON b.symbol = tc3.symbol  AND tc3.day_idx = b.ex_day_idx + 3
        LEFT JOIN raw_daily_prices p3     ON tc3.symbol = p3.symbol AND tc3.trading_date = p3.trading_date
        LEFT JOIN v_trading_calendar tc5  ON b.symbol = tc5.symbol  AND tc5.day_idx = b.ex_day_idx + 5
        LEFT JOIN raw_daily_prices p5     ON tc5.symbol = p5.symbol AND tc5.trading_date = p5.trading_date
        LEFT JOIN v_trading_calendar tc7  ON b.symbol = tc7.symbol  AND tc7.day_idx = b.ex_day_idx + 7
        LEFT JOIN raw_daily_prices p7     ON tc7.symbol = p7.symbol AND tc7.trading_date = p7.trading_date
        LEFT JOIN v_trading_calendar tc10 ON b.symbol = tc10.symbol AND tc10.day_idx = b.ex_day_idx + 10
        LEFT JOIN raw_daily_prices p10    ON tc10.symbol = p10.symbol AND tc10.trading_date = p10.trading_date
        LEFT JOIN v_trading_calendar tc15 ON b.symbol = tc15.symbol AND tc15.day_idx = b.ex_day_idx + 15
        LEFT JOIN raw_daily_prices p15    ON tc15.symbol = p15.symbol AND tc15.trading_date = p15.trading_date
        WHERE b.prev_close IS NOT NULL AND b.prev_close > 0
    """)

    n = con.execute("SELECT COUNT(*) FROM post_exdate_returns").fetchone()[0]
    console.print(f"  post_exdate_returns rows: {n:,}")

    # ── 3. Strategy summary for SHORT side ────────────────────────────────────
    console.print("Building short-side strategy summary...")

    con.execute("DROP TABLE IF EXISTS short_strategy_summary")
    con.execute("""
        CREATE TABLE short_strategy_summary AS
        SELECT
            CAST(yield_bucket AS VARCHAR) AS yield_bucket,
            CAST(COALESCE(sector, 'Unknown') AS VARCHAR) AS sector,

            -- gap statistics
            ROUND(AVG(gap_open_pct), 3)   AS avg_gap_open_pct,
            ROUND(AVG(gap_close_pct), 3)  AS avg_gap_close_pct,
            ROUND(SUM(CASE WHEN gap_close_pct < 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_falls_on_exdate,

            -- SHORT win rates (stock falls = profit)
            COUNT(*)                                                              AS n,
            ROUND(AVG(short_return_1d),  3) AS avg_short_1d,
            ROUND(AVG(short_return_3d),  3) AS avg_short_3d,
            ROUND(AVG(short_return_5d),  3) AS avg_short_5d,
            ROUND(AVG(short_return_7d),  3) AS avg_short_7d,
            ROUND(AVG(short_return_10d), 3) AS avg_short_10d,
            ROUND(AVG(short_return_15d), 3) AS avg_short_15d,

            ROUND(SUM(CASE WHEN short_return_1d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_1d,
            ROUND(SUM(CASE WHEN short_return_3d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_3d,
            ROUND(SUM(CASE WHEN short_return_5d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_5d,
            ROUND(SUM(CASE WHEN short_return_7d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_7d,
            ROUND(SUM(CASE WHEN short_return_10d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_10d,
            ROUND(SUM(CASE WHEN short_return_15d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_short_15d,

            -- 2x leverage adjusted returns
            ROUND(AVG(short_return_1d)  * 2, 3) AS leveraged_2x_1d,
            ROUND(AVG(short_return_3d)  * 2, 3) AS leveraged_2x_3d,
            ROUND(AVG(short_return_5d)  * 2, 3) AS leveraged_2x_5d,

            -- worst case (stock rises instead of falls)
            ROUND(MIN(short_return_1d),  3) AS worst_1d,
            ROUND(MIN(short_return_5d),  3) AS worst_5d

        FROM post_exdate_returns
        WHERE short_return_1d IS NOT NULL
        GROUP BY yield_bucket, sector
        HAVING COUNT(*) >= 10

        UNION ALL

        -- Overall rollup (sector = ALL)
        SELECT
            CAST(yield_bucket AS VARCHAR) AS yield_bucket, CAST('ALL' AS VARCHAR) AS sector,
            ROUND(AVG(gap_open_pct), 3), ROUND(AVG(gap_close_pct), 3),
            ROUND(SUM(CASE WHEN gap_close_pct < 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            COUNT(*),
            ROUND(AVG(short_return_1d),  3), ROUND(AVG(short_return_3d),  3),
            ROUND(AVG(short_return_5d),  3), ROUND(AVG(short_return_7d),  3),
            ROUND(AVG(short_return_10d), 3), ROUND(AVG(short_return_15d), 3),
            ROUND(SUM(CASE WHEN short_return_1d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(SUM(CASE WHEN short_return_3d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(SUM(CASE WHEN short_return_5d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(SUM(CASE WHEN short_return_7d  > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(SUM(CASE WHEN short_return_10d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(SUM(CASE WHEN short_return_15d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1),
            ROUND(AVG(short_return_1d)*2, 3), ROUND(AVG(short_return_3d)*2, 3),
            ROUND(AVG(short_return_5d)*2, 3),
            ROUND(MIN(short_return_1d), 3), ROUND(MIN(short_return_5d), 3)
        FROM post_exdate_returns
        WHERE short_return_1d IS NOT NULL
        GROUP BY yield_bucket
        HAVING COUNT(*) >= 20
    """)

    # ── 4. Top stocks for shorting ─────────────────────────────────────────────
    console.print("Finding stocks that fall most consistently after ex-date...")

    con.execute("DROP TABLE IF EXISTS best_short_stocks")
    con.execute("""
        CREATE TABLE best_short_stocks AS
        SELECT
            symbol,
            COUNT(*) AS n_events,
            ROUND(AVG(gap_close_pct), 2)  AS avg_exdate_fall,
            ROUND(AVG(short_return_1d),  2) AS avg_short_1d,
            ROUND(AVG(short_return_5d),  2) AS avg_short_5d,
            ROUND(AVG(short_return_7d),  2) AS avg_short_7d,
            ROUND(SUM(CASE WHEN short_return_1d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_1d,
            ROUND(SUM(CASE WHEN short_return_5d > 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS win_rate_5d,
            ROUND(MIN(short_return_5d), 2) AS worst_5d,
            -- composite short score
            ROUND(
                (SUM(CASE WHEN short_return_5d > 0 THEN 1 ELSE 0 END)*1.0/COUNT(*)) * 40 +
                LEAST(AVG(short_return_5d) / 3.0, 1.0) * 40 +
                LEAST(COUNT(*) / 20.0, 1.0) * 20
            , 2) AS short_score
        FROM post_exdate_returns
        WHERE short_return_1d IS NOT NULL AND short_return_5d IS NOT NULL
        GROUP BY symbol
        HAVING COUNT(*) >= 5
        ORDER BY short_score DESC
    """)

    # ── 5. Display results ─────────────────────────────────────────────────────
    _display_results(con)
    con.close()

    elapsed = time.time() - t0
    console.print(f"\n[bold green]Post ex-date analysis complete in {elapsed:.1f}s[/bold green]")


def _display_results(con) -> None:

    # Overall short stats
    overall = con.execute("""
        SELECT yield_bucket, n,
               avg_gap_open_pct, avg_gap_close_pct, pct_falls_on_exdate,
               win_rate_short_1d, avg_short_1d,
               win_rate_short_5d, avg_short_5d,
               win_rate_short_7d, avg_short_7d,
               leveraged_2x_5d,
               worst_1d, worst_5d
        FROM short_strategy_summary
        WHERE sector = 'ALL'
        ORDER BY yield_bucket
    """).df()

    console.print("\n")
    table = Table(title="Post Ex-Date Fall Analysis — Short Side (All Sectors)", show_lines=True)
    cols = [
        "Yield Bucket", "N", "Avg Gap Open%", "Avg Gap Close%", "Falls on Ex-Date%",
        "Short Win% 1d", "Avg Short 1d%",
        "Short Win% 5d", "Avg Short 5d%",
        "Short Win% 7d", "Avg Short 7d%",
        "2x Leverage 5d%", "Worst 1d%", "Worst 5d%"
    ]
    for c in cols:
        table.add_column(c, style="green" if "Win" in c or "Avg" in c else "red" if "Worst" in c else "")

    for _, row in overall.iterrows():
        table.add_row(*[str(v) for v in row])
    console.print(table)

    # Best stocks to short
    top_short = con.execute("""
        SELECT symbol, n_events, avg_exdate_fall,
               avg_short_1d, win_rate_1d,
               avg_short_5d, win_rate_5d,
               worst_5d, short_score
        FROM best_short_stocks
        ORDER BY short_score DESC
        LIMIT 20
    """).df()

    table2 = Table(title="Top 20 Stocks — Most Consistent Post Ex-Date Fall (Short Candidates)", show_lines=True)
    cols2 = ["Symbol", "Events", "Avg Ex-Date Fall%", "Avg Short 1d%", "Win% 1d",
             "Avg Short 5d%", "Win% 5d", "Worst 5d%", "Short Score"]
    for c in cols2:
        table2.add_column(c, style="green" if "Win" in c or "Avg" in c else "red" if "Worst" in c else "cyan" if c == "Symbol" else "")
    for _, row in top_short.iterrows():
        table2.add_row(*[str(v) for v in row])
    console.print(table2)

    # Gap analysis
    gap = con.execute("""
        SELECT
            ROUND(AVG(gap_open_pct), 3)  AS avg_open_gap,
            ROUND(AVG(gap_close_pct), 3) AS avg_close_gap,
            ROUND(SUM(CASE WHEN gap_open_pct  < 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_opens_lower,
            ROUND(SUM(CASE WHEN gap_close_pct < 0 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_closes_lower,
            ROUND(SUM(CASE WHEN gap_open_pct < -1 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_opens_1pct_lower,
            ROUND(SUM(CASE WHEN gap_open_pct < -2 THEN 1 ELSE 0 END)*100.0/COUNT(*), 1) AS pct_opens_2pct_lower
        FROM post_exdate_returns
        WHERE gap_open_pct IS NOT NULL
    """).df()

    console.print("\n[bold]Ex-Date Gap Statistics (all stocks, all events):[/bold]")
    for col, val in gap.iloc[0].items():
        console.print(f"  {col}: [cyan]{val}[/cyan]")


if __name__ == "__main__":
    run_post_exdate_analysis()
