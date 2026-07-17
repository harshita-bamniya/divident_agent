"""
Load source data (CSVs + SQLite) into the analytical DuckDB database.

Run once, or re-run with --reset to rebuild from scratch.
"""

import sys
import time
from pathlib import Path

import duckdb
import pandas as pd
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TimeElapsedColumn

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

console = Console()


def get_connection(read_only: bool = False) -> duckdb.DuckDBPyConnection:
    config.ANALYTICS_DIR.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(config.ANALYTICS_DB), read_only=read_only)


def reset_db(con: duckdb.DuckDBPyConnection) -> None:
    """Drop and recreate all analytical tables."""
    for table in [
        "dividend_windows", "event_features", "strategy_summary",
        "discovered_rules", "raw_companies", "raw_dividend_events", "raw_daily_prices"
    ]:
        con.execute(f"DROP TABLE IF EXISTS {table}")
    console.print("[yellow]Existing analytical tables dropped.[/yellow]")


def load_companies(con: duckdb.DuckDBPyConnection) -> int:
    console.print("Loading companies...")
    df = pd.read_csv(config.COMPANIES_CSV)
    df.columns = df.columns.str.strip()
    con.execute("DROP TABLE IF EXISTS raw_companies")
    con.execute("""
        CREATE TABLE raw_companies AS SELECT * FROM df
    """)
    n = con.execute("SELECT COUNT(*) FROM raw_companies").fetchone()[0]
    console.print(f"  [green]OK[/green] {n:,} companies")
    return n


def load_dividend_events(con: duckdb.DuckDBPyConnection) -> int:
    console.print("Loading dividend events...")
    df = pd.read_csv(config.DIVIDEND_EVENTS_CSV, parse_dates=["ex_dividend_date", "record_date", "announcement_date"])
    df.columns = df.columns.str.strip()
    # Keep only events with a valid ex_date and positive dividend amount
    df = df.dropna(subset=["ex_dividend_date"])
    df = df[df["dividend_amount"].notna() & (df["dividend_amount"] > 0)]
    con.execute("DROP TABLE IF EXISTS raw_dividend_events")
    con.execute("CREATE TABLE raw_dividend_events AS SELECT * FROM df")
    n = con.execute("SELECT COUNT(*) FROM raw_dividend_events").fetchone()[0]
    console.print(f"  [green]✓[/green] {n:,} dividend events")
    return n


def load_daily_prices(con: duckdb.DuckDBPyConnection) -> int:
    """Load all per-symbol CSVs into a single daily_prices table."""
    console.print("Loading daily prices from per-symbol CSVs...")
    price_files = sorted(config.PRICES_DIR.glob("*.csv"))
    console.print(f"  Found {len(price_files):,} symbol files")

    # Create the table from schema so we can append
    con.execute("DROP TABLE IF EXISTS raw_daily_prices")
    con.execute("""
        CREATE TABLE raw_daily_prices (
            symbol          TEXT,
            trading_date    DATE,
            open            DOUBLE,
            high            DOUBLE,
            low             DOUBLE,
            close           DOUBLE,
            adjusted_close  DOUBLE,
            volume          DOUBLE,
            delivery_volume DOUBLE,
            source          TEXT
        )
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_prices_symbol_date ON raw_daily_prices(symbol, trading_date)")

    total_rows = 0
    chunk_dfs = []
    CHUNK = 100  # flush every 100 symbols

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("  Symbols", total=len(price_files))

        for i, f in enumerate(price_files):
            try:
                df = pd.read_csv(f, parse_dates=["trading_date"])
                df.columns = df.columns.str.strip()
                # ensure symbol column exists (it should per CSV format)
                if "symbol" not in df.columns:
                    df.insert(0, "symbol", f.stem)
                chunk_dfs.append(df)
            except Exception:
                pass
            progress.advance(task)

            if (i + 1) % CHUNK == 0 or (i + 1) == len(price_files):
                if chunk_dfs:
                    merged = pd.concat(chunk_dfs, ignore_index=True)
                    # keep only needed columns in right order
                    cols = ["symbol", "trading_date", "open", "high", "low", "close",
                            "adjusted_close", "volume", "delivery_volume", "source"]
                    for c in cols:
                        if c not in merged.columns:
                            merged[c] = None
                    merged = merged[cols]
                    con.execute("INSERT INTO raw_daily_prices SELECT * FROM merged")
                    total_rows += len(merged)
                    chunk_dfs = []

    # Add proper index
    con.execute("""
        CREATE TABLE raw_daily_prices_indexed AS
        SELECT * FROM raw_daily_prices
    """)
    con.execute("DROP TABLE raw_daily_prices")
    con.execute("ALTER TABLE raw_daily_prices_indexed RENAME TO raw_daily_prices")

    console.print(f"  [green]✓[/green] {total_rows:,} price rows across {len(price_files):,} symbols")
    return total_rows


def create_analytical_views(con: duckdb.DuckDBPyConnection) -> None:
    """Create helper views used by the pipeline."""
    console.print("Creating analytical views...")

    # Trading calendar per symbol (distinct sorted dates)
    con.execute("DROP VIEW IF EXISTS v_trading_calendar")
    con.execute("""
        CREATE VIEW v_trading_calendar AS
        SELECT symbol, trading_date,
               ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trading_date) AS day_idx
        FROM raw_daily_prices
        WHERE adjusted_close IS NOT NULL AND adjusted_close > 0
    """)

    # Enriched dividend events (with company info)
    con.execute("DROP VIEW IF EXISTS v_dividend_events")
    con.execute("""
        CREATE VIEW v_dividend_events AS
        SELECT
            de.event_id,
            de.symbol,
            de.company_name,
            de.ex_dividend_date,
            de.dividend_amount,
            de.dividend_yield,
            de.dividend_type,
            de.announcement_date,
            c.sector,
            c.industry,
            CASE
                WHEN de.dividend_yield < 1.0 THEN 'low'
                WHEN de.dividend_yield < 3.0 THEN 'mid'
                ELSE 'high'
            END AS yield_bucket
        FROM raw_dividend_events de
        LEFT JOIN raw_companies c USING (symbol)
    """)

    console.print("  [green]✓[/green] Views created")


def run_loader(reset: bool = False) -> None:
    t0 = time.time()
    con = get_connection()

    if reset:
        reset_db(con)

    load_companies(con)
    load_dividend_events(con)
    load_daily_prices(con)
    create_analytical_views(con)

    con.close()
    elapsed = time.time() - t0
    console.print(f"\n[bold green]Data loading complete in {elapsed:.1f}s[/bold green]")
    console.print(f"  DB: {config.ANALYTICS_DB}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Load source data into DuckDB")
    parser.add_argument("--reset", action="store_true", help="Drop and recreate all tables")
    args = parser.parse_args()
    run_loader(reset=args.reset)
