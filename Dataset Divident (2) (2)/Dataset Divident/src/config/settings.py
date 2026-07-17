"""
Central configuration for the NSE Dividend Data Warehouse ETL pipeline.
"""

import os
from pathlib import Path

# ── Base paths ────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parents[2]

DATA_DIR       = BASE_DIR / "data"
DB_DIR         = BASE_DIR / "database"
LOG_DIR        = BASE_DIR / "logs"
EXPORTS_DIR    = BASE_DIR / "exports"
CSV_DIR        = EXPORTS_DIR / "csv"
EXCEL_DIR      = EXPORTS_DIR / "excel"
PRICES_DIR     = DATA_DIR / "daily_prices"

# ── Database ──────────────────────────────────────────────────────────────────
DB_PATH        = DB_DIR / "dividend_analysis.db"
DB_URL         = f"sqlite:///{DB_PATH}"

# ── Logging ───────────────────────────────────────────────────────────────────
ETL_LOG        = LOG_DIR / "etl.log"
VALIDATION_LOG = LOG_DIR / "validation_report.csv"

# ── Data sources ──────────────────────────────────────────────────────────────
# Priority: NSE → Yahoo Finance → fallback

# Yahoo Finance suffix for NSE symbols
YAHOO_NSE_SUFFIX = ".NS"

# Minimum years of historical data to fetch
MIN_HISTORY_YEARS = 5
PREFERRED_HISTORY_YEARS = 15          # fetch as far back as possible

# Maximum concurrent workers for parallel fetching
MAX_WORKERS = 8

# Seconds to wait between API calls to avoid rate-limiting
API_DELAY_SECONDS = 0.5

# Retry settings
MAX_RETRIES = 3
RETRY_BACKOFF = 2          # exponential backoff base (seconds)

# ── NSE public endpoints ──────────────────────────────────────────────────────
NSE_BASE_URL          = "https://www.nseindia.com"
NSE_EQUITY_LIST_URL   = f"{NSE_BASE_URL}/api/equity-stockIndices?index=SECURITIES%20IN%20F%26O"
NSE_ALL_SYMBOLS_URL   = f"{NSE_BASE_URL}/api/equity-master"
NSE_CORPORATE_ACTION  = f"{NSE_BASE_URL}/api/corporates-corporateActions"
NSE_DIVIDENDS_URL     = (
    f"{NSE_BASE_URL}/api/corporates-corporateActions"
    "?index=equities&section=dividends"
)

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept":          "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer":         "https://www.nseindia.com/",
}

# ── Date / numeric formats ────────────────────────────────────────────────────
DATE_FORMAT     = "%Y-%m-%d"
NSE_DATE_FORMAT = "%d-%b-%Y"          # e.g. 12-Jan-2024

# ── Dividend type mapping ─────────────────────────────────────────────────────
DIVIDEND_TYPE_MAP = {
    "interim":  "Interim",
    "final":    "Final",
    "special":  "Special",
    "annual":   "Final",
    "1st":      "Interim",
    "2nd":      "Interim",
    "3rd":      "Interim",
    "4th":      "Interim",
}

# ── Validation thresholds ─────────────────────────────────────────────────────
MAX_ALLOWED_PRICE_GAP_DAYS = 10       # flag if consecutive trading days gap > N
MIN_DIVIDEND_AMOUNT        = 0.01     # filter out zero/negative dividends
