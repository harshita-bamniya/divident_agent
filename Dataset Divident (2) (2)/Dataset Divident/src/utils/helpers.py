"""
Shared utility helpers used across ETL modules.
"""

import time
import uuid
import hashlib
from datetime import datetime, date
from typing import Optional
import pandas as pd

from src.config.settings import DATE_FORMAT, NSE_DATE_FORMAT, DIVIDEND_TYPE_MAP


# ── Date utilities ────────────────────────────────────────────────────────────

def parse_date(value) -> Optional[date]:
    """Try multiple date formats and return a Python date, or None."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (date, datetime)):
        return value.date() if isinstance(value, datetime) else value

    s = str(value).strip()
    for fmt in (DATE_FORMAT, NSE_DATE_FORMAT, "%d/%m/%Y", "%Y%m%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def format_date(d) -> Optional[str]:
    """Convert a date-like object to ISO-8601 string (YYYY-MM-DD)."""
    parsed = parse_date(d)
    return parsed.strftime(DATE_FORMAT) if parsed else None


# ── ID generation ─────────────────────────────────────────────────────────────

def make_event_id(symbol: str, ex_date: str, amount: float) -> str:
    """
    Deterministic, unique event ID from (symbol, ex_date, amount).
    Using a hash means re-running the pipeline never creates duplicate IDs.
    """
    raw = f"{symbol.upper()}|{ex_date}|{amount:.4f}"
    return hashlib.md5(raw.encode()).hexdigest()


def make_action_id(symbol: str, action_type: str, action_date: str) -> str:
    raw = f"{symbol.upper()}|{action_type}|{action_date}"
    return hashlib.md5(raw.encode()).hexdigest()


# ── Dividend type normalisation ───────────────────────────────────────────────

def normalise_dividend_type(raw: str) -> str:
    """Map raw strings from data sources to one of: Interim / Final / Special / Others."""
    if not raw:
        return "Others"
    lower = raw.lower()
    for keyword, canonical in DIVIDEND_TYPE_MAP.items():
        if keyword in lower:
            return canonical
    if "final" in lower:
        return "Final"
    if "interim" in lower or "1st" in lower or "2nd" in lower:
        return "Interim"
    if "special" in lower:
        return "Special"
    return "Others"


# ── Numeric utilities ─────────────────────────────────────────────────────────

def safe_float(value, default=None) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ── Retry decorator ───────────────────────────────────────────────────────────

def retry(max_attempts: int = 3, backoff: float = 2.0, exceptions=(Exception,)):
    """Simple retry decorator with exponential back-off."""
    def decorator(fn):
        def wrapper(*args, **kwargs):
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:
                    if attempt == max_attempts:
                        raise
                    wait = backoff ** (attempt - 1)
                    time.sleep(wait)
            return None  # unreachable but makes linters happy
        wrapper.__name__ = fn.__name__
        return wrapper
    return decorator
