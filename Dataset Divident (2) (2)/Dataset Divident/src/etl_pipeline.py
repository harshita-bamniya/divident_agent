"""
Main ETL orchestrator for the NSE Dividend Data Warehouse.

Run modes:
  full        – fetch everything from scratch
  incremental – only update new records since last run

Usage:
  python -m src.etl_pipeline [--mode full|incremental] [--workers N]
  python run_etl.py
"""

import uuid
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date

from tqdm import tqdm

from src.config.settings import MAX_WORKERS, API_DELAY_SECONDS
from src.storage.database import get_engine, session_scope, bulk_upsert
from src.storage.models import Company, DividendEvent, DailyPrice, CorporateAction, ETLRun, init_db
from src.fetchers.company_fetcher import fetch_all_companies
from src.fetchers.dividend_fetcher import fetch_dividends_for_symbol, fetch_all_nse_dividends_bulk
from src.fetchers.price_fetcher import fetch_prices_for_symbol, fetch_prices_incremental
from src.fetchers.corporate_action_fetcher import fetch_corporate_actions_for_symbol
from src.cleaners.data_cleaner import (
    clean_companies, clean_dividend_events, clean_price_dataframe, clean_corporate_actions
)
from src.validators.data_validator import DataValidator
from src.exporters.csv_exporter import export_all
from src.exporters.excel_exporter import export_excel
from src.utils.helpers import make_event_id, make_action_id, parse_date
from src.config.settings import LOG_DIR
from src.utils.logger import get_logger

log = get_logger(__name__)

# Convert ISO date strings to Python date objects for SQLite compatibility
def _d(v):
    return parse_date(v)


# ── ID assignment ─────────────────────────────────────────────────────────────

def _assign_company_ids(companies: list[dict]) -> dict[str, str]:
    """
    Return mapping symbol → company_id.
    Uses existing DB IDs for known symbols; generates new UUIDs for unknowns.
    """
    with session_scope() as db:
        existing = {c.symbol: c.company_id for c in db.query(Company).all()}

    mapping = {}
    for co in companies:
        sym = co["symbol"]
        mapping[sym] = existing.get(sym, str(uuid.uuid4()))
    return mapping


# ── Load companies ────────────────────────────────────────────────────────────

def load_companies(companies: list[dict], symbol_to_id: dict[str, str]) -> int:
    records = []
    for co in companies:
        records.append({
            "company_id":   symbol_to_id[co["symbol"]],
            "symbol":       co["symbol"],
            "company_name": co["company_name"],
            "isin":         co.get("isin"),
            "sector":       co.get("sector"),
            "industry":     co.get("industry"),
            "source":       co.get("source", "unknown"),
        })
    with session_scope() as db:
        n = bulk_upsert(db, Company, records, conflict_columns=["symbol"])
    log.info(f"Upserted {len(records)} companies.")
    return len(records)


# ── Load dividend events ──────────────────────────────────────────────────────

def load_dividend_events(events: list[dict], symbol_to_id: dict[str, str]) -> int:
    records = []
    for e in events:
        sym = e["symbol"].upper()
        co_id = symbol_to_id.get(sym)
        if not co_id:
            continue
        event_id = make_event_id(sym, e["ex_dividend_date"], e["dividend_amount"])
        records.append({
            "event_id":         event_id,
            "company_id":       co_id,
            "symbol":           sym,
            "company_name":     e.get("company_name"),
            "ex_dividend_date": _d(e["ex_dividend_date"]),
            "record_date":      _d(e.get("record_date")),
            "dividend_amount":  e["dividend_amount"],
            "dividend_yield":   e.get("dividend_yield"),
            "dividend_type":    e.get("dividend_type", "Others"),
            "announcement_date":_d(e.get("announcement_date")),
            "source":           e.get("source", "unknown"),
        })
    if not records:
        return 0
    with session_scope() as db:
        n = bulk_upsert(db, DividendEvent, records,
                        conflict_columns=["symbol", "ex_dividend_date", "dividend_amount"])
    log.info(f"Upserted {len(records)} dividend events.")
    return len(records)


# ── Load prices ───────────────────────────────────────────────────────────────

def load_prices_for_symbol(symbol: str, company_id: str, df) -> int:
    if df.empty:
        return 0

    records = []
    for _, row in df.iterrows():
        records.append({
            "company_id":     company_id,
            "symbol":         symbol,
            "trading_date":   row["trading_date"],
            "open":           row.get("open"),
            "high":           row.get("high"),
            "low":            row.get("low"),
            "close":          row.get("close"),
            "adjusted_close": row.get("adjusted_close"),
            "volume":         row.get("volume"),
            "delivery_volume":row.get("delivery_volume"),
            "source":         row.get("source", "unknown"),
        })

    with session_scope() as db:
        bulk_upsert(db, DailyPrice, records, conflict_columns=["symbol", "trading_date"])
    return len(records)


# ── Load corporate actions ────────────────────────────────────────────────────

def load_corporate_actions(actions: list[dict], symbol_to_id: dict[str, str]) -> int:
    records = []
    for a in actions:
        sym = a["symbol"].upper()
        co_id = symbol_to_id.get(sym)
        if not co_id:
            continue
        action_id = a.get("action_id") or make_action_id(sym, a["action_type"], a.get("action_date", ""))
        records.append({
            "action_id":         action_id,
            "company_id":        co_id,
            "symbol":            sym,
            "action_type":       a["action_type"],
            "action_date":       _d(a.get("action_date")),
            "ex_date":           _d(a.get("ex_date")),
            "record_date":       _d(a.get("record_date")),
            "adjustment_factor": a.get("adjustment_factor"),
            "description":       a.get("description"),
            "source":            a.get("source", "unknown"),
        })
    if not records:
        return 0
    with session_scope() as db:
        n = bulk_upsert(db, CorporateAction, records,
                        conflict_columns=["symbol", "action_type", "action_date"])
    log.info(f"Upserted {len(records)} corporate actions.")
    return len(records)


# ── Parallel symbol processor ─────────────────────────────────────────────────

def _process_symbol(args):
    """
    Worker function executed in thread pool.
    Returns (symbol, n_dividends, n_prices, n_actions, error)
    """
    symbol, company_id, mode, last_price_date = args
    try:
        # Dividends
        raw_divs  = fetch_dividends_for_symbol(symbol)
        clean_divs= clean_dividend_events(raw_divs)
        n_divs = 0
        if clean_divs:
            # We need symbol_to_id for loading; pass company_id directly
            with session_scope() as db:
                records = []
                for e in clean_divs:
                    eid = make_event_id(symbol, e["ex_dividend_date"], e["dividend_amount"])
                    records.append({
                        "event_id":         eid,
                        "company_id":       company_id,
                        "symbol":           symbol,
                        "company_name":     e.get("company_name"),
                        "ex_dividend_date": _d(e["ex_dividend_date"]),
                        "record_date":      _d(e.get("record_date")),
                        "dividend_amount":  e["dividend_amount"],
                        "dividend_yield":   e.get("dividend_yield"),
                        "dividend_type":    e.get("dividend_type", "Others"),
                        "announcement_date":_d(e.get("announcement_date")),
                        "source":           e.get("source", "unknown"),
                    })
                if records:
                    bulk_upsert(db, DividendEvent, records,
                                conflict_columns=["symbol", "ex_dividend_date", "dividend_amount"])
            n_divs = len(records)

        # Prices
        if mode == "incremental" and last_price_date:
            raw_prices = fetch_prices_incremental(symbol, last_price_date)
        else:
            raw_prices = fetch_prices_for_symbol(symbol)

        clean_prices = clean_price_dataframe(raw_prices, symbol)
        n_prices = load_prices_for_symbol(symbol, company_id, clean_prices)

        # Corporate actions
        raw_actions   = fetch_corporate_actions_for_symbol(symbol)
        clean_actions = clean_corporate_actions(raw_actions)
        n_actions = 0
        if clean_actions:
            with session_scope() as db:
                records = []
                for a in clean_actions:
                    raw_adate = str(a.get("action_date") or "")
                    aid = a.get("action_id") or make_action_id(symbol, a["action_type"], raw_adate)
                    records.append({
                        "action_id":         aid,
                        "company_id":        company_id,
                        "symbol":            symbol,
                        "action_type":       a["action_type"],
                        "action_date":       _d(a.get("action_date")),
                        "ex_date":           _d(a.get("ex_date")),
                        "record_date":       _d(a.get("record_date")),
                        "adjustment_factor": a.get("adjustment_factor"),
                        "description":       a.get("description"),
                        "source":            a.get("source", "unknown"),
                    })
                if records:
                    bulk_upsert(db, CorporateAction, records,
                                conflict_columns=["symbol", "action_type", "action_date"])
            n_actions = len(records)

        return (symbol, n_divs, n_prices, n_actions, None)

    except Exception as exc:
        return (symbol, 0, 0, 0, str(exc))


# ── ETL run audit ─────────────────────────────────────────────────────────────

def _start_run() -> str:
    run_id = str(uuid.uuid4())
    with session_scope() as db:
        db.add(ETLRun(run_id=run_id))
    return run_id


def _finish_run(run_id, status, companies=0, dividends=0, prices=0, actions=0, errors=None):
    with session_scope() as db:
        run = db.query(ETLRun).filter(ETLRun.run_id == run_id).first()
        if run:
            run.finished_at          = datetime.utcnow()
            run.status               = status
            run.companies_loaded     = companies
            run.dividends_loaded     = dividends
            run.prices_loaded        = prices
            run.corp_actions_loaded  = actions
            run.errors               = errors


# ── Main entry point ──────────────────────────────────────────────────────────

def run_etl(mode: str = "full", workers: int = MAX_WORKERS, excel: bool = True):
    log.info(f"========== NSE Dividend ETL Pipeline START  [mode={mode}] ==========")
    run_id = _start_run()
    t0 = time.time()

    try:
        # 1. Fetch & load companies
        log.info("STEP 1: Fetching company master list...")
        raw_companies   = fetch_all_companies()
        clean_cos       = clean_companies(raw_companies)
        symbol_to_id    = _assign_company_ids(clean_cos)
        n_companies     = load_companies(clean_cos, symbol_to_id)

        # 2. Attempt bulk NSE dividend pull (covers all symbols in one pass)
        log.info("STEP 2: Fetching bulk dividend events from NSE...")
        bulk_divs = fetch_all_nse_dividends_bulk()
        bulk_clean = clean_dividend_events(bulk_divs)
        if bulk_clean:
            with session_scope() as db:
                records = []
                for e in bulk_clean:
                    sym   = e["symbol"]
                    co_id = symbol_to_id.get(sym)
                    if not co_id:
                        continue
                    eid = make_event_id(sym, e["ex_dividend_date"], e["dividend_amount"])
                    records.append({
                        "event_id":         eid,
                        "company_id":       co_id,
                        "symbol":           sym,
                        "company_name":     None,
                        "ex_dividend_date": _d(e["ex_dividend_date"]),
                        "record_date":      _d(e.get("record_date")),
                        "dividend_amount":  e["dividend_amount"],
                        "dividend_yield":   e.get("dividend_yield"),
                        "dividend_type":    e.get("dividend_type", "Others"),
                        "announcement_date":_d(e.get("announcement_date")),
                        "source":           e.get("source", "unknown"),
                    })
                if records:
                    bulk_upsert(db, DividendEvent, records,
                                conflict_columns=["symbol", "ex_dividend_date", "dividend_amount"])
            log.info(f"Bulk NSE dividends loaded: {len(records)} events.")

        # 3. Per-symbol enrichment (dividends + prices + corp actions) in parallel
        log.info(f"STEP 3: Per-symbol enrichment ({len(clean_cos)} symbols, {workers} workers)...")

        # For incremental: determine last price date per symbol
        last_price_dates: dict[str, date] = {}
        if mode == "incremental":
            with session_scope() as db:
                from sqlalchemy import func
                rows = (
                    db.query(DailyPrice.symbol, func.max(DailyPrice.trading_date))
                    .group_by(DailyPrice.symbol)
                    .all()
                )
                last_price_dates = {r[0]: r[1] for r in rows}

        args_list = [
            (co["symbol"], symbol_to_id[co["symbol"]], mode,
             last_price_dates.get(co["symbol"]))
            for co in clean_cos
        ]

        total_divs = 0
        total_prices = 0
        total_actions = 0
        errors = []

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(_process_symbol, a): a[0] for a in args_list}
            for future in tqdm(as_completed(futures), total=len(futures), desc="Symbols",
                               file=open(LOG_DIR / "tqdm.log", "w"), mininterval=30):
                symbol, n_d, n_p, n_a, err = future.result()
                total_divs   += n_d
                total_prices += n_p
                total_actions+= n_a
                if err:
                    log.warning(f"{symbol}: {err}")
                    errors.append(f"{symbol}: {err}")

        # 4. Validate
        log.info("STEP 4: Running data validation...")
        with session_scope() as db:
            validator = DataValidator(db)
            issues = validator.run()

        # 5. Export
        log.info("STEP 5: Exporting data to CSV...")
        with session_scope() as db:
            export_all(db)

        if excel:
            log.info("STEP 5b: Exporting Excel workbook...")
            with session_scope() as db:
                export_excel(db)

        elapsed = time.time() - t0
        log.info(
            f"========== ETL COMPLETE in {elapsed:.1f}s ==========\n"
            f"  Companies    : {n_companies}\n"
            f"  Dividends    : {total_divs + len(bulk_clean if bulk_clean else [])}\n"
            f"  Price rows   : {total_prices}\n"
            f"  Corp actions : {total_actions}\n"
            f"  Validation   : {len(issues)} issues"
        )
        _finish_run(run_id, "SUCCESS",
                    companies=n_companies,
                    dividends=total_divs,
                    prices=total_prices,
                    actions=total_actions)

    except Exception as exc:
        log.exception(f"ETL pipeline failed: {exc}")
        _finish_run(run_id, "FAILED", errors=str(exc))
        raise


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NSE Dividend Data Warehouse ETL")
    parser.add_argument("--mode",    choices=["full", "incremental"], default="full")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--no-excel", action="store_true")
    args = parser.parse_args()
    run_etl(mode=args.mode, workers=args.workers, excel=not args.no_excel)
