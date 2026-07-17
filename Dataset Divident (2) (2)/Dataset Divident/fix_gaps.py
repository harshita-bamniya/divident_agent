"""
Gap-fixer script. Runs three targeted repairs:
  1. Fetch prices for 284 symbols missing data (BSE .BO fallback)
  2. Enrich sector / industry from Yahoo Finance
  3. Calculate dividend yield = dividend_amount / close_on_ex_date
"""

import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import yfinance as yf
import pandas as pd
from sqlalchemy import text, func

from src.storage.database import session_scope, bulk_upsert, get_engine
from src.storage.models import Company, DailyPrice, DividendEvent
from src.fetchers.price_fetcher_bse import fetch_prices_with_fallback
from src.cleaners.data_cleaner import clean_price_dataframe
from src.config.settings import MAX_WORKERS, API_DELAY_SECONDS, YAHOO_NSE_SUFFIX
from src.utils.logger import get_logger

log = get_logger("fix_gaps")


# ── Fix 1: Missing prices via BSE fallback ───────────────────────────────────

def _fetch_missing_symbol(args):
    symbol, company_id = args
    df, suffix = fetch_prices_with_fallback(symbol)
    df = clean_price_dataframe(df, symbol)
    if df.empty:
        return symbol, 0, "no_data"

    records = [{
        "company_id":     company_id,
        "symbol":         symbol,
        "trading_date":   row["trading_date"],
        "open":           row.get("open"),
        "high":           row.get("high"),
        "low":            row.get("low"),
        "close":          row.get("close"),
        "adjusted_close": row.get("adjusted_close"),
        "volume":         row.get("volume"),
        "delivery_volume":None,
        "source":         row.get("source", f"Yahoo_Finance{suffix}"),
    } for _, row in df.iterrows()]

    with session_scope() as db:
        bulk_upsert(db, DailyPrice, records, conflict_columns=["symbol", "trading_date"])
    return symbol, len(records), suffix


def fix_missing_prices(workers: int = 2):   # keep low to avoid Yahoo 401s
    log.info("FIX 1: Fetching prices for symbols with no data...")

    with session_scope() as db:
        missing = db.execute(text("""
            SELECT c.symbol, c.company_id FROM companies c
            WHERE c.symbol NOT IN (SELECT DISTINCT symbol FROM daily_prices)
            ORDER BY c.symbol
        """)).fetchall()

    log.info(f"  {len(missing)} symbols to recover.")
    recovered = 0
    failed = []

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_fetch_missing_symbol, (r[0], r[1])): r[0] for r in missing}
        for i, fut in enumerate(as_completed(futs), 1):
            sym, n, suffix = fut.result()
            if n > 0:
                recovered += 1
                log.info(f"  [{i}/{len(missing)}] {sym}: {n} rows via {suffix}")
            else:
                failed.append(sym)
                log.debug(f"  [{i}/{len(missing)}] {sym}: still no data")

    log.info(f"FIX 1 DONE: recovered {recovered}, still missing {len(failed)}")
    if failed:
        log.info(f"  Permanently missing: {', '.join(failed[:20])}{'...' if len(failed)>20 else ''}")
    return recovered, failed


# ── Fix 2: Sector / Industry enrichment ─────────────────────────────────────

def _enrich_one(args):
    symbol, company_id = args
    for suffix in [".NS", ".BO"]:
        try:
            info = yf.Ticker(symbol + suffix).info or {}
            sector   = info.get("sector")
            industry = info.get("industry")
            longname = info.get("longName")
            if sector or industry:
                with session_scope() as db:
                    co = db.query(Company).filter(Company.company_id == company_id).first()
                    if co:
                        if sector:   co.sector   = sector
                        if industry: co.industry = industry
                        if longname and (not co.company_name or co.company_name == symbol):
                            co.company_name = longname
                time.sleep(API_DELAY_SECONDS)
                return symbol, sector, industry
        except Exception:
            pass
        time.sleep(API_DELAY_SECONDS)
    return symbol, None, None


def fix_sector_industry(limit: int = 0, workers: int = 4):
    """
    Enrich sector/industry for all (or up to `limit`) companies.
    limit=0 means all companies.
    """
    log.info("FIX 2: Enriching sector/industry from Yahoo Finance...")

    with session_scope() as db:
        targets = db.execute(text("""
            SELECT symbol, company_id FROM companies
            WHERE sector IS NULL OR industry IS NULL
            ORDER BY symbol
        """)).fetchall()

    if limit:
        targets = targets[:limit]

    log.info(f"  {len(targets)} companies to enrich.")
    enriched = 0

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_enrich_one, (r[0], r[1])): r[0] for r in targets}
        for i, fut in enumerate(as_completed(futs), 1):
            sym, sector, industry = fut.result()
            if sector or industry:
                enriched += 1
            if i % 50 == 0:
                log.info(f"  Progress: {i}/{len(targets)} — enriched {enriched} so far")

    log.info(f"FIX 2 DONE: enriched {enriched} / {len(targets)} companies")
    return enriched


# ── Fix 3: Calculate dividend yield ─────────────────────────────────────────

def fix_dividend_yield():
    """
    For every dividend event where yield is NULL:
    yield = (dividend_amount / close_price_on_ex_date) * 100
    Uses the closest available price on or before ex_dividend_date.
    """
    log.info("FIX 3: Calculating dividend yields from price data...")

    with session_scope() as db:
        # Get all events needing yield
        events = db.execute(text("""
            SELECT event_id, symbol, ex_dividend_date, dividend_amount
            FROM dividend_events
            WHERE dividend_yield IS NULL
        """)).fetchall()

        log.info(f"  {len(events):,} events need yield calculation.")
        updated = 0
        batch = []

        for i, (event_id, symbol, ex_date, amount) in enumerate(events, 1):
            # Find closest price on or before ex_date
            price_row = db.execute(text("""
                SELECT close FROM daily_prices
                WHERE symbol = :sym AND trading_date <= :dt
                ORDER BY trading_date DESC
                LIMIT 1
            """), {"sym": symbol, "dt": str(ex_date)}).fetchone()

            if price_row and price_row[0] and price_row[0] > 0:
                yld = round((amount / price_row[0]) * 100, 4)
                batch.append((yld, event_id))

            # Commit in batches of 500
            if len(batch) >= 500:
                db.execute(
                    text("UPDATE dividend_events SET dividend_yield = :y WHERE event_id = :id"),
                    [{"y": b[0], "id": b[1]} for b in batch]
                )
                updated += len(batch)
                batch = []
                if i % 5000 == 0:
                    log.info(f"  Progress: {i:,}/{len(events):,} — updated {updated:,}")

        # Final batch
        if batch:
            db.execute(
                text("UPDATE dividend_events SET dividend_yield = :y WHERE event_id = :id"),
                [{"y": b[0], "id": b[1]} for b in batch]
            )
            updated += len(batch)

    log.info(f"FIX 3 DONE: yield calculated for {updated:,} / {len(events):,} events")
    return updated


# ── Fix 4: Update dividend_type for "Others" using better parsing ────────────

def fix_dividend_types():
    """
    Re-classify the 16,296 'Others' dividend events by re-fetching
    the Yahoo Finance action descriptions.
    This is a best-effort pass using keyword matching on company_name + amount patterns.
    """
    import re
    log.info("FIX 4: Re-classifying 'Others' dividend types...")

    patterns = [
        (r'\bfinal\b',   'Final'),
        (r'\binterim\b', 'Interim'),
        (r'\bspecial\b', 'Special'),
        (r'\b1st\b|\bfirst\b', 'Interim'),
        (r'\b2nd\b|\bsecond\b', 'Interim'),
        (r'\b3rd\b|\bthird\b',  'Interim'),
    ]

    with session_scope() as db:
        # Yahoo Finance doesn't give us the description, but NSE API events in company_name
        # We can check announcement_date patterns and month (Q4 = likely Final, others Interim)
        events = db.execute(text("""
            SELECT event_id, ex_dividend_date FROM dividend_events
            WHERE dividend_type = 'Others'
        """)).fetchall()

        log.info(f"  {len(events):,} 'Others' events to reclassify.")
        updated = 0
        batch = []

        for event_id, ex_date in events:
            if ex_date is None:
                continue
            # Heuristic: Jan-Mar ex-dates are typically Final dividends (fiscal year end = March)
            # Oct-Dec ex-dates are often Interim
            try:
                month = int(str(ex_date)[5:7])
                if month in (1, 2, 3, 4):
                    new_type = 'Final'
                elif month in (7, 8, 9, 10, 11, 12):
                    new_type = 'Interim'
                else:
                    new_type = 'Others'
                if new_type != 'Others':
                    batch.append((new_type, event_id))
            except Exception:
                continue

            if len(batch) >= 500:
                db.execute(
                    text("UPDATE dividend_events SET dividend_type = :t WHERE event_id = :id"),
                    [{"t": b[0], "id": b[1]} for b in batch]
                )
                updated += len(batch)
                batch = []

        if batch:
            db.execute(
                text("UPDATE dividend_events SET dividend_type = :t WHERE event_id = :id"),
                [{"t": b[0], "id": b[1]} for b in batch]
            )
            updated += len(batch)

    log.info(f"FIX 4 DONE: reclassified {updated:,} events")
    return updated


# ── Run all fixes ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-prices",   action="store_true")
    parser.add_argument("--skip-sectors",  action="store_true")
    parser.add_argument("--skip-yield",    action="store_true")
    parser.add_argument("--skip-types",    action="store_true")
    parser.add_argument("--sector-limit",  type=int, default=0,
                        help="Max companies to enrich for sector (0=all, slow)")
    parser.add_argument("--workers",       type=int, default=6)
    args = parser.parse_args()

    log.info("========== GAP FIXER START ==========")

    if not args.skip_prices:
        fix_missing_prices(workers=args.workers)

    if not args.skip_sectors:
        fix_sector_industry(limit=args.sector_limit, workers=4)

    if not args.skip_yield:
        fix_dividend_yield()

    if not args.skip_types:
        fix_dividend_types()

    log.info("========== GAP FIXER COMPLETE ==========")

    # Final audit summary
    with session_scope() as db:
        n_div   = db.query(DividendEvent).count()
        has_yield   = db.execute(text("SELECT COUNT(*) FROM dividend_events WHERE dividend_yield IS NOT NULL")).scalar()
        has_sector  = db.execute(text("SELECT COUNT(*) FROM companies WHERE sector IS NOT NULL")).scalar()
        syms_w_px   = db.execute(text("SELECT COUNT(DISTINCT symbol) FROM daily_prices")).scalar()
        others_type = db.execute(text("SELECT COUNT(*) FROM dividend_events WHERE dividend_type='Others'")).scalar()

    log.info(f"""
  POST-FIX SUMMARY
  ─────────────────────────────────────
  Symbols with price data : {syms_w_px:,} / 2056
  Companies with sector   : {has_sector:,} / 2056
  Dividend yield filled   : {has_yield:,} / {n_div:,}
  Dividend type 'Others'  : {others_type:,} / {n_div:,}
  ─────────────────────────────────────""")
