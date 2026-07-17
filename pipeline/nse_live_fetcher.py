"""
NSE Live Upcoming Dividend Fetcher

Fetches upcoming dividend events directly from NSE API, parses dividend amounts,
matches with our historical data, and produces a ranked investment list.
"""

import re
import sys
import ssl
import time
import json
import urllib.request
from datetime import datetime, date, timedelta
from pathlib import Path

import pandas as pd
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com",
}

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def _get(url: str, retries: int = 3) -> dict | list:
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=NSE_HEADERS)
            with urllib.request.urlopen(req, context=SSL_CTX, timeout=15) as r:
                return json.loads(r.read())
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(2)


def _parse_dividend_type(subject: str) -> str:
    """Extract dividend type from subject string."""
    text = subject.lower()
    if "interim" in text:
        return "Interim"
    if "final" in text:
        return "Final"
    if "special" in text:
        return "Special"
    if "annual" in text:
        return "Final"
    return "Others"


def _parse_dividend_amount(subject: str) -> float | None:
    """Extract ₹ amount from subject string like 'Dividend - Rs 48 Per Share'."""
    patterns = [
        r"rs\.?\s*([\d,]+\.?\d*)\s*per\s*share",
        r"@\s*rs\.?\s*([\d,]+\.?\d*)",
        r"rs\.?\s*([\d,]+\.?\d*)",
        r"inr\s*([\d,]+\.?\d*)",
    ]
    text = subject.lower()
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def _parse_date(date_str: str) -> date | None:
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(date_str.strip(), fmt).date()
        except ValueError:
            continue
    return None


def fetch_upcoming_dividends(days_ahead: int = 30) -> pd.DataFrame:
    """
    Fetch upcoming dividend events from NSE for the next N days.
    Returns DataFrame with parsed fields.
    """
    console.print(f"Fetching upcoming dividends from NSE (next {days_ahead} days)...")

    url = "https://www.nseindia.com/api/corporates-corporateActions?index=equities&subject=Dividend"
    raw = _get(url)

    today = date.today()
    cutoff = today + timedelta(days=days_ahead)

    records = []
    for item in raw:
        if item.get("series") != "EQ":
            continue

        ex_date = _parse_date(item.get("exDate", ""))
        if not ex_date:
            continue
        if ex_date < today or ex_date > cutoff:
            continue

        subject = item.get("subject", "")
        div_amount = _parse_dividend_amount(subject)

        records.append({
            "symbol":          item.get("symbol", "").strip(),
            "company_name":    item.get("comp", "").strip(),
            "ex_date":         ex_date,
            "record_date":     _parse_date(item.get("recDate", "") or ""),
            "dividend_amount": div_amount,
            "dividend_type":   _parse_dividend_type(subject),
            "subject":         subject,
            "isin":            item.get("isin", ""),
            "face_value":      item.get("faceVal", ""),
        })

    df = pd.DataFrame(records)
    if df.empty:
        console.print("[yellow]No upcoming dividends found in this window.[/yellow]")
        return df

    df = df.sort_values("ex_date").reset_index(drop=True)
    console.print(f"  Found [green]{len(df)}[/green] upcoming dividend events")
    return df


def enrich_with_current_price(df: pd.DataFrame) -> pd.DataFrame:
    """Add current price and compute dividend yield from our price database."""
    if df.empty:
        return df

    con = get_connection(read_only=True)
    prices = {}

    for symbol in df["symbol"].unique():
        row = con.execute("""
            SELECT close, adjusted_close
            FROM raw_daily_prices
            WHERE symbol = ?
            ORDER BY trading_date DESC
            LIMIT 1
        """, [symbol]).df()
        if not row.empty:
            prices[symbol] = float(row["adjusted_close"].iloc[0] or row["close"].iloc[0])

    con.close()

    df["current_price"] = df["symbol"].map(prices)
    df["dividend_yield"] = (
        df["dividend_amount"] / df["current_price"] * 100
    ).where(df["current_price"].notna() & df["dividend_amount"].notna())

    return df


def enrich_with_historical_performance(df: pd.DataFrame) -> pd.DataFrame:
    """Add historical win rate, avg return, best strategy from dividend_windows."""
    if df.empty:
        return df

    tables = []
    try:
        con = get_connection(read_only=True)
        tables = con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
        ).df()["table_name"].tolist()

        if "dividend_windows" not in tables:
            console.print("[yellow]Pipeline not run yet — skipping historical enrichment.[/yellow]")
            con.close()
            return df

        hist = con.execute("""
            WITH base AS (
                SELECT symbol,
                       COUNT(DISTINCT event_id)                                              AS hist_events,
                       ROUND(AVG(gross_return_pct), 2)                                       AS hist_avg_return,
                       ROUND(SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*100.0/COUNT(*),1) AS hist_win_rate,
                       ROUND(SUM(CASE WHEN exceeds_2pct  THEN 1 ELSE 0 END)*100.0/COUNT(*),1) AS hist_pct_2pct,
                       ROUND(MIN(max_drawdown_pct), 2)                                       AS hist_worst_dd
                FROM dividend_windows
                WHERE entry_day = -7 AND exit_day = 1
                GROUP BY symbol
            ),
            best_window AS (
                SELECT symbol,
                       entry_day AS best_entry,
                       exit_day  AS best_exit
                FROM (
                    SELECT symbol, entry_day, exit_day,
                           SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS wr,
                           ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) DESC) AS rn
                    FROM dividend_windows
                    GROUP BY symbol, entry_day, exit_day
                ) t WHERE rn = 1
            )
            SELECT b.*, bw.best_entry, bw.best_exit
            FROM base b
            LEFT JOIN best_window bw ON b.symbol = bw.symbol
        """).df()

        con.close()
        df = df.merge(hist, on="symbol", how="left")

    except Exception as e:
        console.print(f"[yellow]Could not load historical data: {e}[/yellow]")

    return df


def score_and_rank(df: pd.DataFrame) -> pd.DataFrame:
    """Compute composite score and recommendation for each stock."""
    if df.empty:
        return df

    def compute_score(row):
        score = 0.0
        if pd.notna(row.get("hist_win_rate")):
            score += (row["hist_win_rate"] / 100) * 40
        if pd.notna(row.get("hist_avg_return")):
            score += min(row["hist_avg_return"] / 5.0, 1.0) * 30
        if pd.notna(row.get("hist_events")) and row["hist_events"] >= 5:
            score += 10
        if pd.notna(row.get("dividend_yield")):
            score += min(row["dividend_yield"] / 5.0, 1.0) * 10
        if pd.notna(row.get("hist_pct_2pct")):
            score += (row["hist_pct_2pct"] / 100) * 10
        return round(score, 2)

    def recommend(row):
        wr = row.get("hist_win_rate")
        ar = row.get("hist_avg_return")
        p2 = row.get("hist_pct_2pct")
        if pd.isna(wr):
            return "NO DATA"
        if wr >= 65 and pd.notna(ar) and ar >= 2.0:
            return "STRONG BUY"
        if wr >= 55 and pd.notna(p2) and p2 >= 40:
            return "BUY"
        if wr < 45:
            return "AVOID"
        return "NEUTRAL"

    df["score"] = df.apply(compute_score, axis=1)
    df["recommendation"] = df.apply(recommend, axis=1)
    df["days_to_ex"] = (df["ex_date"] - date.today()).apply(lambda x: x.days if pd.notna(x) else None)

    # Best entry date = ex_date + best_entry (which is negative)
    def best_entry_date(row):
        if pd.notna(row.get("best_entry")) and pd.notna(row.get("ex_date")):
            from datetime import timedelta
            d = row["ex_date"] + timedelta(days=int(row["best_entry"]) * 1)
            # approximate: trading days ≈ calendar days * 1.4
            return (row["ex_date"] - timedelta(days=abs(int(row["best_entry"])) + 2)).strftime("%Y-%m-%d")
        return "-"

    df["suggested_entry"] = df.apply(best_entry_date, axis=1)
    df = df.sort_values("score", ascending=False).reset_index(drop=True)
    return df


def display_upcoming(df: pd.DataFrame) -> None:
    if df.empty:
        console.print("[red]No data to display.[/red]")
        return

    table = Table(title="Upcoming NSE Dividend Stocks — Ranked by Score", show_lines=True)

    cols = [
        ("Rank",         ""),
        ("Symbol",       "cyan"),
        ("Ex-Date",      ""),
        ("Days Left",    "yellow"),
        ("Div Amt",      "green"),
        ("Yield%",       "green"),
        ("Hist Events",  ""),
        ("Win Rate%",    "green"),
        ("Avg Return%",  "green"),
        ("2%+ Rate",     ""),
        ("Worst DD%",    "red"),
        ("Score",        "cyan"),
        ("Rec",          "bold"),
        ("Entry By",     "yellow"),
    ]
    for col, style in cols:
        table.add_column(col, style=style)

    rec_colors = {
        "STRONG BUY": "bold green",
        "BUY": "green",
        "NEUTRAL": "yellow",
        "AVOID": "red",
        "NO DATA": "dim",
    }

    for i, row in df.iterrows():
        rec = row.get("recommendation", "NO DATA")
        color = rec_colors.get(rec, "")
        table.add_row(
            str(i + 1),
            str(row.get("symbol", "")),
            str(row.get("ex_date", "")),
            str(row.get("days_to_ex", "-")),
            f"₹{row['dividend_amount']:.1f}" if pd.notna(row.get("dividend_amount")) else "-",
            f"{row['dividend_yield']:.2f}%" if pd.notna(row.get("dividend_yield")) else "-",
            str(int(row["hist_events"])) if pd.notna(row.get("hist_events")) else "-",
            f"{row['hist_win_rate']:.1f}%" if pd.notna(row.get("hist_win_rate")) else "-",
            f"{row['hist_avg_return']:.2f}%" if pd.notna(row.get("hist_avg_return")) else "-",
            f"{row['hist_pct_2pct']:.1f}%" if pd.notna(row.get("hist_pct_2pct")) else "-",
            f"{row['hist_worst_dd']:.1f}%" if pd.notna(row.get("hist_worst_dd")) else "-",
            str(row.get("score", 0)),
            f"[{color}]{rec}[/{color}]",
            str(row.get("suggested_entry", "-")),
        )

    console.print(table)

    # Summary stats
    buy_count = len(df[df["recommendation"].isin(["BUY", "STRONG BUY"])])
    console.print(f"\n[bold]Summary:[/bold] {len(df)} upcoming events | "
                  f"[green]{buy_count} BUY/STRONG BUY[/green] | "
                  f"[red]{len(df[df['recommendation']=='AVOID'])} AVOID[/red]")


def save_to_database(df: pd.DataFrame) -> dict:
    """
    Persist upcoming dividend events into the analytical DB.
    Skips rows that already exist (symbol + ex_date match).
    Returns counts of new vs skipped records.
    """
    if df.empty:
        return {"new": 0, "skipped": 0}

    con = get_connection()

    # Create table if it doesn't exist
    con.execute("""
        CREATE TABLE IF NOT EXISTS upcoming_dividend_events (
            symbol           TEXT,
            company_name     TEXT,
            ex_date          DATE,
            record_date      DATE,
            dividend_amount  DOUBLE,
            dividend_type    TEXT,
            dividend_yield   DOUBLE,
            current_price    DOUBLE,
            subject          TEXT,
            isin             TEXT,
            face_value       TEXT,
            hist_events      INTEGER,
            hist_win_rate    DOUBLE,
            hist_avg_return  DOUBLE,
            hist_pct_2pct    DOUBLE,
            hist_worst_dd    DOUBLE,
            best_entry       INTEGER,
            best_exit        INTEGER,
            score            DOUBLE,
            recommendation   TEXT,
            days_to_ex       INTEGER,
            suggested_entry  TEXT,
            fetched_on       DATE,
            PRIMARY KEY (symbol, ex_date)
        )
    """)

    # Find which (symbol, ex_date) pairs already exist
    existing = con.execute(
        "SELECT symbol, CAST(ex_date AS VARCHAR) AS ex_date FROM upcoming_dividend_events"
    ).df()
    existing_keys = set(zip(existing["symbol"], existing["ex_date"].astype(str)))

    new_rows = []
    skipped = 0

    for _, row in df.iterrows():
        key = (str(row["symbol"]), str(row["ex_date"]))
        if key in existing_keys:
            skipped += 1
            continue
        new_rows.append(row)

    if new_rows:
        insert_df = pd.DataFrame(new_rows)
        insert_df["fetched_on"] = date.today()

        # Align columns to table schema
        cols = [
            "symbol", "company_name", "ex_date", "record_date",
            "dividend_amount", "dividend_type", "dividend_yield", "current_price", "subject",
            "isin", "face_value", "hist_events", "hist_win_rate",
            "hist_avg_return", "hist_pct_2pct", "hist_worst_dd",
            "best_entry", "best_exit", "score", "recommendation",
            "days_to_ex", "suggested_entry", "fetched_on"
        ]
        for c in cols:
            if c not in insert_df.columns:
                insert_df[c] = None
        insert_df = insert_df[cols]
        con.execute("INSERT INTO upcoming_dividend_events SELECT * FROM insert_df")

    con.close()
    return {"new": len(new_rows), "skipped": skipped}


def run_live_fetcher(days_ahead: int = 30, save: bool = True) -> pd.DataFrame:
    console.rule("[bold cyan]NSE Live Dividend Fetcher[/bold cyan]")

    df = fetch_upcoming_dividends(days_ahead)
    if df.empty:
        return df

    df = enrich_with_current_price(df)
    df = enrich_with_historical_performance(df)
    df = score_and_rank(df)
    display_upcoming(df)

    if save:
        # Save to DB with deduplication
        counts = save_to_database(df)
        console.print(f"\n[bold]DB:[/bold] [green]{counts['new']} new records saved[/green] | "
                      f"[dim]{counts['skipped']} already existed — skipped[/dim]")

        # Also save CSV snapshot
        config.RANKINGS_EXPORT.mkdir(parents=True, exist_ok=True)
        out = config.RANKINGS_EXPORT / f"upcoming_dividends_{date.today()}.csv"
        df.to_csv(out, index=False)
        console.print(f"[dim]CSV: {out}[/dim]")

    return df


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30, help="Days ahead to look")
    args = parser.parse_args()
    run_live_fetcher(days_ahead=args.days)
