"""
BSE fallback price fetcher for symbols that fail on Yahoo Finance .NS suffix.
Tries .BO (BSE) suffix when .NS returns no data. Includes retry on 401/network errors.
"""

import time
import pandas as pd
import yfinance as yf
from datetime import date, timedelta

from src.config.settings import API_DELAY_SECONDS, PREFERRED_HISTORY_YEARS
from src.utils.logger import get_logger

log = get_logger(__name__)

FETCH_START = (date.today() - timedelta(days=365 * PREFERRED_HISTORY_YEARS)).strftime("%Y-%m-%d")
FETCH_END   = date.today().strftime("%Y-%m-%d")
SUFFIXES    = [".NS", ".BO"]


def _download(ticker_sym: str, start: str, end: str) -> pd.DataFrame:
    """Download with up to 3 retries on transient errors."""
    for attempt in range(3):
        try:
            df = yf.download(
                ticker_sym,
                start=start,
                end=end,
                auto_adjust=False,
                actions=False,
                progress=False,
                threads=False,
            )
            return df if df is not None else pd.DataFrame()
        except Exception as exc:
            wait = 2 ** attempt
            log.debug(f"{ticker_sym} attempt {attempt+1} failed: {exc} — retrying in {wait}s")
            time.sleep(wait)
    return pd.DataFrame()


def fetch_prices_with_fallback(symbol: str, start: str = FETCH_START, end: str = FETCH_END) -> tuple:
    """
    Try .NS then .BO suffix.
    Returns (DataFrame, suffix_used) or (empty DataFrame, "").
    """
    for suffix in SUFFIXES:
        ticker_sym = symbol + suffix
        df = _download(ticker_sym, start, end)

        if df is None or df.empty:
            time.sleep(API_DELAY_SECONDS)
            continue

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]

        df = df.reset_index()
        df.rename(columns={
            "Date":      "trading_date",
            "Open":      "open",
            "High":      "high",
            "Low":       "low",
            "Close":     "close",
            "Adj Close": "adjusted_close",
            "Volume":    "volume",
        }, inplace=True)

        df["symbol"]          = symbol
        df["delivery_volume"] = None
        df["source"]          = f"Yahoo_Finance{suffix}"
        df["trading_date"]    = pd.to_datetime(df["trading_date"]).dt.date

        for col in ["open", "high", "low", "close", "adjusted_close", "volume"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        df = df.dropna(subset=["close"])
        df = df[df["close"] > 0]
        df = df.drop_duplicates(subset=["trading_date"])
        df = df.sort_values("trading_date").reset_index(drop=True)

        cols = ["symbol", "trading_date", "open", "high", "low",
                "close", "adjusted_close", "volume", "delivery_volume", "source"]
        df = df[[c for c in cols if c in df.columns]]

        if not df.empty:
            log.debug(f"{symbol}: {len(df)} rows via {suffix}")
            time.sleep(API_DELAY_SECONDS)
            return df, suffix

        time.sleep(API_DELAY_SECONDS)

    return pd.DataFrame(), ""
