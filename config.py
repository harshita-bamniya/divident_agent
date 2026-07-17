"""Central configuration for the Dividend Analysis Agent."""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent

# ── Source data (read-only ETL output) ────────────────────────────────────────
SOURCE_DIR = BASE_DIR / "Dataset Divident (2) (2)" / "Dataset Divident"
SOURCE_SQLITE = SOURCE_DIR / "database" / "dividend_analysis.db"
DATA_DIR = SOURCE_DIR / "data"
PRICES_DIR = DATA_DIR / "daily_prices"
COMPANIES_CSV = DATA_DIR / "companies.csv"
DIVIDEND_EVENTS_CSV = DATA_DIR / "dividend_events.csv"
CORPORATE_ACTIONS_CSV = DATA_DIR / "corporate_actions.csv"

# ── Analytical database (DuckDB) ──────────────────────────────────────────────
ANALYTICS_DIR = BASE_DIR / "analytics"
ANALYTICS_DB = ANALYTICS_DIR / "dividend_analytics.duckdb"

# ── Exports ───────────────────────────────────────────────────────────────────
EXPORTS_DIR = BASE_DIR / "exports"
STRATEGIES_EXPORT = EXPORTS_DIR / "strategies"
RANKINGS_EXPORT = EXPORTS_DIR / "rankings"
ML_FEATURES_EXPORT = EXPORTS_DIR / "ml_features"

# ── Strategy windows ──────────────────────────────────────────────────────────
ENTRY_DAYS = [-15, -10, -7, -5, -3, -1]    # trading days before ex-date
EXIT_DAYS  = [0, 1, 3, 5, 7, 10, 15]       # trading days after ex-date (0 = ex-date itself)

# ── Statistical thresholds ────────────────────────────────────────────────────
MIN_SAMPLE_SIZE = 30          # minimum trades to consider a strategy valid
P_VALUE_THRESHOLD = 0.05      # significance level
MIN_WIN_RATE = 0.50           # rule must beat coin flip
TARGET_RETURN_2PCT = 2.0      # primary profitability target (%)
TARGET_RETURN_5PCT = 5.0

# ── Dividend yield buckets ────────────────────────────────────────────────────
YIELD_BUCKETS = {
    "low":    (0.0, 1.0),
    "mid":    (1.0, 3.0),
    "high":   (3.0, 1000.0),
}

# ── Groq API ──────────────────────────────────────────────────────────────────
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = "llama-3.3-70b-versatile"   # best Groq model for tool-use

# ── Misc ──────────────────────────────────────────────────────────────────────
PIPELINE_BATCH_SIZE = 500     # symbols per batch for event enrichment
RSI_PERIOD = 14
MOMENTUM_PERIODS = [5, 10, 20]
VOLATILITY_PERIODS = [5, 20]
VOLUME_BASELINE_DAYS = 20
