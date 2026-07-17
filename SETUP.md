# NSE Dividend Analysis Agent — Setup Guide

## Prerequisites

- Python 3.10 or higher
- Git

---

## Step 1 — Clone the repository

```bash
git clone <repo-url>
cd divident_agent
```

---

## Step 2 — Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
python -m venv venv
venv\Scripts\activate
```

**Mac / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

---

## Step 3 — Install dependencies

```bash
pip install -r requirements.txt
pip install groq
```

---

## Step 4 — Add the dataset

The dataset folder is not in the repo (too large). Get it from the team and place it here:

```
divident_agent/
└── Dataset Divident (2) (2)/
    └── Dataset Divident/
        └── data/
            ├── companies.csv
            ├── dividend_events.csv
            └── daily_prices/
                ├── TCS.csv
                ├── INFY.csv
                └── ... (1772 stock files)
```

---

## Step 5 — Create the .env file

Create a file named `.env` in the project root with your Groq API key:

```
GROQ_API_KEY=your_groq_api_key_here
```

Get a free API key at: https://console.groq.com

---

## Step 6 — Run the pipeline (one-time setup, ~10–15 minutes)

This loads all 1,772 stocks and 15 years of data into DuckDB, computes all strategies, and discovers trading rules.

```bash
# Windows — set encoding first to avoid errors
$env:PYTHONIOENCODING = "utf-8"

# Run full pipeline
python cli.py pipeline
```

After this you will have a local `analytics/dividend_analytics.duckdb` file (~400MB).

---

## Step 7 — Verify everything is working

```bash
python cli.py status
```

You should see all tables with green checkmarks and row counts like:
- `raw_daily_prices` — ~50 million rows
- `dividend_windows` — ~697,715 rows
- `strategy_summary` — 84 rows
- `discovered_rules` — 459 rows

---

## Daily Commands

### Fetch today's upcoming NSE dividends (live from NSE API)
```bash
python cli.py live
python cli.py live --days 60    # look 60 days ahead
```

### Run short-selling analysis (stocks that fall after ex-date)
```bash
python cli.py short-analysis
```

### View top strategies report
```bash
python cli.py report
```

### Ask the AI agent a question
```bash
# Interactive chat
python cli.py agent

# Single question
python cli.py agent -q "Which stocks have the highest win rate for dividend trading?"
python cli.py agent -q "Show me the best strategy for high yield stocks"
python cli.py agent -q "Which stocks fall the most after ex-date?"
python cli.py agent -q "What are the upcoming dividend stocks I should buy this week?"
```

---

## Troubleshooting

**UnicodeEncodeError on Windows:**
```powershell
$env:PYTHONIOENCODING = "utf-8"
```
Run this in every new terminal before using the project.

**Groq API errors:**
- Make sure `.env` file has a valid `GROQ_API_KEY`
- Get a free key at https://console.groq.com

**Pipeline fails midway:**
```bash
# Re-run only the failed phase instead of restarting everything
python cli.py pipeline --phase load       # reload raw data
python cli.py pipeline --phase enrich     # recompute dividend windows
python cli.py pipeline --phase backtest   # rerun strategy backtesting
python cli.py pipeline --phase discover   # rerun statistical rule discovery
```

**Start fresh (wipes and rebuilds the DB):**
```bash
python cli.py pipeline --reset
```
