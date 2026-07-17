"""
Data cleaning routines for companies, dividend events, prices, and corporate actions.
"""

import re
from datetime import date, datetime
from typing import Optional

import pandas as pd

from src.config.settings import MIN_DIVIDEND_AMOUNT, DATE_FORMAT
from src.utils.helpers import parse_date, format_date, safe_float, normalise_dividend_type
from src.utils.logger import get_logger

log = get_logger(__name__)


# ── Companies ─────────────────────────────────────────────────────────────────

def clean_companies(records: list[dict]) -> list[dict]:
    """Normalise and deduplicate company records."""
    cleaned = []
    seen_symbols = set()
    seen_isins   = set()

    for rec in records:
        symbol = str(rec.get("symbol", "")).strip().upper()
        if not symbol or symbol in seen_symbols:
            continue

        isin = rec.get("isin")
        if isin:
            isin = str(isin).strip().upper()
            if len(isin) != 12:
                isin = None
            elif isin in seen_isins:
                isin = None            # duplicate ISIN across symbols – clear it
            else:
                seen_isins.add(isin)

        seen_symbols.add(symbol)
        cleaned.append({
            "symbol":       symbol,
            "company_name": str(rec.get("company_name", symbol)).strip(),
            "isin":         isin,
            "sector":       rec.get("sector") or None,
            "industry":     rec.get("industry") or None,
            "source":       rec.get("source", "unknown"),
        })

    log.info(f"Companies after cleaning: {len(cleaned)} (from {len(records)} raw)")
    return cleaned


# ── Dividend events ───────────────────────────────────────────────────────────

def clean_dividend_events(records: list[dict]) -> list[dict]:
    """
    Validate, normalise, and deduplicate dividend events.
    Removes:
      - Events with missing or invalid ex_dividend_date
      - Events with dividend_amount <= MIN_DIVIDEND_AMOUNT
      - Duplicate (symbol, ex_dividend_date, dividend_amount) tuples
    """
    cleaned = []
    seen = set()

    for rec in records:
        symbol = str(rec.get("symbol", "")).strip().upper()
        if not symbol:
            continue

        ex_date = format_date(rec.get("ex_dividend_date"))
        if not ex_date:
            log.debug(f"Skipping dividend event for {symbol}: missing ex_dividend_date")
            continue

        amount = safe_float(rec.get("dividend_amount"), 0.0)
        if amount is None or amount < MIN_DIVIDEND_AMOUNT:
            log.debug(f"Skipping {symbol} {ex_date}: amount {amount} below threshold")
            continue

        key = (symbol, ex_date, round(amount, 4))
        if key in seen:
            continue
        seen.add(key)

        cleaned.append({
            "symbol":           symbol,
            "ex_dividend_date": ex_date,
            "record_date":      format_date(rec.get("record_date")),
            "dividend_amount":  round(amount, 4),
            "dividend_yield":   safe_float(rec.get("dividend_yield")),
            "dividend_type":    normalise_dividend_type(str(rec.get("dividend_type", ""))),
            "announcement_date":format_date(rec.get("announcement_date")),
            "source":           rec.get("source", "unknown"),
        })

    log.info(f"Dividend events after cleaning: {len(cleaned)} (from {len(records)} raw)")
    return cleaned


# ── Daily prices ──────────────────────────────────────────────────────────────

def clean_price_dataframe(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """
    Clean a per-symbol OHLCV DataFrame:
      - Drop rows where close is null
      - Remove duplicates on trading_date
      - Sort ascending by date
      - Ensure numeric types
      - Fill missing adjusted_close with close
    """
    if df.empty:
        return df

    df = df.copy()
    df["trading_date"] = pd.to_datetime(df["trading_date"], errors="coerce").dt.date
    df = df.dropna(subset=["trading_date", "close"])

    for col in ["open", "high", "low", "close", "adjusted_close", "volume"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # Fill adjusted_close with close if absent
    if "adjusted_close" not in df.columns:
        df["adjusted_close"] = df["close"]
    else:
        df["adjusted_close"] = df["adjusted_close"].fillna(df["close"])

    # Sanity check: high >= low >= 0
    if "high" in df.columns and "low" in df.columns:
        mask = (df["high"] < df["low"]) | (df["close"] <= 0)
        bad = mask.sum()
        if bad > 0:
            log.warning(f"{symbol}: dropping {bad} rows with invalid OHLC values")
            df = df[~mask]

    df = df.drop_duplicates(subset=["trading_date"])
    df = df.sort_values("trading_date").reset_index(drop=True)
    return df


# ── Corporate actions ─────────────────────────────────────────────────────────

def clean_corporate_actions(records: list[dict]) -> list[dict]:
    """Normalise and deduplicate corporate action records."""
    cleaned = []
    seen = set()

    for rec in records:
        symbol = str(rec.get("symbol", "")).strip().upper()
        action_type = str(rec.get("action_type", "OTHER")).strip().upper()
        action_date = format_date(rec.get("action_date"))

        key = (symbol, action_type, action_date or "")
        if key in seen:
            continue
        seen.add(key)

        cleaned.append({
            "action_id":         rec.get("action_id"),
            "symbol":            symbol,
            "action_type":       action_type,
            "action_date":       action_date,
            "ex_date":           format_date(rec.get("ex_date")),
            "record_date":       format_date(rec.get("record_date")),
            "adjustment_factor": safe_float(rec.get("adjustment_factor")),
            "description":       rec.get("description"),
            "source":            rec.get("source", "unknown"),
        })

    log.info(f"Corporate actions after cleaning: {len(cleaned)} (from {len(records)} raw)")
    return cleaned
