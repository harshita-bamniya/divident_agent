# Dividend Analysis Agent — Complete Implementation Plan

**Date**: 2026-07-17  
**Scope**: Production-grade quantitative research platform for NSE dividend trading strategies  
**Data**: 1,772 stocks · 24,458 dividend events · 15 years OHLCV · 1.3 GB SQLite warehouse

---

## 1. What We Are Building

An AI-powered Dividend Analysis Agent — a fully automated quantitative research system that:

1. Ingests and normalises all historical dividend + price data into an analytical database
2. Computes 60+ features per dividend event (returns, drawdowns, volume, momentum)
3. Discovers statistically significant entry/exit strategies from data alone
4. Ranks upcoming dividend stocks by risk-adjusted probability of profit
5. Answers natural-language investment questions via an LLM agent with tool-use
6. Prepares ML-ready feature matrices for future supervised learning

---

## 2. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     DATA LAYER                                  │
│  Raw CSVs (1,772 stocks)  →  Analytical SQLite DB (DuckDB)     │
│  dividend_events · daily_prices · companies                     │
└───────────────────────┬─────────────────────────────────────────┘
                        │
┌───────────────────────▼─────────────────────────────────────────┐
│                  PROCESSING PIPELINE                            │
│  1. Event Enricher  →  window_returns, drawdowns, volume_ratio  │
│  2. Feature Engineer  →  60+ analytical features per event      │
│  3. Strategy Backtester  →  all (entry_day × exit_day) pairs    │
│  4. Pattern Discoverer  →  statistical significance testing     │
└───────────────────────┬─────────────────────────────────────────┘
                        │
┌───────────────────────▼─────────────────────────────────────────┐
│                  INTELLIGENCE LAYER                             │
│  Strategy Engine  →  ranked rule discovery                      │
│  Ranking Engine   →  per-stock scoring for upcoming events      │
│  Risk Engine      →  drawdown, VaR, recovery time              │
└───────────────────────┬─────────────────────────────────────────┘
                        │
┌───────────────────────▼─────────────────────────────────────────┐
│                  AGENT LAYER (Claude API)                       │
│  Natural-language Q&A with tool-use over analytics DB           │
│  CLI interface + optional FastAPI REST endpoints                │
└─────────────────────────────────────────────────────────────────┘
```

---

## 3. Folder Structure

```
divident_agent/
├── IMPLEMENTATION_PLAN.md          ← this file
│
├── agent/                          ← AI agent layer
│   ├── __init__.py
│   ├── agent_runner.py             ← main conversational loop (Claude API)
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── strategy_tools.py       ← query strategy results
│   │   ├── ranking_tools.py        ← rank upcoming stocks
│   │   ├── risk_tools.py           ← risk metrics queries
│   │   ├── pattern_tools.py        ← pattern discovery queries
│   │   └── stock_tools.py          ← per-stock history queries
│   └── prompts/
│       └── system_prompt.txt       ← agent system prompt
│
├── pipeline/                       ← data processing pipeline
│   ├── __init__.py
│   ├── run_pipeline.py             ← CLI entrypoint: python -m pipeline.run_pipeline
│   ├── event_enricher.py           ← computes per-event windows & raw metrics
│   ├── feature_engineer.py         ← builds 60+ ML-ready features
│   ├── strategy_backtester.py      ← all entry×exit combinations
│   └── pattern_discoverer.py       ← statistical rule discovery
│
├── db/                             ← database layer
│   ├── __init__.py
│   ├── loader.py                   ← loads CSVs into analytical DuckDB
│   ├── schema.sql                  ← analytical schema (separate from source ETL DB)
│   └── queries.py                  ← reusable parameterised queries
│
├── ranking/                        ← ranking & recommendation engine
│   ├── __init__.py
│   ├── stock_ranker.py             ← score upcoming dividend stocks
│   └── recommendation_engine.py   ← produce final ranked list with rationale
│
├── analytics/                      ← analytical DB (DuckDB)
│   └── dividend_analytics.duckdb  ← generated; not in git
│
├── data/                           ← symlink or copy of source data
│   └── (same as Dataset Divident structure)
│
├── exports/
│   ├── strategies/                 ← discovered strategy reports (JSON + CSV)
│   ├── rankings/                   ← ranked stock lists
│   └── ml_features/               ← ML-ready Parquet feature matrices
│
├── config.py                       ← all constants, paths, model IDs
├── requirements.txt
└── cli.py                          ← unified CLI: pipeline | agent | rank | report
```

---

## 4. Database Schema (Analytical Layer — DuckDB)

We create a **second database** (DuckDB) alongside the existing SQLite ETL warehouse. DuckDB is columnar and 10–100× faster for analytical queries. The source SQLite is read-only.

### 4.1 `dividend_windows` (core analytical table)

One row per (symbol × ex_dividend_date × entry_day × exit_day) pair.

```sql
CREATE TABLE dividend_windows (
    -- identity
    event_id          TEXT,
    symbol            TEXT,
    ex_date           DATE,
    dividend_amount   REAL,
    dividend_yield    REAL,
    dividend_type     TEXT,

    -- window definition
    entry_day         INTEGER,  -- e.g. -10 = 10 trading days before ex-date
    exit_day          INTEGER,  -- e.g. +5  = 5 trading days after ex-date

    -- prices at entry/exit
    entry_date        DATE,
    exit_date         DATE,
    entry_price       REAL,     -- adjusted_close
    exit_price        REAL,
    ex_date_price     REAL,

    -- return metrics
    gross_return_pct  REAL,     -- (exit - entry) / entry × 100
    ex_date_gap_pct   REAL,     -- (ex_date_open - prev_close) / prev_close × 100
    pre_ex_return_pct REAL,     -- (ex_date - entry) / entry × 100
    post_ex_return_pct REAL,    -- (exit - ex_date) / ex_date × 100

    -- risk metrics
    max_upside_pct    REAL,     -- max high in window vs entry
    max_drawdown_pct  REAL,     -- max low in window vs entry (negative)
    window_volatility REAL,     -- std dev of daily returns in window

    -- volume
    avg_volume_pre    REAL,     -- avg volume 20 days before entry
    avg_volume_window REAL,     -- avg volume in holding window
    volume_ratio      REAL,     -- window / pre-window

    -- momentum
    momentum_20d      REAL,     -- return over 20 days before entry
    momentum_5d       REAL,     -- return over 5 days before entry
    rsi_at_entry      REAL,     -- 14-day RSI at entry

    -- outcome flags
    is_profitable     BOOLEAN,
    exceeds_2pct      BOOLEAN,
    exceeds_5pct      BOOLEAN,
    hit_max_drawdown  REAL,

    PRIMARY KEY (event_id, entry_day, exit_day)
);
```

### 4.2 `event_features` (ML feature matrix)

One row per dividend event with all engineered features (no entry/exit dimension).

```sql
CREATE TABLE event_features (
    event_id              TEXT PRIMARY KEY,
    symbol                TEXT,
    ex_date               DATE,

    -- dividend characteristics
    dividend_amount       REAL,
    dividend_yield        REAL,
    yield_quintile        INTEGER,  -- 1–5
    dividend_type         TEXT,

    -- pre-event price behaviour
    price_trend_20d       REAL,
    price_trend_5d        REAL,
    price_momentum_rank   REAL,     -- percentile vs all NSE stocks
    volatility_20d        REAL,
    rsi_14d               REAL,
    price_vs_52w_high     REAL,     -- % below 52-week high
    price_vs_52w_low      REAL,

    -- volume features
    volume_trend_10d      REAL,
    volume_spike_pre      REAL,     -- vol spike in 3d before ex-date

    -- historical performance (same stock, past events)
    hist_win_rate         REAL,     -- win rate of past events for this stock
    hist_avg_return       REAL,
    hist_events_count     INTEGER,

    -- sector features
    sector                TEXT,
    sector_avg_win_rate   REAL,

    -- labels (for future ML)
    best_return_achievable REAL,
    best_strategy_entry   INTEGER,
    best_strategy_exit    INTEGER,
    label_profitable      BOOLEAN,
    label_exceeds_2pct    BOOLEAN
);
```

### 4.3 `strategy_summary` (backtested strategy results)

```sql
CREATE TABLE strategy_summary (
    entry_day        INTEGER,
    exit_day         INTEGER,
    yield_bucket     TEXT,     -- 'low' <1%, 'mid' 1–3%, 'high' >3%
    sector           TEXT,     -- NULL = all sectors

    total_trades     INTEGER,
    win_count        INTEGER,
    win_rate         REAL,
    avg_return       REAL,
    median_return    REAL,
    std_return       REAL,
    sharpe_ratio     REAL,
    avg_max_drawdown REAL,
    pct_exceeds_2pct REAL,
    pct_exceeds_5pct REAL,
    best_return      REAL,
    worst_return     REAL,

    PRIMARY KEY (entry_day, exit_day, yield_bucket, sector)
);
```

### 4.4 `discovered_rules` (strategy discovery output)

```sql
CREATE TABLE discovered_rules (
    rule_id          TEXT PRIMARY KEY,
    description      TEXT,     -- human-readable rule
    entry_day        INTEGER,
    exit_day         INTEGER,
    filter_field     TEXT,     -- e.g. 'dividend_yield'
    filter_op        TEXT,     -- '>', '<', 'between', '='
    filter_value     TEXT,
    win_rate         REAL,
    avg_return       REAL,
    sample_size      INTEGER,
    confidence       REAL,     -- statistical confidence (binomial test p-value)
    created_at       TIMESTAMP
);
```

---

## 5. Processing Pipeline (Step-by-Step)

### Phase 1 — Data Loading (`db/loader.py`)
1. Read source SQLite (existing `dividend_analysis.db`) via SQLAlchemy
2. Load `companies`, `dividend_events`, `daily_prices` into DuckDB
3. Build indexes on `(symbol, trading_date)` and `(symbol, ex_dividend_date)`

### Phase 2 — Event Enrichment (`pipeline/event_enricher.py`)
For each dividend event:
1. Find trading-day calendar for the stock (using its actual price dates, not calendar)
2. Locate ex-date position in trading calendar
3. For each (entry_day, exit_day) combination in the defined grid:
   - entry_days: [-15, -10, -7, -5, -3, -1]
   - exit_days: [0, +1, +3, +5, +7, +10, +15]
   - 6 × 7 = 42 combinations per event
4. Compute all return, drawdown, volatility, volume metrics
5. Write to `dividend_windows` table

### Phase 3 — Feature Engineering (`pipeline/feature_engineer.py`)
For each dividend event (not per window):
1. Compute momentum (5d, 20d) at each possible entry point
2. Compute RSI-14 at each entry point
3. Compute volume ratio (window vs baseline)
4. Look up historical events for same stock → compute hit-rate
5. Assign yield quintile, sector averages
6. Write to `event_features`

### Phase 4 — Strategy Backtesting (`pipeline/strategy_backtester.py`)
1. Group `dividend_windows` by (entry_day, exit_day, yield_bucket, sector)
2. Compute aggregate statistics: win_rate, avg_return, Sharpe, max_drawdown
3. Write to `strategy_summary`

### Phase 5 — Pattern Discovery (`pipeline/pattern_discoverer.py`)
1. Iterate over all strategies
2. Slice by yield bucket, sector, momentum tercile, volatility quintile
3. Apply binomial test: is win_rate > 50% statistically significant?
4. Apply t-test: is avg_return > 0 statistically significant?
5. Filter: p < 0.05, sample_size >= 30
6. Write top rules to `discovered_rules`

---

## 6. Feature Engineering (60+ Features)

### Price Features (at each entry point)
- `close_to_52w_high` — % below 52-week high
- `close_to_52w_low` — % above 52-week low  
- `momentum_5d`, `momentum_10d`, `momentum_20d` — price momentum
- `volatility_5d`, `volatility_20d` — rolling std dev of returns
- `rsi_14` — Relative Strength Index
- `avg_true_range` — ATR volatility measure
- `price_vs_sma20`, `price_vs_sma50` — relative to moving averages

### Volume Features
- `volume_ratio_5d` — avg vol last 5d vs 20d baseline
- `volume_spike_pre3d` — vol in 3 days before ex-date vs baseline
- `volume_trend` — slope of volume trend

### Dividend Features
- `dividend_amount`, `dividend_yield`
- `yield_quintile` — 1–5 bucketing
- `days_since_last_dividend` — consistency indicator
- `dividend_growth_rate` — vs previous year
- `dividend_type_encoded` — Interim / Final / Special

### Historical Stock Features (same stock, prior events)
- `hist_win_rate` — historical success rate for this stock
- `hist_avg_return` — average historical return
- `hist_events_count` — number of past events (data reliability)
- `hist_consistency` — std dev of past returns (low = consistent)

### Sector / Market Features
- `sector_avg_win_rate` — sector-level historical win rate
- `sector_avg_return` — sector-level average return

### Event Labels (targets for ML)
- `is_profitable` (gross_return > 0)
- `exceeds_1pct`, `exceeds_2pct`, `exceeds_5pct`
- `best_achievable_return` — max return across all strategy windows
- `optimal_entry_day`, `optimal_exit_day`

---

## 7. Strategy Discovery Engine

The engine runs systematically over the backtested data:

```
For each (entry_day × exit_day):
  For each slice (yield_bucket × sector × momentum_tercile):
    If sample_size >= 30:
      Run binomial test (win_rate > 50%)
      Run t-test (mean_return > 0)
      Run t-test (mean_return > 2%)
      If p < 0.05:
        Record rule with: entry, exit, slice conditions, win_rate, avg_return, n
```

Output: a ranked table of statistically validated trading rules.

Example discovered rule:
> "Buying 8–10 trading days before ex-date for stocks with dividend yield > 3%, momentum_20d > 5%, wins 76% of the time with avg return 2.4% (n=312, p=0.001)"

---

## 8. Ranking Engine (for Upcoming Events)

Given a list of upcoming dividend stocks:
1. Fetch each stock's latest price data
2. Compute all real-time features (momentum, RSI, volume, etc.)
3. Look up best applicable discovered rule (entry/exit timing)
4. Compute composite score:
   ```
   score = (win_rate × 0.4) + (avg_return_normalized × 0.3) + (hist_win_rate × 0.2) + (sharpe_normalized × 0.1)
   ```
5. Apply risk penalty for high drawdown history
6. Output: ranked list with entry date, exit date, expected return, confidence

---

## 9. AI Agent Design

### Agent Type: Tool-Use Agent (Claude API)
- Model: `claude-sonnet-5` (latest, most capable)
- Tools: 8 specialized Python functions exposed as Claude tools
- Interface: CLI conversational loop + optional REST API

### Tools Exposed to Claude
| Tool | Description |
|------|-------------|
| `query_strategy_performance` | Get win_rate/return for specific entry/exit combo |
| `discover_best_strategies` | Find top-N statistically significant rules |
| `rank_upcoming_stocks` | Score and rank stocks with upcoming dividends |
| `get_stock_history` | Full dividend history for a specific stock |
| `get_risk_metrics` | Drawdown, VaR, worst-case for a strategy/stock |
| `get_sector_analysis` | Sector-level performance aggregates |
| `get_pattern_analysis` | Pattern discovery for a specific condition |
| `get_feature_distribution` | Statistical distribution of any feature |

### System Prompt Key Instructions
- You are a quantitative dividend analyst with access to 15 years of NSE data
- Always cite sample sizes and p-values when making statistical claims
- Always mention the best historical strategy entry/exit window
- Always warn about risks and past worst-case scenarios
- Format monetary figures in ₹, percentages with 2 decimal places

---

## 10. Modules Summary

| Module | Responsibility |
|--------|----------------|
| `db/loader.py` | Load source data into DuckDB analytical DB |
| `db/queries.py` | Reusable parameterised queries |
| `pipeline/event_enricher.py` | Compute returns/drawdowns for all event windows |
| `pipeline/feature_engineer.py` | Build 60+ analytical features per event |
| `pipeline/strategy_backtester.py` | Aggregate strategy statistics |
| `pipeline/pattern_discoverer.py` | Statistical rule discovery |
| `ranking/stock_ranker.py` | Score upcoming dividend stocks |
| `ranking/recommendation_engine.py` | Final ranked output with rationale |
| `agent/agent_runner.py` | Claude API conversational loop |
| `agent/tools/*.py` | Tool implementations (DB queries) |
| `cli.py` | Unified CLI entrypoint |

---

## 11. Implementation Roadmap

### Phase 1 — Foundation (Database + Pipeline)
- [x] Understand source data structure
- [ ] Write `db/loader.py` — load CSVs into DuckDB
- [ ] Write `db/schema.sql` — analytical schema
- [ ] Write `pipeline/event_enricher.py` — core computation
- [ ] Write `pipeline/feature_engineer.py`
- [ ] Write `pipeline/strategy_backtester.py`
- [ ] Write `pipeline/pattern_discoverer.py`
- [ ] Write `pipeline/run_pipeline.py` — orchestrator

### Phase 2 — Ranking + Recommendations
- [ ] Write `ranking/stock_ranker.py`
- [ ] Write `ranking/recommendation_engine.py`

### Phase 3 — Agent Layer
- [ ] Write `agent/tools/*.py` — 8 tool implementations
- [ ] Write `agent/agent_runner.py` — Claude API loop
- [ ] Write `agent/prompts/system_prompt.txt`

### Phase 4 — CLI + Reports
- [ ] Write `cli.py`
- [ ] Export discovered strategies to CSV/JSON
- [ ] Export ML feature matrix to Parquet

---

## 12. Key Design Decisions

1. **DuckDB over SQLite for analytics** — columnar, vectorised, 10–100× faster for aggregates over millions of rows
2. **All windows pre-computed** — 24,458 events × 42 windows = ~1M rows; run once, query instantly
3. **Trading-day calendar from actual price data** — more accurate than NSE calendar logic
4. **Adjusted close for returns** — removes split/bonus distortion
5. **Statistical tests before rule publication** — no rule accepted without p < 0.05 and n ≥ 30
6. **Agent as thin orchestration layer** — all heavy computation is in the pipeline; agent only queries pre-computed tables
7. **Parquet ML export** — standard format compatible with scikit-learn, XGBoost, PyTorch

---

## 13. Requirements

```
duckdb>=0.10.0
pandas>=2.0.0
numpy>=1.24.0
scipy>=1.11.0
anthropic>=0.25.0
rich>=13.0.0        # CLI formatting
typer>=0.9.0        # CLI framework
sqlalchemy>=2.0.0   # read source SQLite
pyarrow>=14.0.0     # Parquet export
ta>=0.11.0          # technical indicators (RSI, ATR)
```
