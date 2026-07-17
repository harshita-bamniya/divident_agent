"""
Optional Excel export – creates a multi-sheet workbook summarising the warehouse.
Large price tables are skipped to keep file size manageable.
"""

from pathlib import Path

import pandas as pd
from sqlalchemy.orm import Session

from src.config.settings import EXCEL_DIR
from src.storage.models import Company, DividendEvent, CorporateAction
from src.utils.logger import get_logger

log = get_logger(__name__)


def export_excel(db: Session, filename: str = "dividend_warehouse.xlsx"):
    EXCEL_DIR.mkdir(parents=True, exist_ok=True)
    path = EXCEL_DIR / filename

    companies = [
        {"company_id": c.company_id, "symbol": c.symbol, "company_name": c.company_name,
         "isin": c.isin, "sector": c.sector, "industry": c.industry, "source": c.source}
        for c in db.query(Company).all()
    ]

    dividends = [
        {"event_id": e.event_id, "symbol": e.symbol, "company_name": e.company_name,
         "ex_dividend_date": e.ex_dividend_date, "record_date": e.record_date,
         "dividend_amount": e.dividend_amount, "dividend_yield": e.dividend_yield,
         "dividend_type": e.dividend_type, "announcement_date": e.announcement_date,
         "source": e.source}
        for e in db.query(DividendEvent).order_by(DividendEvent.ex_dividend_date).all()
    ]

    corp_actions = [
        {"action_id": a.action_id, "symbol": a.symbol, "action_type": a.action_type,
         "action_date": a.action_date, "ex_date": a.ex_date, "record_date": a.record_date,
         "adjustment_factor": a.adjustment_factor, "description": a.description,
         "source": a.source}
        for a in db.query(CorporateAction).all()
    ]

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(companies).to_excel(writer,     sheet_name="Companies",        index=False)
        pd.DataFrame(dividends).to_excel(writer,     sheet_name="Dividend_Events",  index=False)
        pd.DataFrame(corp_actions).to_excel(writer,  sheet_name="Corporate_Actions",index=False)

    log.info(f"Excel workbook written to {path}")
    return path
