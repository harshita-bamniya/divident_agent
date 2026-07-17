"""
Quick status check — shows live counts from the warehouse DB.
Run at any time: python check_status.py
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from src.storage.database import session_scope
from src.storage.models import Company, DividendEvent, DailyPrice, CorporateAction, ETLRun

with session_scope() as db:
    n_co  = db.query(Company).count()
    n_div = db.query(DividendEvent).count()
    n_px  = db.query(DailyPrice).count()
    n_ca  = db.query(CorporateAction).count()

    print(f"\n{'='*50}")
    print(f"  NSE Dividend Warehouse — Live Counts")
    print(f"{'='*50}")
    print(f"  Companies          : {n_co:>10,}")
    print(f"  Dividend Events    : {n_div:>10,}")
    print(f"  Daily Price Rows   : {n_px:>10,}")
    print(f"  Corporate Actions  : {n_ca:>10,}")

    runs = db.query(ETLRun).order_by(ETLRun.started_at.desc()).limit(3).all()
    if runs:
        print(f"\n  Recent ETL Runs:")
        for r in runs:
            print(f"    {r.run_id[:8]}  {r.status:<10}  started={r.started_at}  finished={r.finished_at}")

    # Symbols with most price rows
    from sqlalchemy import func
    top = (
        db.query(DailyPrice.symbol, func.count(DailyPrice.id).label("cnt"))
        .group_by(DailyPrice.symbol)
        .order_by(func.count(DailyPrice.id).desc())
        .limit(5)
        .all()
    )
    if top:
        print(f"\n  Top symbols by price history:")
        for sym, cnt in top:
            print(f"    {sym:<15} {cnt:>6} rows")
    print(f"{'='*50}\n")
