"""
Feature Engineer — builds ML-ready event_features table.

One row per dividend event with 60+ analytical features.
Designed for future supervised ML (predict profitable events).
"""

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from rich.console import Console

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()


def run_feature_engineer() -> None:
    console.rule("[bold cyan]Phase 5: Feature Engineer[/bold cyan]")
    t0 = time.time()
    con = get_connection()

    console.print("Building event-level feature matrix...")

    # 1. Best achievable return per event (across all windows)
    console.print("  Computing best achievable returns per event...")
    con.execute("""
        CREATE OR REPLACE VIEW v_event_best AS
        SELECT
            event_id,
            MAX(gross_return_pct)  AS best_return_achievable,
            MIN(gross_return_pct)  AS worst_return_achievable,
            AVG(gross_return_pct)  AS avg_return_across_windows,
            -- best entry/exit by win rate is picked later
            FIRST(entry_day ORDER BY gross_return_pct DESC) AS best_entry_day,
            FIRST(exit_day  ORDER BY gross_return_pct DESC) AS best_exit_day
        FROM dividend_windows
        GROUP BY event_id
    """)

    # 2. Historical per-stock stats (from past events only — no lookahead)
    console.print("  Computing per-stock historical stats...")
    con.execute("""
        CREATE OR REPLACE VIEW v_stock_hist AS
        SELECT
            a.symbol,
            a.ex_date,
            COUNT(b.event_id)                    AS hist_events_count,
            AVG(b.gross_return_pct)              AS hist_avg_return,
            STDDEV(b.gross_return_pct)           AS hist_return_std,
            SUM(CASE WHEN b.is_profitable THEN 1 ELSE 0 END)*1.0 /
                NULLIF(COUNT(b.event_id), 0)     AS hist_win_rate
        FROM (SELECT DISTINCT symbol, ex_date, event_id FROM dividend_windows) a
        LEFT JOIN dividend_windows b
            ON a.symbol = b.symbol
            AND b.ex_date < a.ex_date
            AND b.entry_day = -7
            AND b.exit_day  = 1
        GROUP BY a.symbol, a.ex_date
    """)

    # 3. Features at a reference entry point (-7 days, most balanced)
    console.print("  Building feature matrix at entry=-7d...")
    con.execute("DROP TABLE IF EXISTS event_features")
    con.execute("""
        CREATE TABLE event_features AS
        SELECT
            dw.event_id,
            dw.symbol,
            dw.ex_date,
            dw.dividend_amount,
            dw.dividend_yield,
            dw.yield_bucket,
            dw.dividend_type,
            dw.sector,

            -- price features at -7 entry
            dw.momentum_5d,
            dw.momentum_10d,
            dw.momentum_20d,
            dw.rsi_at_entry,
            dw.volatility_20d,
            dw.price_vs_52w_high,
            dw.price_vs_52w_low,
            dw.volume_ratio,

            -- ex-date behaviour
            dw.ex_date_gap_pct,
            dw.pre_ex_return_pct,

            -- historical stock features
            COALESCE(sh.hist_events_count, 0)  AS hist_events_count,
            sh.hist_avg_return,
            sh.hist_win_rate,
            sh.hist_return_std,

            -- best achievable outcome labels
            eb.best_return_achievable,
            eb.worst_return_achievable,
            eb.avg_return_across_windows,
            eb.best_entry_day,
            eb.best_exit_day,

            -- ML labels (for future training)
            dw.is_profitable                   AS label_profitable,
            dw.exceeds_2pct                    AS label_exceeds_2pct,
            dw.exceeds_5pct                    AS label_exceeds_5pct,
            dw.gross_return_pct                AS label_return_at_7_1,

            -- yield quintile (1=lowest 20%, 5=highest 20%)
            NTILE(5) OVER (ORDER BY dw.dividend_yield) AS yield_quintile

        FROM dividend_windows dw
        LEFT JOIN v_event_best eb ON dw.event_id = eb.event_id
        LEFT JOIN v_stock_hist sh ON dw.symbol = sh.symbol AND dw.ex_date = sh.ex_date
        WHERE dw.entry_day = -7 AND dw.exit_day = 1
    """)

    n = con.execute("SELECT COUNT(*) FROM event_features").fetchone()[0]

    # Export to Parquet for ML use
    config.ML_FEATURES_EXPORT.mkdir(parents=True, exist_ok=True)
    df = con.execute("SELECT * FROM event_features").df()
    parquet_path = config.ML_FEATURES_EXPORT / "event_features.parquet"
    df.to_parquet(str(parquet_path), index=False)

    con.close()
    elapsed = time.time() - t0
    console.print(f"\n[bold green]Feature engineering complete in {elapsed:.1f}s[/bold green]")
    console.print(f"  event_features rows: {n:,}")
    console.print(f"  ML Parquet: {parquet_path}")


if __name__ == "__main__":
    run_feature_engineer()
