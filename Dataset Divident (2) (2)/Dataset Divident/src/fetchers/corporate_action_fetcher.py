"""
Fetches corporate action data: splits, bonuses, rights issues, mergers, etc.

Sources:
  1. NSE corporate actions API (non-dividend section)
  2. Yahoo Finance splits + actions
"""

import time
import re
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

from src.config.settings import YAHOO_NSE_SUFFIX, API_DELAY_SECONDS, PREFERRED_HISTORY_YEARS
from src.fetchers.nse_session import nse_get
from src.utils.helpers import format_date, safe_float, make_action_id
from src.utils.logger import get_logger

log = get_logger(__name__)

START_DATE = (date.today() - timedelta(days=365 * PREFERRED_HISTORY_YEARS)).strftime("%Y-%m-%d")
END_DATE   = date.today().strftime("%Y-%m-%d")


ACTION_TYPE_MAP = {
    "split":        "SPLIT",
    "sub-division": "SPLIT",
    "bonus":        "BONUS",
    "right":        "RIGHTS",
    "rights":       "RIGHTS",
    "merger":       "MERGER",
    "amalgamation": "MERGER",
    "demerger":     "DEMERGER",
    "buyback":      "BUYBACK",
}


def _normalise_action_type(raw: str) -> str:
    lower = raw.lower()
    for kw, canonical in ACTION_TYPE_MAP.items():
        if kw in lower:
            return canonical
    return "OTHER"


def _parse_split_factor(description: str) -> float | None:
    """
    From 'SPLIT FROM RS 10/- TO RS 1/-' extract ratio=10.
    From '1:5 BONUS' extract ratio=5.
    """
    # ratio pattern like  N:M or N/M
    m = re.search(r"(\d+)[:/](\d+)", description)
    if m:
        try:
            num, den = int(m.group(1)), int(m.group(2))
            if den > 0:
                return round(num / den, 6)
        except Exception:
            pass
    return None


# ── NSE corporate actions ─────────────────────────────────────────────────────

def _fetch_nse_corp_actions(symbol: str) -> list[dict]:
    url = "https://www.nseindia.com/api/corporates-corporateActions"
    # NSE splits corporate actions into sections; we want all except dividends
    sections = ["splits", "bonus", "rights", "mergers"]
    all_actions = []
    for section in sections:
        params = {"index": "equities", "symbol": symbol, "section": section}
        data = nse_get(url, params=params)
        rows = []
        if data:
            rows = data if isinstance(data, list) else data.get("data", [])
        for row in rows:
            ex_date = format_date(row.get("exDate") or row.get("exDt"))
            description = str(row.get("purpose", row.get("subject", "")))
            action_type = _normalise_action_type(description)
            action_date = format_date(
                row.get("exDate") or row.get("exDt") or row.get("recDate")
            )
            factor = _parse_split_factor(description)
            action_id = make_action_id(symbol, action_type, action_date or "")
            all_actions.append({
                "action_id":         action_id,
                "symbol":            symbol,
                "action_type":       action_type,
                "action_date":       action_date,
                "ex_date":           ex_date,
                "record_date":       format_date(row.get("recDate")),
                "adjustment_factor": factor,
                "description":       description,
                "source":            "NSE_API",
            })
    return all_actions


def _fetch_yahoo_corp_actions(symbol: str) -> list[dict]:
    """Fetch splits from Yahoo Finance."""
    ticker_sym = symbol + YAHOO_NSE_SUFFIX
    try:
        ticker = yf.Ticker(ticker_sym)
        splits = ticker.splits           # Series indexed by date
        if splits is None or splits.empty:
            return []
        actions = []
        for dt, ratio in splits.items():
            action_date = format_date(dt)
            action_id   = make_action_id(symbol, "SPLIT", action_date or "")
            actions.append({
                "action_id":         action_id,
                "symbol":            symbol,
                "action_type":       "SPLIT",
                "action_date":       action_date,
                "ex_date":           action_date,
                "record_date":       None,
                "adjustment_factor": float(ratio),
                "description":       f"Stock split ratio {ratio}",
                "source":            "Yahoo_Finance",
            })
        return actions
    except Exception as exc:
        log.debug(f"Yahoo corp actions failed for {symbol}: {exc}")
        return []


# ── Public API ────────────────────────────────────────────────────────────────

def fetch_corporate_actions_for_symbol(symbol: str) -> list[dict]:
    """Return merged corporate action list, deduped by action_id."""
    nse_actions   = _fetch_nse_corp_actions(symbol)
    yahoo_actions = _fetch_yahoo_corp_actions(symbol)

    seen = set()
    merged = []
    for a in nse_actions + yahoo_actions:
        if a["action_id"] not in seen:
            seen.add(a["action_id"])
            merged.append(a)

    log.debug(f"{symbol}: {len(merged)} corporate actions collected.")
    return merged
