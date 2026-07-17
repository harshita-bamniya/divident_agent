"""
Fetches historical dividend event data for NSE companies.

Strategy (in priority order):
  1. NSE corporate actions API  → section=dividends
  2. Yahoo Finance dividends     → yf.Ticker.dividends
  3. nsepython                   → nse_actions()

For each event returns a dict with:
  symbol, ex_dividend_date, record_date, dividend_amount,
  dividend_yield, dividend_type, announcement_date, source
"""

import re
import time
from datetime import date, timedelta
from typing import Optional

import pandas as pd
import yfinance as yf

from src.config.settings import (
    YAHOO_NSE_SUFFIX, API_DELAY_SECONDS, MAX_RETRIES, RETRY_BACKOFF,
    PREFERRED_HISTORY_YEARS
)
from src.fetchers.nse_session import nse_get
from src.utils.helpers import parse_date, format_date, normalise_dividend_type, safe_float, retry
from src.utils.logger import get_logger

log = get_logger(__name__)

START_DATE = (date.today() - timedelta(days=365 * PREFERRED_HISTORY_YEARS)).strftime("%Y-%m-%d")
END_DATE   = date.today().strftime("%Y-%m-%d")


def _parse_amount_from_subject(subject: str) -> float:
    """
    Extract dividend amount from NSE 'subject' strings like:
      'Interim Dividend - Rs 8.85 Per Share'
      'Final Dividend - Re 1 Per Share'
      'Dividend Rs.5/- per share'
    """
    if not subject:
        return 0.0
    # Remove currency symbols and noise
    cleaned = subject.replace("Rs.", " ").replace("Rs ", " ").replace("Re ", " ").replace("₹", " ")
    # Find all decimal numbers
    amounts = re.findall(r"\b(\d+(?:\.\d+)?)\b", cleaned.replace(",", ""))
    for a in amounts:
        v = float(a)
        if v > 0 and v < 10000:       # sanity bounds for per-share dividend
            return v
    return 0.0


# ── Strategy 1: NSE Corporate Actions API ────────────────────────────────────

def _fetch_nse_dividends_for_symbol(symbol: str) -> list[dict]:
    """
    NSE API endpoint for corporate actions filtered by symbol and purpose=dividend.
    """
    url = "https://www.nseindia.com/api/corporates-corporateActions"
    params = {
        "index":   "equities",
        "symbol":  symbol,
        "section": "dividends",
    }
    data = nse_get(url, params=params)
    if not data:
        return []

    rows = data if isinstance(data, list) else data.get("data", [])
    events = []
    for row in rows:
        subject = str(row.get("subject", row.get("purpose", "")))
        ex_date = format_date(row.get("exDate") or row.get("exDt") or row.get("ex_date"))
        if not ex_date:
            continue
        amount_raw = row.get("dividendAmt") or row.get("dividendAmount")
        if amount_raw:
            amount = safe_float(str(amount_raw).replace("₹", "").replace(",", "").strip(), 0.0)
        else:
            amount = _parse_amount_from_subject(subject)
        events.append({
            "symbol":           symbol,
            "ex_dividend_date": ex_date,
            "record_date":      format_date(row.get("recDate") or row.get("record_date")),
            "dividend_amount":  amount,
            "dividend_yield":   safe_float(row.get("yield")),
            "dividend_type":    normalise_dividend_type(subject),
            "announcement_date":format_date(row.get("bcStartDate") or row.get("bcStartDt") or row.get("announceDate")),
            "source":           "NSE_API",
        })
    return events


# ── Strategy 2: Yahoo Finance dividends ──────────────────────────────────────

def _fetch_yahoo_dividends(symbol: str) -> list[dict]:
    ticker_sym = symbol + YAHOO_NSE_SUFFIX
    try:
        ticker = yf.Ticker(ticker_sym)
        divs = ticker.dividends           # pandas Series indexed by date
        if divs is None or divs.empty:
            return []
        events = []
        for dt, amount in divs.items():
            ex_date = format_date(dt)
            if not ex_date:
                continue
            events.append({
                "symbol":           symbol,
                "ex_dividend_date": ex_date,
                "record_date":      None,
                "dividend_amount":  float(amount),
                "dividend_yield":   None,
                "dividend_type":    "Others",
                "announcement_date":None,
                "source":           "Yahoo_Finance",
            })
        return events
    except Exception as exc:
        log.debug(f"Yahoo dividends failed for {symbol}: {exc}")
        return []


# ── Strategy 3: nsepython ─────────────────────────────────────────────────────

def _fetch_nsepython_dividends(symbol: str) -> list[dict]:
    try:
        from nsepython import nse_actions
        data = nse_actions(symbol)
        if not data:
            return []
        events = []
        for row in data:
            purpose = str(row.get("purpose", "")).lower()
            if "dividend" not in purpose:
                continue
            ex_date = format_date(row.get("exDate"))
            if not ex_date:
                continue
            # Try to parse amount from purpose string like "DIVIDEND - RS 5 PER SHARE"
            amounts = re.findall(r"[\d.]+", purpose.replace(",", ""))
            amount = float(amounts[0]) if amounts else 0.0
            events.append({
                "symbol":           symbol,
                "ex_dividend_date": ex_date,
                "record_date":      format_date(row.get("recDate")),
                "dividend_amount":  amount,
                "dividend_yield":   None,
                "dividend_type":    normalise_dividend_type(purpose),
                "announcement_date":None,
                "source":           "nsepython",
            })
        return events
    except Exception as exc:
        log.debug(f"nsepython dividends failed for {symbol}: {exc}")
        return []


# ── NSE bulk dividend endpoint ────────────────────────────────────────────────

def fetch_all_nse_dividends_bulk(from_date: str = None, to_date: str = None) -> list[dict]:
    """
    Attempt to pull ALL dividends at once from the NSE corporate actions endpoint
    with date ranges. NSE may page results, so we iterate year-by-year.
    """
    if not from_date:
        from_date = START_DATE
    if not to_date:
        to_date = END_DATE

    all_events = []
    # Iterate year-by-year to avoid NSE pagination limits
    from datetime import datetime
    start = datetime.strptime(from_date, "%Y-%m-%d")
    end   = datetime.strptime(to_date,   "%Y-%m-%d")

    current = start
    while current < end:
        chunk_end = min(
            datetime(current.year + 1, 1, 1),
            end
        )
        url = "https://www.nseindia.com/api/corporates-corporateActions"
        params = {
            "index":   "equities",
            "section": "dividends",
            "from_date": current.strftime("%d-%m-%Y"),
            "to_date":   chunk_end.strftime("%d-%m-%Y"),
        }
        data = nse_get(url, params=params)
        rows = []
        if data:
            rows = data if isinstance(data, list) else data.get("data", [])

        for row in rows:
            # Only equity series; skip bonds, GS, etc.
            if str(row.get("series", "EQ")).upper() not in ("EQ", "-", ""):
                continue
            subject = str(row.get("subject", ""))
            if "dividend" not in subject.lower():
                continue
            ex_date = format_date(row.get("exDate") or row.get("exDt"))
            if not ex_date:
                continue
            symbol = str(row.get("symbol", "")).strip().upper()
            if not symbol:
                continue
            # Amount: try explicit fields first, then parse from subject
            amount_raw = row.get("dividendAmt") or row.get("dividendAmount")
            if amount_raw:
                amount = safe_float(str(amount_raw).replace("₹", "").replace(",", "").strip(), 0.0)
            else:
                amount = _parse_amount_from_subject(subject)
            all_events.append({
                "symbol":           symbol,
                "ex_dividend_date": ex_date,
                "record_date":      format_date(row.get("recDate")),
                "dividend_amount":  amount,
                "dividend_yield":   safe_float(row.get("yield")),
                "dividend_type":    normalise_dividend_type(subject),
                "announcement_date":format_date(row.get("bcStartDate") or row.get("bcStartDt")),
                "source":           "NSE_API_BULK",
            })
        log.info(f"NSE bulk dividends {current.year}: {len(rows)} records")
        current = chunk_end
        time.sleep(API_DELAY_SECONDS)

    return all_events


# ── Per-symbol with fallback ──────────────────────────────────────────────────

def fetch_dividends_for_symbol(symbol: str) -> list[dict]:
    """
    Try NSE, then Yahoo Finance, then nsepython.
    Return whichever source gives the most events.
    """
    nse_events   = _fetch_nse_dividends_for_symbol(symbol)
    yahoo_events = _fetch_yahoo_dividends(symbol)

    if len(nse_events) >= len(yahoo_events):
        events = nse_events if nse_events else yahoo_events
    else:
        events = yahoo_events

    if not events:
        events = _fetch_nsepython_dividends(symbol)

    log.debug(f"{symbol}: {len(events)} dividend events collected.")
    return events
