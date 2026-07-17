"""Agent tools: strategy performance queries."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))
from db import queries


def query_strategy_performance(entry_day: int, exit_day: int,
                                yield_bucket: str | None = None,
                                sector: str | None = None) -> str:
    """
    Get historical performance for a specific entry/exit strategy.
    entry_day: trading days before ex-date (negative, e.g. -7)
    exit_day:  trading days after ex-date (0 = ex-date itself)
    yield_bucket: 'low', 'mid', 'high', or None for all
    sector: sector name or None for all
    """
    df = queries.get_strategy_performance(entry_day, exit_day, yield_bucket, sector)
    if df.empty:
        return json.dumps({"error": f"No data for entry={entry_day}, exit={exit_day}"})
    return df.to_json(orient="records", indent=2)


def get_best_strategies(min_win_rate: float = 0.60,
                        min_sample: int = 30,
                        target_return: float = 2.0,
                        top_n: int = 15) -> str:
    """
    Find the top-performing strategies that meet minimum criteria.
    min_win_rate: minimum win rate (0–1), default 0.60 = 60%
    min_sample: minimum number of historical trades
    target_return: minimum average return (%) required
    top_n: number of strategies to return
    """
    df = queries.get_best_strategies(min_win_rate, min_sample, target_return, top_n)
    if df.empty:
        return json.dumps({"message": "No strategies found matching criteria. Try lowering thresholds."})
    return df.to_json(orient="records", indent=2)


def get_all_strategies_ranked() -> str:
    """Get all backtested strategies ranked by composite score (win_rate × return / risk)."""
    df = queries.get_all_strategies_ranked()
    return df.head(30).to_json(orient="records", indent=2)


def get_discovered_rules(min_win_rate: float = 0.60, min_sample: int = 30) -> str:
    """
    Get statistically validated trading rules discovered from historical data.
    These are rules that passed significance tests (p < 0.05).
    min_win_rate: filter by minimum win rate
    min_sample: minimum trades required for validity
    """
    df = queries.get_discovered_rules(min_win_rate, min_sample)
    if df.empty:
        return json.dumps({"message": "No rules in database yet. Run the pipeline first."})
    return df.head(20).to_json(orient="records", indent=2)
