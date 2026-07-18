"""
AI Agent Runner — conversational interface using Groq API with tool-use.

Usage:
    python -m agent.agent_runner
    python -m agent.agent_runner --question "Which sector has best dividend returns?"
"""

import sys
import json
import argparse
from pathlib import Path

from groq import Groq
from rich.console import Console
from rich.panel import Panel
from rich.markdown import Markdown

sys.path.insert(0, str(Path(__file__).parent.parent))
import config
from agent.tools.strategy_tools import (
    query_strategy_performance,
    get_best_strategies,
    get_all_strategies_ranked,
    get_discovered_rules,
)
from agent.tools.stock_tools import (
    get_stock_dividend_history,
    get_stock_window_analysis,
    get_stock_best_strategy,
    get_sector_analysis,
    rank_stocks,
    get_top_stocks,
)
from agent.tools.risk_tools import (
    get_risk_metrics,
    get_drawdown_analysis,
)
from agent.tools.live_tools import (
    get_upcoming_dividends,
    get_short_analysis,
    get_best_short_stocks,
)

console = Console()

# ── Tool definitions (OpenAI format — same as Groq expects) ──────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "query_strategy_performance",
            "description": "Get historical win rate and return for a specific entry/exit strategy combination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_day": {"type": "integer", "description": "Trading days before ex-date (negative, e.g. -7)"},
                    "exit_day":  {"type": "integer", "description": "Trading days after ex-date (0=ex-date, 1=1 day after)"},
                    "yield_bucket": {"type": "string", "description": "Optional: 'low' (<1%), 'mid' (1-3%), or 'high' (>3%). Omit for all."},
                    "sector": {"type": "string", "description": "Optional: sector name. Omit for all sectors."},
                },
                "required": ["entry_day", "exit_day"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_best_strategies",
            "description": "Find the historically best-performing strategies that meet minimum win rate and return thresholds.",
            "parameters": {
                "type": "object",
                "properties": {
                    "min_win_rate": {"type": "number", "description": "Minimum win rate (0–1), default 0.60"},
                    "min_sample":   {"type": "integer", "description": "Minimum number of historical trades, default 30"},
                    "target_return":{"type": "number", "description": "Minimum average return (%), default 2.0"},
                    "top_n":        {"type": "integer", "description": "Number of results, default 15"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_discovered_rules",
            "description": "Get statistically validated trading rules discovered from historical data (passed significance tests p<0.05).",
            "parameters": {
                "type": "object",
                "properties": {
                    "min_win_rate": {"type": "number", "description": "Minimum win rate filter, default 0.60"},
                    "min_sample":   {"type": "integer", "description": "Minimum trades required, default 30"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_top_stocks",
            "description": "Find the top NSE stocks ranked by avg return, win rate, or best single return across all their dividend events. Use this when asked which stocks have highest returns, best performance, or top win rates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "metric":     {"type": "string", "description": "'avg_return' (default), 'win_rate', 'pct_exceeds_2pct', or 'best_return'"},
                    "entry_day":  {"type": "integer", "description": "Days before ex-date, default -7"},
                    "exit_day":   {"type": "integer", "description": "Days after ex-date, default 1"},
                    "min_events": {"type": "integer", "description": "Minimum past events for reliability, default 5"},
                    "top_n":      {"type": "integer", "description": "Number of stocks to return, default 15"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_dividend_history",
            "description": "Get full dividend event history and performance for a specific NSE stock.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "NSE ticker symbol, e.g. TCS, INFY, RELIANCE"},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_window_analysis",
            "description": "Get price movement breakdown for a stock for specific entry windows (e.g. 7, 10, 15 days) before ex-dividend date. Use this when asked about price movement N days before ex-date, or to compare performance across different entry timings for a stock.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol":      {"type": "string", "description": "NSE ticker symbol, e.g. TCS, INFY"},
                    "entry_days":  {"type": "string", "description": "Comma-separated entry days before ex-date, e.g. '-7,-10,-15'. Default: '-7,-10,-15'"},
                    "exit_day":    {"type": "integer", "description": "Days after ex-date to sell. Default: 1"},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_best_strategy",
            "description": "Find the historically best entry/exit strategy for a specific NSE stock.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "NSE ticker symbol"},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sector_analysis",
            "description": "Compare dividend trading performance across all NSE sectors for a given strategy window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_day": {"type": "integer", "description": "Entry timing, default -7"},
                    "exit_day":  {"type": "integer", "description": "Exit timing, default 1"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rank_stocks",
            "description": "Score and rank a list of upcoming dividend stocks by probability of profit.",
            "parameters": {
                "type": "object",
                "properties": {
                    "upcoming_stocks_json": {
                        "type": "string",
                        "description": 'JSON array: [{"symbol":"TCS","ex_date":"2026-08-10","dividend_yield":3.5}]',
                    },
                },
                "required": ["upcoming_stocks_json"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_risk_metrics",
            "description": "Get risk metrics (VaR, max drawdown, worst-case) for a strategy or specific stock.",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_day":    {"type": "integer"},
                    "exit_day":     {"type": "integer"},
                    "yield_bucket": {"type": "string", "description": "Optional: 'low', 'mid', or 'high'. Omit for all."},
                    "symbol":       {"type": "string", "description": "Optional: specific stock symbol"},
                },
                "required": ["entry_day", "exit_day"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_upcoming_dividends",
            "description": "Fetch upcoming NSE dividend events from NSE live API, ranked by historical probability of profit. Use when asked about upcoming dividends, which stocks to buy now, or current dividend opportunities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days_ahead": {"type": "integer", "description": "Days ahead to look, default 30"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_short_analysis",
            "description": "Get post ex-date fall analysis — how much stocks fall after ex-dividend date, short selling win rates, and leverage-adjusted returns.",
            "parameters": {
                "type": "object",
                "properties": {
                    "yield_bucket": {"type": "string", "description": "Filter by 'low', 'mid', or 'high' yield. Omit for all."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_best_short_stocks",
            "description": "Find stocks that fall most consistently after ex-dividend date — best candidates for short selling post ex-date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "min_events": {"type": "integer", "description": "Minimum past events for reliability, default 5"},
                    "top_n":      {"type": "integer", "description": "Number of stocks to return, default 15"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_drawdown_analysis",
            "description": "Find the worst historical loss scenarios across all dividend events.",
            "parameters": {
                "type": "object",
                "properties": {
                    "top_n_worst": {"type": "integer", "description": "Number of worst events to return, default 10"},
                },
                "required": [],
            },
        },
    },
]

# ── Tool dispatcher ───────────────────────────────────────────────────────────

TOOL_MAP = {
    "query_strategy_performance": query_strategy_performance,
    "get_best_strategies":        get_best_strategies,
    "get_all_strategies_ranked":  get_all_strategies_ranked,
    "get_discovered_rules":       get_discovered_rules,
    "get_stock_dividend_history": get_stock_dividend_history,
    "get_stock_window_analysis":  get_stock_window_analysis,
    "get_stock_best_strategy":    get_stock_best_strategy,
    "get_sector_analysis":        get_sector_analysis,
    "rank_stocks":                rank_stocks,
    "get_top_stocks":             get_top_stocks,
    "get_upcoming_dividends":     get_upcoming_dividends,
    "get_short_analysis":         get_short_analysis,
    "get_best_short_stocks":      get_best_short_stocks,
    "get_risk_metrics":           get_risk_metrics,
    "get_drawdown_analysis":      get_drawdown_analysis,
}


MAX_TOOL_RESULT_CHARS = 3000   # keep each tool result small for Groq context limit

_NONE_VALS = {"none", "null", "all", "any", "n/a", "", "undefined"}

def _sanitise_args(args: dict) -> dict:
    """Replace model hallucinated 'none'/'all' strings with Python None."""
    clean = {}
    for k, v in args.items():
        if isinstance(v, str) and v.lower() in _NONE_VALS:
            clean[k] = None
        else:
            clean[k] = v
    return clean


def call_tool(name: str, input_args: dict) -> str:
    fn = TOOL_MAP.get(name)
    if not fn:
        return json.dumps({"error": f"Unknown tool: {name}"})
    try:
        result = fn(**_sanitise_args(input_args))
        # Truncate large results — parse JSON, keep top rows, re-serialise
        if len(result) > MAX_TOOL_RESULT_CHARS:
            try:
                data = json.loads(result)
                if isinstance(data, list):
                    data = data[:10]   # keep top 10 rows
                    result = json.dumps(data, indent=2)
                elif isinstance(data, dict) and "error" not in data:
                    result = json.dumps(data, indent=2)
            except Exception:
                pass
            if len(result) > MAX_TOOL_RESULT_CHARS:
                result = result[:MAX_TOOL_RESULT_CHARS] + "\n... (truncated)"
        return result
    except Exception as e:
        return json.dumps({"error": str(e)})


# ── Agent loop ────────────────────────────────────────────────────────────────

def load_system_prompt() -> str:
    prompt_path = Path(__file__).parent / "prompts" / "system_prompt.txt"
    if prompt_path.exists():
        return prompt_path.read_text(encoding="utf-8")
    return "You are a dividend trading analyst for NSE stocks."


def run_agent(question: str | None = None) -> None:
    if not config.GROQ_API_KEY:
        console.print("[red]Error: GROQ_API_KEY not set. Add it to a .env file.[/red]")
        sys.exit(1)

    client = Groq(api_key=config.GROQ_API_KEY)
    system_prompt = load_system_prompt()
    messages: list[dict] = [{"role": "system", "content": system_prompt}]

    console.print(Panel(
        "[bold cyan]NSE Dividend Analysis Agent[/bold cyan] (powered by Groq)\n"
        "Ask me anything about dividend trading strategies, stock performance, or risk.\n"
        "Type 'exit' or 'quit' to stop.",
        expand=False
    ))

    def trim_messages() -> None:
        # Keep system prompt + last 6 exchanges (system is index 0)
        if len(messages) > 13:
            del messages[1:len(messages) - 12]

    def _parse_xml_tool_call(error_body: dict) -> tuple[str, dict] | None:
        """Groq sometimes returns tool calls in <function=name({...})> XML format.
        Parse and execute them manually when the API rejects them."""
        import re
        text = error_body.get("error", {}).get("failed_generation", "")
        m = re.search(r"<function=(\w+)[^{]*(\{.*?\})</function>", text, re.DOTALL)
        if m:
            name, args_str = m.group(1), m.group(2)
            try:
                return name, json.loads(args_str)
            except Exception:
                pass
        return None

    def process_question(user_input: str) -> None:
        trim_messages()
        messages.append({"role": "user", "content": user_input})

        while True:
            try:
                response = client.chat.completions.create(
                    model=config.GROQ_MODEL,
                    messages=messages,
                    tools=TOOLS,
                    tool_choice="auto",
                    max_tokens=4096,
                    parallel_tool_calls=False,
                )
            except Exception as api_err:
                # Handle XML-format tool call that Groq rejected
                err_body = getattr(api_err, "body", {}) or {}
                parsed = _parse_xml_tool_call(err_body)
                if parsed:
                    name, args = parsed
                    console.print(f"  [dim]-> Calling: {name}({str(args)[:80]})[/dim]")
                    result = call_tool(name, args)
                    # Inject as a fake assistant+tool exchange so the loop continues
                    fake_id = "xml_fallback_0"
                    messages.append({"role": "assistant", "content": "", "tool_calls": [
                        {"id": fake_id, "type": "function",
                         "function": {"name": name, "arguments": json.dumps(args)}}
                    ]})
                    messages.append({"role": "tool", "tool_call_id": fake_id, "content": result})
                    continue  # re-enter loop so model can now respond in text
                # Unrecoverable error
                console.print(f"[red]API error: {api_err}[/red]")
                break

            msg = response.choices[0].message
            finish_reason = response.choices[0].finish_reason

            # Print text response if any
            if msg.content:
                console.print(Panel(Markdown(msg.content), title="[green]Agent[/green]", expand=False))

            # No tool calls — done
            if finish_reason == "stop" or not msg.tool_calls:
                messages.append({"role": "assistant", "content": msg.content or ""})
                break

            # Execute tool calls
            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in msg.tool_calls
            ]})

            for tc in msg.tool_calls:
                args = json.loads(tc.function.arguments)
                console.print(f"  [dim]-> Calling: {tc.function.name}({str(args)[:80]})[/dim]")
                result = call_tool(tc.function.name, args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

    if question:
        process_question(question)
        return

    # Interactive loop
    while True:
        try:
            user_input = console.input("\n[bold yellow]You:[/bold yellow] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit", "q"):
            console.print("[dim]Goodbye.[/dim]")
            break

        process_question(user_input)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NSE Dividend Analysis Agent")
    parser.add_argument("--question", "-q", type=str, default=None,
                        help="Single question (non-interactive mode)")
    args = parser.parse_args()
    run_agent(question=args.question)
