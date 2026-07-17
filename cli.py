"""
Unified CLI for the Dividend Analysis Agent.

Commands:
    python cli.py pipeline          -- run full data pipeline
    python cli.py pipeline --phase load
    python cli.py agent             -- interactive AI agent
    python cli.py agent -q "..."    -- single question
    python cli.py rank              -- rank upcoming stocks interactively
    python cli.py report            -- print top strategies summary
    python cli.py status            -- show DB status
"""

import sys
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

sys.path.insert(0, str(Path(__file__).parent))

app = typer.Typer(
    name="dividend-agent",
    help="NSE Dividend Analysis Agent — find profitable dividend trading strategies.",
    add_completion=False,
)
console = Console()

PHASES = ["load", "enrich", "backtest", "discover", "features"]


@app.command()
def pipeline(
    phase: str = typer.Option(None, help=f"Run specific phase: {', '.join(PHASES)}"),
    reset: bool = typer.Option(False, "--reset", help="Drop DB and rebuild from scratch"),
):
    """Run the data processing pipeline."""
    from pipeline.run_pipeline import run
    run(phase=phase, reset=reset)


@app.command()
def agent(
    question: str = typer.Option(None, "-q", "--question", help="Single question (non-interactive)"),
):
    """Launch the AI dividend analysis agent."""
    from agent.agent_runner import run_agent
    run_agent(question=question)


@app.command()
def status():
    """Show analytical database status."""
    import config
    from db.loader import get_connection

    if not config.ANALYTICS_DB.exists():
        console.print(Panel("[red]Analytical database not found.[/red]\nRun: python cli.py pipeline", expand=False))
        return

    con = get_connection(read_only=True)

    tables = con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
    ).df()["table_name"].tolist()

    table = Table(title="Analytical Database Status", show_lines=True)
    table.add_column("Table", style="cyan")
    table.add_column("Rows", justify="right")
    table.add_column("Status")

    expected = {
        "raw_companies": "Source companies",
        "raw_dividend_events": "Source dividend events",
        "raw_daily_prices": "Source daily prices",
        "dividend_windows": "Event enrichment (core)",
        "strategy_summary": "Backtested strategies",
        "discovered_rules": "Statistical rules",
        "event_features": "ML feature matrix",
    }

    for tname, desc in expected.items():
        if tname in tables:
            n = con.execute(f"SELECT COUNT(*) FROM {tname}").fetchone()[0]
            table.add_row(tname, f"{n:,}", f"[green]✓[/green] {desc}")
        else:
            table.add_row(tname, "-", f"[red]✗ Missing[/red] — run pipeline")

    console.print(table)
    db_size = config.ANALYTICS_DB.stat().st_size / (1024 ** 2)
    console.print(f"\nDB: {config.ANALYTICS_DB}\nSize: {db_size:.1f} MB")
    con.close()


@app.command()
def report():
    """Print top strategy summary from analytical database."""
    from db.loader import get_connection
    import config

    if not config.ANALYTICS_DB.exists():
        console.print("[red]Run pipeline first.[/red]")
        return

    con = get_connection(read_only=True)

    try:
        # Top strategies overall
        df = con.execute("""
            SELECT entry_day, exit_day, yield_bucket,
                   total_trades,
                   ROUND(win_rate*100,1) || '%' as win_rate,
                   ROUND(avg_return,2) || '%' as avg_return,
                   ROUND(pct_exceeds_2pct*100,1) || '%' as pct_2pct,
                   ROUND(avg_max_drawdown,2) || '%' as avg_dd,
                   ROUND(sharpe_ratio,2) as sharpe
            FROM strategy_summary
            WHERE sector = 'ALL' AND total_trades >= 30
            ORDER BY win_rate DESC, avg_return DESC
            LIMIT 20
        """).df()

        table = Table(title="Top 20 Strategies (All Sectors)", show_lines=True)
        for col in df.columns:
            table.add_column(col, style="green" if "return" in col or "win" in col else "")
        for _, row in df.iterrows():
            table.add_row(*[str(v) for v in row])
        console.print(table)

        # Top rules
        if "discovered_rules" in [r[0] for r in con.execute("SHOW TABLES").fetchall()]:
            rules = con.execute("""
                SELECT description, ROUND(win_rate*100,1)||'%' as win_rate,
                       ROUND(avg_return,2)||'%' as avg_return,
                       sample_size, ROUND(confidence,3) as confidence
                FROM discovered_rules
                ORDER BY win_rate DESC
                LIMIT 10
            """).df()
            if not rules.empty:
                rtable = Table(title="Top Discovered Rules", show_lines=True)
                for col in rules.columns:
                    rtable.add_column(col)
                for _, row in rules.iterrows():
                    rtable.add_row(*[str(v) for v in row])
                console.print(rtable)

    except Exception as e:
        console.print(f"[red]Error: {e}[/red]\nRun pipeline first.")
    finally:
        con.close()


@app.command()
def live(
    days: int = typer.Option(30, "--days", help="Days ahead to look for upcoming dividends"),
):
    """Fetch upcoming NSE dividend events and rank them live."""
    from pipeline.nse_live_fetcher import run_live_fetcher
    run_live_fetcher(days_ahead=days)


@app.command()
def short_analysis():
    """Analyse post ex-date price falls — short selling opportunities."""
    from pipeline.post_exdate_analysis import run_post_exdate_analysis
    run_post_exdate_analysis()


@app.command()
def rank(
    stocks: str = typer.Option(
        None, "--stocks",
        help='JSON array: \'[{"symbol":"TCS","ex_date":"2026-08-20","dividend_yield":3.5}]\''
    ),
):
    """Rank upcoming dividend stocks by probability of profit."""
    from ranking.stock_ranker import rank_upcoming_stocks, display_rankings

    if not stocks:
        console.print("[yellow]Enter upcoming stocks as JSON (or press Enter for a demo):[/yellow]")
        raw = input().strip()
        if not raw:
            # Demo data
            upcoming = [
                {"symbol": "TCS", "ex_date": "2026-08-20", "dividend_yield": 3.5},
                {"symbol": "INFY", "ex_date": "2026-08-25", "dividend_yield": 2.8},
                {"symbol": "RELIANCE", "ex_date": "2026-09-01", "dividend_yield": 0.4},
                {"symbol": "HDFCBANK", "ex_date": "2026-08-18", "dividend_yield": 1.2},
                {"symbol": "ITC", "ex_date": "2026-08-30", "dividend_yield": 4.1},
            ]
        else:
            upcoming = json.loads(raw)
    else:
        upcoming = json.loads(stocks)

    rankings = rank_upcoming_stocks(upcoming)
    display_rankings(rankings)


if __name__ == "__main__":
    app()
