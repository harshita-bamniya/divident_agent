"""
Export warehouse data to CSV files (per-entity and per-symbol prices).
"""

import csv
from pathlib import Path

import pandas as pd
from sqlalchemy.orm import Session

from src.config.settings import CSV_DIR, PRICES_DIR, DATA_DIR
from src.storage.models import Company, DividendEvent, DailyPrice, CorporateAction
from src.utils.logger import get_logger

log = get_logger(__name__)


def export_companies(db: Session):
    rows = db.query(Company).all()
    path = DATA_DIR / "companies.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["company_id", "symbol", "company_name", "isin", "sector", "industry", "source"])
        for r in rows:
            w.writerow([r.company_id, r.symbol, r.company_name, r.isin,
                        r.sector, r.industry, r.source])
    log.info(f"Exported {len(rows)} companies → {path}")

    # Also to exports/csv/
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copy(path, CSV_DIR / "companies.csv")


def export_dividend_events(db: Session):
    rows = db.query(DividendEvent).order_by(DividendEvent.ex_dividend_date).all()
    path = DATA_DIR / "dividend_events.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["event_id", "company_id", "symbol", "company_name",
                    "ex_dividend_date", "record_date", "dividend_amount",
                    "dividend_yield", "dividend_type", "announcement_date", "source"])
        for r in rows:
            w.writerow([
                r.event_id, r.company_id, r.symbol, r.company_name,
                r.ex_dividend_date, r.record_date, r.dividend_amount,
                r.dividend_yield, r.dividend_type, r.announcement_date, r.source,
            ])
    log.info(f"Exported {len(rows)} dividend events → {path}")
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copy(path, CSV_DIR / "dividend_events.csv")


def export_daily_prices(db: Session):
    """Export one CSV per symbol into data/daily_prices/."""
    PRICES_DIR.mkdir(parents=True, exist_ok=True)
    symbols = [r[0] for r in db.query(DailyPrice.symbol).distinct().all()]
    total = 0
    for symbol in symbols:
        rows = (
            db.query(DailyPrice)
            .filter(DailyPrice.symbol == symbol)
            .order_by(DailyPrice.trading_date)
            .all()
        )
        path = PRICES_DIR / f"{symbol}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["symbol", "trading_date", "open", "high", "low",
                        "close", "adjusted_close", "volume", "delivery_volume", "source"])
            for r in rows:
                w.writerow([
                    r.symbol, r.trading_date, r.open, r.high, r.low,
                    r.close, r.adjusted_close, r.volume, r.delivery_volume, r.source,
                ])
        total += len(rows)
    log.info(f"Exported {total} price rows across {len(symbols)} symbols → {PRICES_DIR}")


def export_corporate_actions(db: Session):
    rows = db.query(CorporateAction).all()
    path = DATA_DIR / "corporate_actions.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["action_id", "company_id", "symbol", "action_type",
                    "action_date", "ex_date", "record_date",
                    "adjustment_factor", "description", "source"])
        for r in rows:
            w.writerow([
                r.action_id, r.company_id, r.symbol, r.action_type,
                r.action_date, r.ex_date, r.record_date,
                r.adjustment_factor, r.description, r.source,
            ])
    log.info(f"Exported {len(rows)} corporate actions → {path}")
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copy(path, CSV_DIR / "corporate_actions.csv")


def export_all(db: Session):
    log.info("Starting CSV export...")
    export_companies(db)
    export_dividend_events(db)
    export_daily_prices(db)
    export_corporate_actions(db)
    log.info("CSV export complete.")
