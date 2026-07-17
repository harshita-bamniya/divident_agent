"""
Fetches complete historical daily OHLCV price data for NSE companies.

Primary source: Yahoo Finance (yfinance) — most reliable free source for
long historical NSE data.
Fallback: NSE historical data API.
"""

import time
from datetime import date, timedelta
from typing import Optional

import pandas as pd
import yfinance as yf

from src.config.settings import (
    YAHOO_NSE_SUFFIX, API_DELAY_SECONDS,
    PREFERRED_HISTORY_YEARS, MIN_HISTORY_YEARS
)
from src.utils.helpers import format_date, safe_float
from src.utils.logger import get_logger

log = get_logger(__name__)

# Go back as far as yfinance allows (max ~20 years for NSE)
FETCH_START = (date.today() - timedelta(days=365 * PREFERRED_HISTORY_YEARS)).strftime("%Y-%m-%d")
FETCH_END   = date.today().strftime("%Y-%m-%d")


# ── Yahoo Finance ─────────────────────────────────────────────────────────────

def _fetch_yahoo_prices(symbol: str, start: str = FETCH_START, end: str = FETCH_END) -> pd.DataFrame:
    """
    Download full OHLCV history from Yahoo Finance.
    Returns DataFrame with standardised columns, empty if failed.
    """
    ticker_sym = symbol + YAHOO_NSE_SUFFIX
    try:
        df = yf.download(
            ticker_sym,
            start=start,
            end=end,
            auto_adjust=False,       # keep unadjusted + adj_close separate
            actions=False,
            progress=False,
            threads=False,
        )
        if df is None or df.empty:
            return pd.DataFrame()

        # Flatten multi-index columns if present (yfinance ≥0.2)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]

        df = df.reset_index()
        df.rename(columns={
            "Date":        "trading_date",
            "Open":        "open",
            "High":        "high",
            "Low":         "low",
            "Close":       "close",
            "Adj Close":   "adjusted_close",
            "Volume":      "volume",
        }, inplace=True)

        df["symbol"]          = symbol
        df["delivery_volume"] = None
        df["source"]          = "Yahoo_Finance"
        df["trading_date"]    = pd.to_datetime(df["trading_date"]).dt.date

        # Keep only required columns
        cols = ["symbol", "trading_date", "open", "high", "low",
                "close", "adjusted_close", "volume", "delivery_volume", "source"]
        df = df[[c for c in cols if c in df.columns]]
        return df

    except Exception as exc:
        log.debug(f"Yahoo price fetch failed for {symbol}: {exc}")
        return pd.DataFrame()


# ── NSE historical data API ───────────────────────────────────────────────────

def _fetch_nse_prices(symbol: str, start: str = FETCH_START, end: str = FETCH_END) -> pd.DataFrame:
    """
    NSE provides historical price data for individual symbols.
    Endpoint documented at https://www.nseindia.com/api/historical/cm/equity
    """
    from src.fetchers.nse_session import nse_get
    url = "https://www.nseindia.com/api/historical/cm/equity"
    params = {
        "symbol":    symbol,
        "series":    '["EQ"]',
        "from":      pd.to_datetime(start).strftime("%d-%m-%Y"),
        "to":        pd.to_datetime(end).strftime("%d-%m-%Y"),
        "csv":       "true",
    }
    data = nse_get(url, params=params)
    if not data:
        return pd.DataFrame()

    rows = data if isinstance(data, list) else data.get("data", [])
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    col_map = {
        "CH_TIMESTAMP":   "trading_date",
        "CH_OPENING_PRICE": "open",
        "CH_TRADE_HIGH_PRICE": "high",
        "CH_TRADE_LOW_PRICE":  "low",
        "CH_CLOSING_PRICE":    "close",
        "CH_LAST_TRADED_PRICE":"adjusted_close",
        "CH_TOT_TRADED_QTY":   "volume",
        "CH_DELIV_QTY":        "delivery_volume",
    }
    df.rename(columns={k: v for k, v in col_map.items() if k in df.columns}, inplace=True)
    if "trading_date" in df.columns:
        df["trading_date"] = pd.to_datetime(df["trading_date"], errors="coerce").dt.date
    df["symbol"] = symbol
    df["source"] = "NSE_API"

    cols = ["symbol", "trading_date", "open", "high", "low",
            "close", "adjusted_close", "volume", "delivery_volume", "source"]
    df = df[[c for c in cols if c in df.columns]]
    return df


# ── Public API ────────────────────────────────────────────────────────────────

def fetch_prices_for_symbol(
    symbol: str,
    start: str = FETCH_START,
    end:   str = FETCH_END,
) -> pd.DataFrame:
    """
    Returns complete OHLCV DataFrame for the symbol.
    Tries Yahoo Finance first; falls back to NSE API.
    """
    df = _fetch_yahoo_prices(symbol, start, end)
    if df.empty:
        log.debug(f"{symbol}: Yahoo prices empty, trying NSE API...")
        df = _fetch_nse_prices(symbol, start, end)

    if not df.empty:
        # Ensure numeric columns
        for col in ["open", "high", "low", "close", "adjusted_close", "volume"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        # Drop rows with no close price
        df = df.dropna(subset=["close"])
        df = df.sort_values("trading_date").drop_duplicates(subset=["symbol", "trading_date"])

    log.debug(f"{symbol}: {len(df)} price rows fetched.")
    return df


def fetch_prices_incremental(symbol: str, last_date: date) -> pd.DataFrame:
    """Fetch only new records since last_date (for incremental updates)."""
    start = (last_date + timedelta(days=1)).strftime("%Y-%m-%d")
    return fetch_prices_for_symbol(symbol, start=start)
