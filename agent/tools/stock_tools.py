"""Agent tools: per-stock history and analysis."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from db import queries


def get_stock_dividend_history(symbol: str) -> str:
    """
    Get full dividend history and performance for a specific stock.
    symbol: NSE ticker symbol (e.g. 'TCS', 'INFY', 'RELIANCE')
    """
    symbol = symbol.upper().strip()
    df = queries.get_stock_dividend_history(symbol)
    if df.empty:
        return json.dumps({"error": f"No data found for symbol '{symbol}'. Check symbol spelling."})
    return df.to_json(orient="records", indent=2, date_format="iso")


def get_stock_window_analysis(symbol: str,
                               entry_days: str = "-7,-10,-15",
                               exit_day: int = 1) -> str:
    """
    Get price movement breakdown for a stock across different entry windows before ex-date.
    Shows win rate, avg return, high/low in window, and pre/post ex-date returns for each window.
    symbol: NSE ticker (e.g. TCS)
    entry_days: comma-separated entry days before ex-date, e.g. '-7,-10,-15'
    exit_day: days after ex-date to sell (default 1)
    """
    symbol = symbol.upper().strip()
    try:
        days = [int(d.strip()) for d in entry_days.split(",")]
    except Exception:
        days = [-7, -10, -15]
    df = queries.get_stock_window_analysis(symbol, entry_days=days, exit_day=exit_day)
    if df.empty:
        return json.dumps({"error": f"No window data for '{symbol}'. Check symbol or run pipeline."})
    return df.to_json(orient="records", indent=2, date_format="iso")


def get_stock_best_strategy(symbol: str) -> str:
    """
    Find the historically best entry/exit strategy for a specific stock.
    Returns ranked strategy combinations with win rate and avg return.
    symbol: NSE ticker symbol
    """
    symbol = symbol.upper().strip()
    df = queries.get_stock_best_strategy(symbol)
    if df.empty:
        return json.dumps({"error": f"Insufficient data for '{symbol}'. Need at least 3 past events."})
    return df.to_json(orient="records", indent=2)


def get_top_stocks(metric: str = "avg_return",
                   entry_day: int = -7,
                   exit_day: int = 1,
                   min_events: int = 5,
                   top_n: int = 15) -> str:
    """
    Find the top NSE stocks ranked by a chosen metric across all their dividend events.
    metric: 'avg_return' | 'win_rate' | 'pct_exceeds_2pct' | 'best_return'
    entry_day: days before ex-date (e.g. -7)
    exit_day: days after ex-date (e.g. 1)
    min_events: minimum past dividend events required (for reliability)
    top_n: how many stocks to return
    """
    df = queries.get_top_stocks_by_metric(metric, entry_day, exit_day, min_events, top_n)
    if df.empty:
        return json.dumps({"error": "No data. Run pipeline first."})
    return df.to_json(orient="records", indent=2)


def get_sector_analysis(entry_day: int = -7, exit_day: int = 1) -> str:
    """
    Compare dividend trading performance across NSE sectors.
    Shows which sectors produce best returns in a given strategy window.
    entry_day: e.g. -7 = 7 days before ex-date
    exit_day: e.g. 1 = 1 day after ex-date
    """
    df = queries.get_sector_analysis(entry_day, exit_day)
    if df.empty:
        return json.dumps({"error": "No sector data. Run pipeline first."})
    return df.to_json(orient="records", indent=2)


def rank_stocks(upcoming_stocks_json: str) -> str:
    """
    Rank a list of upcoming dividend stocks by historical probability of profit.
    upcoming_stocks_json: JSON array of objects with fields:
        symbol (required), ex_date, dividend_amount, dividend_yield, sector
    Example: '[{"symbol":"TCS","ex_date":"2026-08-10","dividend_yield":3.5}]'
    Returns ranked list with scores, best strategies, and recommendations.
    """
    import json as _json
    sys.path.insert(0, str(Path(__file__).parent.parent.parent))
    from ranking.stock_ranker import rank_upcoming_stocks

    try:
        upcoming = _json.loads(upcoming_stocks_json)
    except Exception:
        return json.dumps({"error": "Invalid JSON. Provide a JSON array."})

    rankings = rank_upcoming_stocks(upcoming)
    result = []
    for r in rankings:
        result.append({
            "rank": rankings.index(r) + 1,
            "symbol": r.symbol,
            "ex_date": r.ex_date,
            "dividend_yield": r.dividend_yield,
            "composite_score": r.composite_score,
            "confidence_tier": r.confidence_tier,
            "recommendation": r.recommendation,
            "hist_win_rate": r.hist_win_rate,
            "hist_avg_return": r.hist_avg_return,
            "hist_events_count": r.hist_events_count,
            "best_entry_day": r.best_entry_day,
            "best_exit_day": r.best_exit_day,
            "worst_drawdown": r.hist_worst_drawdown,
            "rationale": r.rationale,
        })
    return json.dumps(result, indent=2)
