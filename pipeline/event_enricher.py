"""
Event Enricher — computes return/risk metrics for every (event × entry_day × exit_day) pair.

For 24,000 events × 42 window combinations = ~1M rows.
Uses DuckDB + vectorised Pandas; processes symbol by symbol in batches.
"""

import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TimeElapsedColumn

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()


# ── RSI helper ────────────────────────────────────────────────────────────────

def compute_rsi(prices: pd.Series, period: int = 14) -> pd.Series:
    delta = prices.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
    avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


# ── Core per-symbol computation ────────────────────────────────────────────────

def enrich_symbol(symbol: str,
                  prices_df: pd.DataFrame,
                  events_df: pd.DataFrame) -> list[dict]:
    """
    Returns a list of dicts (one per event × entry_day × exit_day combination).
    prices_df: columns = [trading_date, open, high, low, close, adjusted_close, volume]
               sorted ascending by trading_date.
    events_df: columns = [event_id, symbol, ex_dividend_date, dividend_amount, dividend_yield,
                          dividend_type, yield_bucket, sector]
    """
    if prices_df.empty or events_df.empty:
        return []

    prices_df = prices_df.sort_values("trading_date").reset_index(drop=True)
    dates = prices_df["trading_date"].values
    adj = prices_df["adjusted_close"].values
    vol = prices_df["volume"].fillna(0).values

    # Pre-compute RSI on full price series
    rsi_series = compute_rsi(prices_df["adjusted_close"])

    rows = []

    for _, ev in events_df.iterrows():
        ex_date = pd.Timestamp(ev["ex_dividend_date"])

        # find index of ex-date in trading calendar
        ex_idx_arr = np.searchsorted(dates, np.datetime64(ex_date, "ns"))
        if ex_idx_arr >= len(dates):
            continue
        # confirm the date actually exists (not just an insertion point)
        ex_idx = int(ex_idx_arr)
        if ex_idx >= len(dates) or pd.Timestamp(dates[ex_idx]) != ex_date:
            # ex-date might be a non-trading day; find next available
            if ex_idx >= len(dates):
                continue
            # use it anyway as reference point (price will be from nearest day)

        base = {
            "event_id":       ev["event_id"],
            "symbol":         symbol,
            "ex_date":        ex_date.date(),
            "dividend_amount": ev.get("dividend_amount"),
            "dividend_yield":  ev.get("dividend_yield"),
            "dividend_type":   ev.get("dividend_type"),
            "yield_bucket":    ev.get("yield_bucket"),
            "sector":          ev.get("sector"),
        }

        ex_price = adj[ex_idx] if ex_idx < len(adj) else None
        prev_close = adj[ex_idx - 1] if ex_idx > 0 else None
        ex_gap_pct = ((adj[ex_idx] - adj[ex_idx - 1]) / adj[ex_idx - 1] * 100
                      if ex_idx > 0 and adj[ex_idx - 1] > 0 else None)

        for ed in config.ENTRY_DAYS:
            entry_idx = ex_idx + ed          # ed is negative (before ex-date)
            if entry_idx < 0 or entry_idx >= len(adj):
                continue
            entry_price = adj[entry_idx]
            if entry_price <= 0:
                continue

            entry_date = pd.Timestamp(dates[entry_idx]).date()

            # momentum at entry
            m5_idx  = max(0, entry_idx - 5)
            m10_idx = max(0, entry_idx - 10)
            m20_idx = max(0, entry_idx - 20)
            mom5  = (entry_price / adj[m5_idx]  - 1) * 100 if adj[m5_idx]  > 0 else None
            mom10 = (entry_price / adj[m10_idx] - 1) * 100 if adj[m10_idx] > 0 else None
            mom20 = (entry_price / adj[m20_idx] - 1) * 100 if adj[m20_idx] > 0 else None

            # RSI at entry
            rsi_val = float(rsi_series.iloc[entry_idx]) if entry_idx < len(rsi_series) else None

            # volume baseline (20 days before entry)
            vol_start = max(0, entry_idx - config.VOLUME_BASELINE_DAYS)
            avg_vol_pre = float(np.mean(vol[vol_start:entry_idx])) if entry_idx > vol_start else None

            # 52-week high/low from price before entry
            yr_start = max(0, entry_idx - 252)
            yr_slice = adj[yr_start:entry_idx + 1]
            w52_high = float(np.max(yr_slice)) if len(yr_slice) > 0 else None
            w52_low  = float(np.min(yr_slice)) if len(yr_slice) > 0 else None
            pct_vs_52h = (entry_price / w52_high - 1) * 100 if w52_high else None
            pct_vs_52l = (entry_price / w52_low  - 1) * 100 if w52_low  else None

            # volatility at entry (20d rolling std of daily returns)
            ret_slice = np.diff(adj[max(0, entry_idx - 21):entry_idx + 1]) / adj[max(0, entry_idx - 21):entry_idx]
            vol_20d = float(np.std(ret_slice) * 100) if len(ret_slice) >= 5 else None

            pre_ex_return = (ex_price / entry_price - 1) * 100 if ex_price and entry_price > 0 else None

            for xd in config.EXIT_DAYS:
                exit_idx = ex_idx + xd
                if exit_idx < 0 or exit_idx >= len(adj):
                    continue
                exit_price = adj[exit_idx]
                if exit_price <= 0:
                    continue

                exit_date = pd.Timestamp(dates[exit_idx]).date()

                # slice between entry and exit (inclusive)
                window_slice = adj[entry_idx: exit_idx + 1]
                window_vols  = vol[entry_idx: exit_idx + 1]

                gross_return = (exit_price / entry_price - 1) * 100

                # drawdown = worst low in window relative to entry
                if len(window_slice) > 1:
                    running_max = np.maximum.accumulate(window_slice)
                    dd_series = (window_slice - running_max) / running_max * 100
                    max_dd = float(np.min(dd_series))
                    max_upside = float((np.max(window_slice) / entry_price - 1) * 100)
                else:
                    max_dd = 0.0
                    max_upside = gross_return

                win_vol = float(np.mean(window_vols)) if len(window_vols) > 0 else None
                vol_ratio = (win_vol / avg_vol_pre) if (win_vol and avg_vol_pre and avg_vol_pre > 0) else None

                post_ex_return = (exit_price / ex_price - 1) * 100 if ex_price and ex_price > 0 else None

                # daily return std in window
                if len(window_slice) >= 2:
                    dr = np.diff(window_slice) / window_slice[:-1]
                    win_volatility = float(np.std(dr) * 100)
                else:
                    win_volatility = 0.0

                rows.append({
                    **base,
                    "entry_day":          ed,
                    "exit_day":           xd,
                    "entry_date":         entry_date,
                    "exit_date":          exit_date,
                    "entry_price":        float(entry_price),
                    "exit_price":         float(exit_price),
                    "ex_date_price":      float(ex_price) if ex_price else None,
                    "gross_return_pct":   round(gross_return, 4),
                    "ex_date_gap_pct":    round(ex_gap_pct, 4) if ex_gap_pct is not None else None,
                    "pre_ex_return_pct":  round(pre_ex_return, 4) if pre_ex_return is not None else None,
                    "post_ex_return_pct": round(post_ex_return, 4) if post_ex_return is not None else None,
                    "max_upside_pct":     round(max_upside, 4),
                    "max_drawdown_pct":   round(max_dd, 4),
                    "window_volatility":  round(win_volatility, 4),
                    "avg_volume_pre":     avg_vol_pre,
                    "avg_volume_window":  win_vol,
                    "volume_ratio":       round(vol_ratio, 4) if vol_ratio is not None else None,
                    "momentum_5d":        round(mom5, 4) if mom5 is not None else None,
                    "momentum_10d":       round(mom10, 4) if mom10 is not None else None,
                    "momentum_20d":       round(mom20, 4) if mom20 is not None else None,
                    "rsi_at_entry":       round(rsi_val, 2) if rsi_val is not None else None,
                    "volatility_20d":     round(vol_20d, 4) if vol_20d is not None else None,
                    "price_vs_52w_high":  round(pct_vs_52h, 4) if pct_vs_52h is not None else None,
                    "price_vs_52w_low":   round(pct_vs_52l, 4) if pct_vs_52l is not None else None,
                    "is_profitable":      gross_return > 0,
                    "exceeds_2pct":       gross_return >= 2.0,
                    "exceeds_5pct":       gross_return >= 5.0,
                })

    return rows


# ── Batch processor ────────────────────────────────────────────────────────────

def run_event_enricher(batch_size: int = 50, resume: bool = True) -> None:
    console.rule("[bold cyan]Phase 2: Event Enricher[/bold cyan]")
    t0 = time.time()

    con = get_connection()

    # Create output table
    con.execute("""
        CREATE TABLE IF NOT EXISTS dividend_windows (
            event_id          TEXT,
            symbol            TEXT,
            ex_date           DATE,
            dividend_amount   DOUBLE,
            dividend_yield    DOUBLE,
            dividend_type     TEXT,
            yield_bucket      TEXT,
            sector            TEXT,
            entry_day         INTEGER,
            exit_day          INTEGER,
            entry_date        DATE,
            exit_date         DATE,
            entry_price       DOUBLE,
            exit_price        DOUBLE,
            ex_date_price     DOUBLE,
            gross_return_pct  DOUBLE,
            ex_date_gap_pct   DOUBLE,
            pre_ex_return_pct DOUBLE,
            post_ex_return_pct DOUBLE,
            max_upside_pct    DOUBLE,
            max_drawdown_pct  DOUBLE,
            window_volatility DOUBLE,
            avg_volume_pre    DOUBLE,
            avg_volume_window DOUBLE,
            volume_ratio      DOUBLE,
            momentum_5d       DOUBLE,
            momentum_10d      DOUBLE,
            momentum_20d      DOUBLE,
            rsi_at_entry      DOUBLE,
            volatility_20d    DOUBLE,
            price_vs_52w_high DOUBLE,
            price_vs_52w_low  DOUBLE,
            is_profitable     BOOLEAN,
            exceeds_2pct      BOOLEAN,
            exceeds_5pct      BOOLEAN,
            PRIMARY KEY (event_id, entry_day, exit_day)
        )
    """)

    # Symbols to process
    all_symbols = con.execute(
        "SELECT DISTINCT symbol FROM raw_dividend_events ORDER BY symbol"
    ).df()["symbol"].tolist()

    if resume:
        done = set(con.execute(
            "SELECT DISTINCT symbol FROM dividend_windows"
        ).df()["symbol"].tolist())
        symbols = [s for s in all_symbols if s not in done]
        console.print(f"Resuming: {len(done):,} done, {len(symbols):,} remaining")
    else:
        symbols = all_symbols
        console.print(f"Processing {len(symbols):,} symbols")

    total_rows = 0

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total} symbols"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Enriching", total=len(symbols))
        batch_rows = []

        for i, symbol in enumerate(symbols):
            # fetch prices for this symbol
            prices = con.execute("""
                SELECT trading_date, open, high, low, close, adjusted_close, volume
                FROM raw_daily_prices
                WHERE symbol = ?
                ORDER BY trading_date
            """, [symbol]).df()

            # fetch dividend events for this symbol
            events = con.execute("""
                SELECT event_id, symbol, ex_dividend_date, dividend_amount,
                       dividend_yield, dividend_type, yield_bucket, sector
                FROM v_dividend_events
                WHERE symbol = ?
            """, [symbol]).df()

            if prices.empty or events.empty:
                progress.advance(task)
                continue

            # rename column to match what enrich_symbol expects
            prices = prices.rename(columns={"trading_date": "trading_date"})
            prices["trading_date"] = pd.to_datetime(prices["trading_date"])
            events["ex_dividend_date"] = pd.to_datetime(events["ex_dividend_date"])

            rows = enrich_symbol(symbol, prices, events)
            batch_rows.extend(rows)
            total_rows += len(rows)
            progress.advance(task)

            # Flush to DB every batch_size symbols
            if len(batch_rows) >= batch_size * 42 or (i + 1) == len(symbols):
                if batch_rows:
                    df = pd.DataFrame(batch_rows)
                    con.execute("INSERT OR IGNORE INTO dividend_windows SELECT * FROM df")
                    batch_rows = []

    elapsed = time.time() - t0
    final_count = con.execute("SELECT COUNT(*) FROM dividend_windows").fetchone()[0]
    con.close()

    console.print(f"\n[bold green]Event enrichment complete in {elapsed:.1f}s[/bold green]")
    console.print(f"  Rows in dividend_windows: {final_count:,}")


if __name__ == "__main__":
    run_event_enricher(resume=True)
