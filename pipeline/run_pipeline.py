"""
Pipeline orchestrator — runs all phases in order.

Usage:
    python -m pipeline.run_pipeline                     # full run
    python -m pipeline.run_pipeline --phase load        # only load data
    python -m pipeline.run_pipeline --phase enrich      # only event enrichment
    python -m pipeline.run_pipeline --phase backtest    # only backtesting
    python -m pipeline.run_pipeline --phase discover    # only pattern discovery
    python -m pipeline.run_pipeline --phase features    # only feature engineering
    python -m pipeline.run_pipeline --reset             # drop DB and start fresh
"""

import sys
import time
import argparse
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

sys.path.insert(0, str(Path(__file__).parent.parent))

console = Console()

PHASES = ["load", "enrich", "backtest", "discover", "features"]


def run(phase: str | None = None, reset: bool = False) -> None:
    t_total = time.time()
    target_phases = [phase] if phase else PHASES

    console.print(Panel(
        f"[bold cyan]Dividend Analysis Pipeline[/bold cyan]\n"
        f"Phases: {', '.join(target_phases)}\n"
        f"Reset: {reset}",
        expand=False
    ))

    if "load" in target_phases:
        from db.loader import run_loader
        run_loader(reset=reset)

    if "enrich" in target_phases:
        from pipeline.event_enricher import run_event_enricher
        resume = not reset
        run_event_enricher(resume=resume)

    if "backtest" in target_phases:
        from pipeline.strategy_backtester import run_backtester
        run_backtester()

    if "discover" in target_phases:
        from pipeline.pattern_discoverer import run_pattern_discoverer
        run_pattern_discoverer()

    if "features" in target_phases:
        from pipeline.feature_engineer import run_feature_engineer
        run_feature_engineer()

    elapsed = time.time() - t_total
    console.print(Panel(
        f"[bold green]Pipeline complete in {elapsed/60:.1f} minutes[/bold green]",
        expand=False
    ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Dividend Analysis Pipeline")
    parser.add_argument("--phase", choices=PHASES, default=None,
                        help="Run a specific phase only")
    parser.add_argument("--reset", action="store_true",
                        help="Drop analytical DB and start from scratch")
    args = parser.parse_args()
    run(phase=args.phase, reset=args.reset)
