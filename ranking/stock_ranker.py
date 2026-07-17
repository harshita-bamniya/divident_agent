"""
Stock Ranker — scores stocks with upcoming dividend events.

Given a list of (symbol, ex_date, dividend_amount, dividend_yield),
looks up their historical patterns and assigns a composite rank score.
"""

import sys
from pathlib import Path
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()


@dataclass
class StockRanking:
    symbol: str
    ex_date: str
    dividend_amount: float
    dividend_yield: float | None
    yield_bucket: str
    sector: str | None

    # historical metrics
    hist_win_rate: float | None = None
    hist_avg_return: float | None = None
    hist_events_count: int = 0
    hist_worst_drawdown: float | None = None
    hist_return_std: float | None = None

    # best strategy from historical data
    best_entry_day: int | None = None
    best_exit_day: int | None = None
    strategy_win_rate: float | None = None
    strategy_avg_return: float | None = None
    strategy_pct_2pct: float | None = None

    # composite score
    composite_score: float = 0.0
    confidence_tier: str = "low"      # low / medium / high
    recommendation: str = "NEUTRAL"   # BUY / NEUTRAL / AVOID

    # human-readable
    rationale: str = ""


def _yield_bucket(yield_pct: float | None) -> str:
    if yield_pct is None:
        return "unknown"
    if yield_pct < 1.0:
        return "low"
    if yield_pct < 3.0:
        return "mid"
    return "high"


def rank_upcoming_stocks(upcoming: list[dict]) -> list[StockRanking]:
    """
    upcoming: list of dicts with keys:
        symbol, ex_date, dividend_amount, dividend_yield (optional), sector (optional)
    Returns: sorted list of StockRanking (highest score first)
    """
    if not upcoming:
        return []

    con = get_connection(read_only=True)

    # Check which tables exist
    tables = set(con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
    ).df()["table_name"].tolist())

    has_windows = "dividend_windows" in tables
    has_strategy = "strategy_summary" in tables
    has_features = "event_features" in tables

    rankings = []

    for item in upcoming:
        symbol = item["symbol"]
        ex_date = item.get("ex_date", "")
        div_amount = item.get("dividend_amount", 0)
        div_yield = item.get("dividend_yield")
        sector = item.get("sector")
        yb = _yield_bucket(div_yield)

        r = StockRanking(
            symbol=symbol,
            ex_date=ex_date,
            dividend_amount=div_amount,
            dividend_yield=div_yield,
            yield_bucket=yb,
            sector=sector,
        )

        if has_windows:
            # Historical win rate for this stock (best strategy window)
            hist = con.execute("""
                SELECT
                    COUNT(DISTINCT event_id) AS n_events,
                    AVG(gross_return_pct)    AS avg_return,
                    STDDEV(gross_return_pct) AS std_return,
                    SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
                    MIN(max_drawdown_pct)    AS worst_drawdown
                FROM dividend_windows
                WHERE symbol = ? AND entry_day = -7 AND exit_day = 1
            """, [symbol]).df()

            if not hist.empty and hist["n_events"].iloc[0] > 0:
                r.hist_events_count = int(hist["n_events"].iloc[0])
                r.hist_avg_return = float(hist["avg_return"].iloc[0] or 0)
                r.hist_win_rate = float(hist["win_rate"].iloc[0] or 0)
                r.hist_worst_drawdown = float(hist["worst_drawdown"].iloc[0] or 0)
                r.hist_return_std = float(hist["std_return"].iloc[0] or 0)

            # Best strategy for this specific stock
            best = con.execute("""
                SELECT entry_day, exit_day,
                       SUM(CASE WHEN is_profitable THEN 1 ELSE 0 END)*1.0/COUNT(*) AS win_rate,
                       AVG(gross_return_pct) AS avg_return,
                       SUM(CASE WHEN exceeds_2pct THEN 1 ELSE 0 END)*1.0/COUNT(*) AS pct_2pct,
                       COUNT(*) AS n
                FROM dividend_windows
                WHERE symbol = ?
                GROUP BY entry_day, exit_day
                HAVING COUNT(*) >= 3
                ORDER BY win_rate DESC, avg_return DESC
                LIMIT 1
            """, [symbol]).df()

            if not best.empty:
                r.best_entry_day = int(best["entry_day"].iloc[0])
                r.best_exit_day = int(best["exit_day"].iloc[0])
                r.strategy_win_rate = float(best["win_rate"].iloc[0] or 0)
                r.strategy_avg_return = float(best["avg_return"].iloc[0] or 0)
                r.strategy_pct_2pct = float(best["pct_2pct"].iloc[0] or 0)

        if has_strategy:
            # Global strategy performance for this yield bucket
            global_strat = con.execute("""
                SELECT win_rate, avg_return, pct_exceeds_2pct, total_trades
                FROM strategy_summary
                WHERE entry_day = -7 AND exit_day = 1
                  AND yield_bucket = ? AND sector = 'ALL'
                LIMIT 1
            """, [yb]).df()

        # ── Composite score ────────────────────────────────────────────────────
        # 40% historical win rate + 30% avg return (normalised) + 20% stock consistency + 10% yield
        score = 0.0
        if r.hist_win_rate is not None:
            score += r.hist_win_rate * 40

        if r.hist_avg_return is not None:
            # normalise return: 5% return = 1.0
            score += min(r.hist_avg_return / 5.0, 1.0) * 30

        if r.hist_events_count >= 5:
            score += 10   # reliability bonus

        if r.hist_return_std is not None and r.hist_return_std > 0 and r.hist_avg_return is not None:
            sharpe = r.hist_avg_return / r.hist_return_std
            score += min(sharpe * 5, 10)

        if div_yield is not None:
            score += min(div_yield / 5.0, 1.0) * 10

        r.composite_score = round(score, 2)

        # Confidence tier
        if r.hist_events_count >= 10:
            r.confidence_tier = "high"
        elif r.hist_events_count >= 5:
            r.confidence_tier = "medium"
        else:
            r.confidence_tier = "low"

        # Recommendation
        if r.hist_win_rate is not None and r.hist_win_rate >= 0.65 and r.hist_avg_return and r.hist_avg_return >= 2.0:
            r.recommendation = "BUY"
        elif r.hist_win_rate is not None and r.hist_win_rate < 0.45:
            r.recommendation = "AVOID"
        else:
            r.recommendation = "NEUTRAL"

        # Rationale
        parts = []
        if r.hist_events_count > 0:
            parts.append(f"{r.hist_events_count} past events")
        if r.hist_win_rate is not None:
            parts.append(f"{r.hist_win_rate:.0%} win rate")
        if r.hist_avg_return is not None:
            parts.append(f"avg return {r.hist_avg_return:.1f}%")
        if r.best_entry_day is not None:
            parts.append(f"best entry: {abs(r.best_entry_day)}d before, exit: {r.best_exit_day}d after")
        if r.hist_worst_drawdown is not None:
            parts.append(f"worst drawdown: {r.hist_worst_drawdown:.1f}%")
        r.rationale = " | ".join(parts) if parts else "Insufficient historical data"

        rankings.append(r)

    con.close()
    rankings.sort(key=lambda x: x.composite_score, reverse=True)
    return rankings


def display_rankings(rankings: list[StockRanking]) -> None:
    table = Table(title="Dividend Stock Rankings", show_lines=True)
    cols = ["#", "Symbol", "Ex-Date", "Yield%", "Score", "Conf", "Rec",
            "Win%", "Avg Ret%", "Best Entry", "Best Exit", "Rationale"]
    styles = {"Score": "cyan", "Win%": "green", "Rec": "bold"}

    for col in cols:
        table.add_column(col, style=styles.get(col, ""))

    for i, r in enumerate(rankings, 1):
        color = "green" if r.recommendation == "BUY" else ("red" if r.recommendation == "AVOID" else "yellow")
        table.add_row(
            str(i),
            r.symbol,
            r.ex_date,
            f"{r.dividend_yield:.1f}%" if r.dividend_yield else "-",
            str(r.composite_score),
            r.confidence_tier,
            f"[{color}]{r.recommendation}[/{color}]",
            f"{r.hist_win_rate:.0%}" if r.hist_win_rate else "-",
            f"{r.hist_avg_return:.1f}%" if r.hist_avg_return else "-",
            str(r.best_entry_day) if r.best_entry_day else "-",
            str(r.best_exit_day) if r.best_exit_day else "-",
            r.rationale[:60],
        )

    console.print(table)
