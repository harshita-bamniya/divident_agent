"""
Fetches the master list of NSE-listed companies.

Strategy:
  1. Try NSE /api/equity-master  → comprehensive list
  2. Try nsepython library        → fallback
  3. Try Yahoo Finance screening  → last resort partial list

Returns a list of dicts with keys:
  symbol, company_name, isin, sector, industry, source
"""

import time
import pandas as pd
import requests

from src.config.settings import NSE_HEADERS, API_DELAY_SECONDS
from src.fetchers.nse_session import nse_get, get_nse_session
from src.utils.logger import get_logger

log = get_logger(__name__)


# ── Strategy 1: NSE equity-master CSV ────────────────────────────────────────

def _fetch_from_nse_csv() -> list[dict]:
    """
    NSE publishes a downloadable CSV of all listed equities.
    URL: https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
    """
    url = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
    log.info("Fetching company list from NSE equity CSV...")
    try:
        sess = get_nse_session()
        resp = sess.get(url, timeout=30)
        resp.raise_for_status()
        from io import StringIO
        df = pd.read_csv(StringIO(resp.text))
        # Normalize columns
        df.columns = [c.strip().upper() for c in df.columns]

        col_map = {
            "SYMBOL": "symbol",
            "NAME OF COMPANY": "company_name",
            " NAME OF COMPANY": "company_name",
            "ISIN NUMBER": "isin",
            "SERIES": "series",
        }
        df.rename(columns={k: v for k, v in col_map.items() if k in df.columns}, inplace=True)

        # Keep only EQ series (normal equity)
        if "series" in df.columns:
            df = df[df["series"].str.strip() == "EQ"]

        companies = []
        for _, row in df.iterrows():
            companies.append({
                "symbol":       str(row.get("symbol", "")).strip().upper(),
                "company_name": str(row.get("company_name", "")).strip(),
                "isin":         str(row.get("isin", "")).strip() if pd.notna(row.get("isin")) else None,
                "sector":       None,
                "industry":     None,
                "source":       "NSE_CSV",
            })
        log.info(f"NSE CSV: fetched {len(companies)} companies.")
        return companies
    except Exception as exc:
        log.warning(f"NSE CSV fetch failed: {exc}")
        return []


# ── Strategy 2: nsepython library ─────────────────────────────────────────────

def _fetch_from_nsepython() -> list[dict]:
    try:
        from nsepython import nse_eq_symbols
        log.info("Fetching company list via nsepython...")
        symbols = nse_eq_symbols()
        companies = [
            {"symbol": s.strip().upper(), "company_name": s.strip(), "isin": None,
             "sector": None, "industry": None, "source": "nsepython"}
            for s in symbols if s
        ]
        log.info(f"nsepython: fetched {len(companies)} symbols.")
        return companies
    except Exception as exc:
        log.warning(f"nsepython fetch failed: {exc}")
        return []


# ── Strategy 3: enrich with Yahoo Finance sector/industry info ────────────────

def _enrich_with_yahoo(companies: list[dict], max_enrich: int = 0) -> list[dict]:
    """
    Optionally enrich sector/industry from Yahoo Finance.
    max_enrich=0 means skip (too slow for 2000+ companies in one run).
    Set max_enrich > 0 during incremental enrichment passes.
    """
    if max_enrich == 0:
        return companies

    import yfinance as yf
    from src.config.settings import YAHOO_NSE_SUFFIX

    enriched = 0
    for co in companies[:max_enrich]:
        if co.get("sector"):
            continue
        try:
            ticker = yf.Ticker(co["symbol"] + YAHOO_NSE_SUFFIX)
            info = ticker.info or {}
            co["sector"]   = info.get("sector")
            co["industry"] = info.get("industry")
            if not co.get("isin"):
                co["isin"] = None
            if not co.get("company_name") or co["company_name"] == co["symbol"]:
                co["company_name"] = info.get("longName", co["company_name"])
            enriched += 1
            time.sleep(API_DELAY_SECONDS)
        except Exception:
            pass

    log.info(f"Yahoo enrichment: updated {enriched} records.")
    return companies


# ── Public API ────────────────────────────────────────────────────────────────

def fetch_all_companies(enrich_yahoo: bool = False) -> list[dict]:
    """
    Fetch the NSE company master.
    Returns list of dicts with standardised keys.
    """
    companies = _fetch_from_nse_csv()

    if not companies:
        log.warning("NSE CSV failed; falling back to nsepython.")
        companies = _fetch_from_nsepython()

    if not companies:
        log.error("All company fetch strategies failed. Returning empty list.")
        return []

    # Deduplicate by symbol
    seen = set()
    unique = []
    for co in companies:
        if co["symbol"] and co["symbol"] not in seen:
            seen.add(co["symbol"])
            unique.append(co)

    log.info(f"Total unique NSE companies: {len(unique)}")

    if enrich_yahoo:
        unique = _enrich_with_yahoo(unique, max_enrich=100)

    return unique
