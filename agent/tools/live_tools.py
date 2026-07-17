"""Agent tools: live NSE data and short-side analysis."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))


def get_upcoming_dividends(days_ahead: int = 30) -> str:
    """
    Fetch upcoming NSE dividend events for the next N days.
    Returns ranked list with historical win rates, suggested entry dates, and recommendations.
    days_ahead: how many calendar days ahead to look (default 30)
    """
    from pipeline.nse_live_fetcher import (
        fetch_upcoming_dividends, enrich_with_current_price,
        enrich_with_historical_performance, score_and_rank
    )
    df = fetch_upcoming_dividends(days_ahead)
    if df.empty:
        return json.dumps({"message": "No upcoming dividends found."})
    df = enrich_with_current_price(df)
    df = enrich_with_historical_performance(df)
    df = score_and_rank(df)

    cols = ["symbol", "company_name", "ex_date", "days_to_ex", "dividend_amount",
            "dividend_yield", "hist_events", "hist_win_rate", "hist_avg_return",
            "hist_pct_2pct", "score", "recommendation", "suggested_entry"]
    result = df[[c for c in cols if c in df.columns]].head(20)
    return result.to_json(orient="records", indent=2, date_format="iso")


def get_short_analysis(yield_bucket: str | None = None) -> str:
    """
    Get post ex-date fall analysis for short selling opportunities.
    Shows how much stocks fall after ex-dividend date, short win rates,
    and leverage-adjusted returns.
    yield_bucket: 'low', 'mid', 'high', or None for all
    """
    from db.loader import get_connection
    con = get_connection(read_only=True)

    tables = con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
    ).df()["table_name"].tolist()

    if "short_strategy_summary" not in tables:
        con.close()
        return json.dumps({"error": "Run 'python cli.py short-analysis' first to compute short-side data."})

    filters = "sector = 'ALL'"
    params = []
    if yield_bucket and yield_bucket.lower() not in ("none", "all", ""):
        filters += " AND yield_bucket = ?"
        params.append(yield_bucket.lower())

    df = con.execute(f"""
        SELECT yield_bucket, n, avg_gap_open_pct, avg_gap_close_pct,
               pct_falls_on_exdate,
               win_rate_short_1d, avg_short_1d,
               win_rate_short_5d, avg_short_5d,
               win_rate_short_7d, avg_short_7d,
               leveraged_2x_5d, worst_1d, worst_5d
        FROM short_strategy_summary
        WHERE {filters}
        ORDER BY yield_bucket
    """, params).df()
    con.close()

    if df.empty:
        return json.dumps({"message": "No short analysis data found."})
    return df.to_json(orient="records", indent=2)


def get_best_short_stocks(min_events: int = 5, top_n: int = 15) -> str:
    """
    Find the stocks that fall most consistently after ex-dividend date.
    These are the best candidates for short selling post ex-date.
    min_events: minimum past dividend events (default 5)
    top_n: number of stocks to return (default 15)
    """
    from db.loader import get_connection
    con = get_connection(read_only=True)

    tables = con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
    ).df()["table_name"].tolist()

    if "best_short_stocks" not in tables:
        con.close()
        return json.dumps({"error": "Run 'python cli.py short-analysis' first."})

    df = con.execute("""
        SELECT symbol, n_events, avg_exdate_fall,
               avg_short_1d, win_rate_1d,
               avg_short_5d, win_rate_5d,
               worst_5d, short_score
        FROM best_short_stocks
        WHERE n_events >= ?
        ORDER BY short_score DESC
        LIMIT ?
    """, [min_events, top_n]).df()
    con.close()

    if df.empty:
        return json.dumps({"message": "No short stock data found."})
    return df.to_json(orient="records", indent=2)
