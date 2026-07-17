"""
Entry-point script.
Run from the project root:
    python run_etl.py                        # full pipeline
    python run_etl.py --mode incremental     # update only new data
    python run_etl.py --workers 4            # limit parallelism
    python run_etl.py --no-excel             # skip Excel export
"""

import sys
from pathlib import Path

# Ensure project root is on the Python path
sys.path.insert(0, str(Path(__file__).parent))

from src.etl_pipeline import run_etl
import argparse

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NSE Dividend Data Warehouse ETL")
    parser.add_argument("--mode",    choices=["full", "incremental"], default="full",
                        help="'full' fetches everything; 'incremental' appends only new records.")
    parser.add_argument("--workers", type=int, default=4,
                        help="Number of parallel symbol-processing threads.")
    parser.add_argument("--no-excel", action="store_true",
                        help="Skip Excel export (faster).")
    args = parser.parse_args()
    run_etl(mode=args.mode, workers=args.workers, excel=not args.no_excel)
