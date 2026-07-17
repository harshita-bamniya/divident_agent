"""
Data validation module.
Produces a validation report (CSV) flagging issues found in the warehouse.
"""

import csv
from datetime import date, timedelta
from pathlib import Path
from typing import List

import pandas as pd
from sqlalchemy.orm import Session

from src.config.settings import VALIDATION_LOG, MAX_ALLOWED_PRICE_GAP_DAYS
from src.storage.models import Company, DividendEvent, DailyPrice, CorporateAction
from src.utils.logger import get_logger

log = get_logger(__name__)


class ValidationIssue:
    def __init__(self, level: str, entity: str, identifier: str, issue: str):
        self.level      = level       # ERROR / WARNING / INFO
        self.entity     = entity      # companies / dividend_events / daily_prices / corporate_actions
        self.identifier = identifier  # symbol or event_id
        self.issue      = issue

    def to_dict(self):
        return {
            "level":      self.level,
            "entity":     self.entity,
            "identifier": self.identifier,
            "issue":      self.issue,
        }


class DataValidator:

    def __init__(self, db: Session):
        self.db     = db
        self.issues: List[ValidationIssue] = []

    def _add(self, level, entity, identifier, issue):
        self.issues.append(ValidationIssue(level, entity, identifier, issue))

    # ── Companies ──────────────────────────────────────────────────────────────

    def validate_companies(self):
        companies = self.db.query(Company).all()
        log.info(f"Validating {len(companies)} companies...")

        symbols = [c.symbol for c in companies]
        if len(symbols) != len(set(symbols)):
            self._add("ERROR", "companies", "ALL", "Duplicate symbols detected")

        for c in companies:
            if not c.company_name:
                self._add("WARNING", "companies", c.symbol, "Missing company_name")
            if not c.isin:
                self._add("INFO", "companies", c.symbol, "Missing ISIN")

    # ── Dividend events ────────────────────────────────────────────────────────

    def validate_dividend_events(self):
        events = self.db.query(DividendEvent).all()
        log.info(f"Validating {len(events)} dividend events...")

        # Check every event has a valid company_id
        company_ids = {c.company_id for c in self.db.query(Company).all()}
        orphan = [e for e in events if e.company_id not in company_ids]
        if orphan:
            self._add("ERROR", "dividend_events", f"{len(orphan)} events",
                      "Dividend events reference non-existent company_id")

        for e in events:
            if e.dividend_amount <= 0:
                self._add("ERROR", "dividend_events", e.event_id,
                          f"Non-positive dividend amount: {e.dividend_amount}")
            if e.ex_dividend_date > date.today():
                self._add("WARNING", "dividend_events", e.event_id,
                          f"Future ex_dividend_date: {e.ex_dividend_date}")

    # ── Daily prices ───────────────────────────────────────────────────────────

    def validate_daily_prices(self):
        log.info("Validating daily prices (per symbol)...")
        symbols = [r[0] for r in self.db.query(DailyPrice.symbol).distinct().all()]

        for symbol in symbols:
            prices = (
                self.db.query(DailyPrice)
                .filter(DailyPrice.symbol == symbol)
                .order_by(DailyPrice.trading_date)
                .all()
            )
            dates = [p.trading_date for p in prices]

            # Check for duplicates
            if len(dates) != len(set(dates)):
                self._add("ERROR", "daily_prices", symbol, "Duplicate trading_date rows")

            # Check for large gaps (weekday-based heuristic)
            for i in range(1, len(dates)):
                delta = (dates[i] - dates[i - 1]).days
                if delta > MAX_ALLOWED_PRICE_GAP_DAYS:
                    self._add(
                        "WARNING", "daily_prices", symbol,
                        f"Gap of {delta} calendar days between {dates[i-1]} and {dates[i]}"
                    )

            # Check for negative prices
            bad = [p for p in prices if p.close is not None and p.close <= 0]
            if bad:
                self._add("ERROR", "daily_prices", symbol,
                          f"{len(bad)} rows with close <= 0")

    # ── Corporate actions ──────────────────────────────────────────────────────

    def validate_corporate_actions(self):
        actions = self.db.query(CorporateAction).all()
        log.info(f"Validating {len(actions)} corporate actions...")
        company_ids = {c.company_id for c in self.db.query(Company).all()}
        for a in actions:
            if a.company_id not in company_ids:
                self._add("ERROR", "corporate_actions", a.action_id,
                          "References non-existent company_id")

    # ── Run all validations ───────────────────────────────────────────────────

    def run(self) -> List[ValidationIssue]:
        self.issues.clear()
        self.validate_companies()
        self.validate_dividend_events()
        self.validate_daily_prices()
        self.validate_corporate_actions()
        self._write_report()
        errors   = sum(1 for i in self.issues if i.level == "ERROR")
        warnings = sum(1 for i in self.issues if i.level == "WARNING")
        log.info(f"Validation complete: {errors} errors, {warnings} warnings, "
                 f"{len(self.issues)} total issues.")
        return self.issues

    def _write_report(self):
        VALIDATION_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(VALIDATION_LOG, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["level", "entity", "identifier", "issue"])
            writer.writeheader()
            for issue in self.issues:
                writer.writerow(issue.to_dict())
        log.info(f"Validation report written to {VALIDATION_LOG}")
