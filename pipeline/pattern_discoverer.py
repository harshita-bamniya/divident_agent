"""
Pattern Discoverer — finds statistically significant trading rules.

Tests every (entry_day × exit_day × yield_bucket × sector × momentum_slice)
combination for statistical significance using binomial test and t-test.
Writes validated rules to discovered_rules table.
"""

import sys
import time
import uuid
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from db.loader import get_connection

console = Console()


def _binomial_test_win_rate(win_count: int, n: int, p0: float = 0.5) -> float:
    """One-sided binomial test: H0: win_rate <= p0. Returns p-value."""
    result = stats.binomtest(win_count, n, p0, alternative="greater")
    return result.pvalue


def _ttest_mean(returns: np.ndarray, target: float = 0.0) -> float:
    """One-sided t-test: H0: mean <= target. Returns p-value."""
    if len(returns) < 3 or np.std(returns) == 0:
        return 1.0
    t_stat, p_two = stats.ttest_1samp(returns, target)
    return p_two / 2 if t_stat > 0 else 1.0


def discover_rules_from_windows(con, min_n: int = 30,
                                 p_threshold: float = 0.05) -> list[dict]:
    """
    Slice dividend_windows by multiple dimensions and test each slice.
    Returns list of validated rules.
    """
    rules = []

    # Load the full windows table once (fits in RAM for 1M rows)
    console.print("Loading dividend_windows for pattern discovery...")
    df = con.execute("""
        SELECT event_id, symbol, entry_day, exit_day, yield_bucket, sector,
               gross_return_pct, momentum_20d, rsi_at_entry,
               is_profitable, exceeds_2pct, exceeds_5pct,
               volatility_20d, dividend_yield
        FROM dividend_windows
        WHERE gross_return_pct IS NOT NULL
    """).df()
    console.print(f"  Loaded {len(df):,} rows")

    # Momentum tercile labels
    df["momentum_tercile"] = pd.qcut(df["momentum_20d"].dropna(),
                                      q=3, labels=["low", "mid", "high"],
                                      duplicates="drop").reindex(df.index)

    # RSI zone
    df["rsi_zone"] = pd.cut(df["rsi_at_entry"],
                             bins=[0, 30, 50, 70, 100],
                             labels=["oversold", "neutral_low", "neutral_high", "overbought"],
                             include_lowest=True)

    # Volatility quintile
    df["vol_quintile"] = pd.qcut(df["volatility_20d"].dropna(),
                                  q=5, labels=["q1","q2","q3","q4","q5"],
                                  duplicates="drop").reindex(df.index)

    slice_configs = [
        # (filter_field, filter_op, values_list)
        ("yield_bucket",    "=",       ["low", "mid", "high"]),
        ("momentum_tercile","=",       ["low", "mid", "high"]),
        ("rsi_zone",        "=",       ["oversold", "neutral_low", "neutral_high", "overbought"]),
        ("vol_quintile",    "=",       ["q1", "q2", "q3", "q4", "q5"]),
    ]

    total_tests = (len(config.ENTRY_DAYS) * len(config.EXIT_DAYS) *
                   sum(len(v) for _, _, v in slice_configs) + 1)
    console.print(f"Running ~{total_tests:,} statistical tests...")

    def test_slice(mask: pd.Series, description: str, filter_field: str,
                   filter_op: str, filter_value: str,
                   entry_day: int, exit_day: int) -> dict | None:
        sub = df[mask & (df["entry_day"] == entry_day) & (df["exit_day"] == exit_day)]
        n = len(sub)
        if n < min_n:
            return None

        returns = sub["gross_return_pct"].values
        win_count = int(sub["is_profitable"].sum())
        win_rate = win_count / n

        p_binomial = _binomial_test_win_rate(win_count, n, p0=0.5)
        p_ttest    = _ttest_mean(returns, target=0.0)
        p_2pct     = _ttest_mean(returns, target=2.0)

        avg_return = float(np.mean(returns))
        pct_2pct   = float(sub["exceeds_2pct"].mean())

        # Only keep if statistically significant AND economically meaningful
        if p_binomial > p_threshold and p_ttest > p_threshold:
            return None
        if win_rate < config.MIN_WIN_RATE:
            return None

        return {
            "rule_id":       str(uuid.uuid4()),
            "description":   description,
            "entry_day":     entry_day,
            "exit_day":      exit_day,
            "filter_field":  filter_field,
            "filter_op":     filter_op,
            "filter_value":  str(filter_value),
            "win_rate":      round(win_rate, 4),
            "avg_return":    round(avg_return, 4),
            "pct_exceeds_2pct": round(pct_2pct, 4),
            "sample_size":   n,
            "p_binomial":    round(p_binomial, 6),
            "p_ttest":       round(p_ttest, 6),
            "p_ttest_2pct":  round(p_2pct, 6),
            "confidence":    round(1 - max(p_binomial, p_ttest), 4),
        }

    for ed in config.ENTRY_DAYS:
        for xd in config.EXIT_DAYS:

            # No-filter baseline
            sub = df[(df["entry_day"] == ed) & (df["exit_day"] == xd)]
            n = len(sub)
            if n >= min_n:
                returns = sub["gross_return_pct"].values
                win_count = int(sub["is_profitable"].sum())
                win_rate = win_count / n
                p_b = _binomial_test_win_rate(win_count, n)
                p_t = _ttest_mean(returns)
                if p_b <= p_threshold or p_t <= p_threshold:
                    if win_rate >= config.MIN_WIN_RATE:
                        rules.append({
                            "rule_id":     str(uuid.uuid4()),
                            "description": (f"Buy {abs(ed)}d before ex-date, sell {xd}d after "
                                            f"[All stocks] | win={win_rate:.0%} n={n}"),
                            "entry_day":   ed, "exit_day": xd,
                            "filter_field": "none", "filter_op": "none", "filter_value": "ALL",
                            "win_rate":    round(win_rate, 4),
                            "avg_return":  round(float(np.mean(returns)), 4),
                            "pct_exceeds_2pct": round(float(sub["exceeds_2pct"].mean()), 4),
                            "sample_size": n,
                            "p_binomial":  round(p_b, 6),
                            "p_ttest":     round(p_t, 6),
                            "p_ttest_2pct": round(_ttest_mean(returns, 2.0), 6),
                            "confidence":  round(1 - max(p_b, p_t), 4),
                        })

            # Sliced rules
            for field, op, values in slice_configs:
                if field not in df.columns:
                    continue
                for val in values:
                    mask = df[field] == val
                    desc = (f"Buy {abs(ed)}d before ex-date, sell {xd}d after "
                            f"[{field}={val}] | win=? n=?")
                    rule = test_slice(mask, desc, field, op, val, ed, xd)
                    if rule:
                        rule["description"] = (
                            f"Buy {abs(ed)}d before ex-date, sell {xd}d after "
                            f"[{field}={val}] | win={rule['win_rate']:.0%} n={rule['sample_size']}"
                        )
                        rules.append(rule)

    return rules


def run_pattern_discoverer() -> None:
    console.rule("[bold cyan]Phase 4: Pattern Discoverer[/bold cyan]")
    t0 = time.time()
    con = get_connection()

    rules = discover_rules_from_windows(
        con,
        min_n=config.MIN_SAMPLE_SIZE,
        p_threshold=config.P_VALUE_THRESHOLD,
    )

    console.print(f"\nFound {len(rules):,} statistically significant rules")

    if rules:
        df_rules = pd.DataFrame(rules)
        con.execute("DROP TABLE IF EXISTS discovered_rules")
        con.execute("""
            CREATE TABLE discovered_rules AS SELECT * FROM df_rules
        """)

        # Display top rules
        top = df_rules.nlargest(15, "win_rate")[
            ["entry_day", "exit_day", "filter_field", "filter_value",
             "win_rate", "avg_return", "pct_exceeds_2pct", "sample_size", "confidence"]
        ].copy()
        top["win_rate"] = (top["win_rate"] * 100).round(1).astype(str) + "%"
        top["avg_return"] = top["avg_return"].round(2).astype(str) + "%"
        top["pct_exceeds_2pct"] = (top["pct_exceeds_2pct"] * 100).round(1).astype(str) + "%"

        table = Table(title="Top Discovered Rules by Win Rate", show_lines=True)
        for col in top.columns:
            table.add_column(col, style="cyan" if "return" in col else "")
        for _, row in top.iterrows():
            table.add_row(*[str(v) for v in row])
        console.print(table)

    con.close()
    elapsed = time.time() - t0
    console.print(f"\n[bold green]Pattern discovery complete in {elapsed:.1f}s[/bold green]")


if __name__ == "__main__":
    run_pattern_discoverer()
