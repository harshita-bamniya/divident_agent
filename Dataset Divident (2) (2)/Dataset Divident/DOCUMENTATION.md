# NSE Dividend Data Warehouse – Phase 1 Documentation

## Project Overview

Automated ETL pipeline that builds a complete historical data warehouse for all dividend-paying companies listed on the National Stock Exchange (NSE) of India.

**Scope**: Every NSE-listed company that has ever paid a dividend — no filters on yield, amount, sector, size, or liquidity.

**Coverage**: 15 years of daily price history (2011–present); full dividend event history from NSE records.

---

## Project Structure

```
D:\Dataset Divident\
├── run_etl.py                        # Entry-point script
├── requirements.txt
├── DOCUMENTATION.md
│
├── src/
│   ├── config/
│   │   └── settings.py               # All constants, paths, API URLs
│   ├── fetchers/
│   │   ├── nse_session.py            # Shared NSE HTTP session with cookies
│   │   ├── company_fetcher.py        # NSE company master list
│   │   ├── dividend_fetcher.py       # NSE + Yahoo Finance dividend events
│   │   ├── price_fetcher.py          # Yahoo Finance + NSE historical OHLCV
│   │   └── corporate_action_fetcher.py  # Splits, bonuses, rights, mergers
│   ├── cleaners/
│   │   └── data_cleaner.py           # Normalise, deduplicate, validate types
│   ├── validators/
│   │   └── data_validator.py         # Post-load integrity checks + CSV report
│   ├── storage/
│   │   ├── models.py                 # SQLAlchemy ORM models
│   │   └── database.py               # Engine, session, bulk_upsert helper
│   ├── exporters/
│   │   ├── csv_exporter.py           # CSV exports per entity + per-symbol prices
│   │   └── excel_exporter.py         # Multi-sheet Excel workbook
│   └── etl_pipeline.py               # Main orchestrator
│
├── data/
│   ├── companies.csv
│   ├── dividend_events.csv
│   ├── corporate_actions.csv
│   └── daily_prices/
│       ├── TCS.csv
│       ├── INFY.csv
│       └── …
│
├── database/
│   └── dividend_analysis.db          # SQLite warehouse
│
├── exports/
│   ├── csv/                          # Mirror of data/ CSVs
│   └── excel/
│       └── dividend_warehouse.xlsx
│
└── logs/
    ├── etl.log                       # Rotating ETL execution log
    ├── tqdm.log                      # Symbol progress bar
    └── validation_report.csv         # Post-load data quality report
```

---

## ETL Workflow

```
Step 1  Company Master
        NSE CSV (nsearchives.nseindia.com/content/equities/EQUITY_L.csv)
        → 2,000+ EQ-series symbols with ISIN

Step 2  Bulk Dividend Events
        NSE corporate-actions API  (year-by-year, 2011→today)
        Subject field parsed with regex to extract ₹ amount
        → ~25,000 events across all symbols

Step 3  Per-Symbol Enrichment  (parallel, 6 workers)
        For each symbol:
          a) Additional dividends  Yahoo Finance .dividends fallback
          b) Full OHLCV history    Yahoo Finance yf.download()
                                   NSE historical API fallback
          c) Corporate actions     NSE splits/bonus/rights + Yahoo .splits

Step 4  Validation
        Checks: duplicates, orphaned FKs, negative prices, date gaps > 10 days
        Output: logs/validation_report.csv

Step 5  Export
        data/*.csv  |  data/daily_prices/*.csv  |  exports/excel/*.xlsx
```

---

## Data Sources

| Dataset           | Primary Source            | Fallback               |
|-------------------|---------------------------|------------------------|
| Company master    | NSE Equity CSV            | nsepython library      |
| Dividend events   | NSE Corporate Actions API | Yahoo Finance          |
| Daily OHLCV       | Yahoo Finance yfinance    | NSE Historical API     |
| Corporate actions | NSE Corporate Actions API | Yahoo Finance splits   |

All records include a `source` column indicating which API provided the data.

---

## Database Schema

### companies
| Column       | Type    | Notes                    |
|--------------|---------|--------------------------|
| company_id   | TEXT PK | UUID                     |
| symbol       | TEXT UQ | NSE ticker (e.g. TCS)    |
| company_name | TEXT    |                          |
| isin         | TEXT UQ | 12-char ISIN             |
| sector       | TEXT    | Nullable                 |
| industry     | TEXT    | Nullable                 |
| source       | TEXT    | NSE_CSV / nsepython      |

### dividend_events
| Column           | Type    | Notes                          |
|------------------|---------|--------------------------------|
| event_id         | TEXT PK | MD5(symbol\|ex_date\|amount)   |
| company_id       | TEXT FK |                                |
| symbol           | TEXT    | Indexed                        |
| ex_dividend_date | DATE    | Indexed                        |
| record_date      | DATE    | Nullable                       |
| dividend_amount  | REAL    | ₹ per share                    |
| dividend_yield   | REAL    | Nullable                       |
| dividend_type    | TEXT    | Interim / Final / Special / Others |
| announcement_date| DATE    | Nullable                       |
| source           | TEXT    |                                |

**Unique constraint**: (symbol, ex_dividend_date, dividend_amount)

### daily_prices
| Column         | Type    | Notes                          |
|----------------|---------|--------------------------------|
| id             | INTEGER | Autoincrement PK               |
| company_id     | TEXT FK |                                |
| symbol         | TEXT    | Indexed                        |
| trading_date   | DATE    | Indexed                        |
| open           | REAL    |                                |
| high           | REAL    |                                |
| low            | REAL    |                                |
| close          | REAL    |                                |
| adjusted_close | REAL    | Yahoo Finance auto-adjusted    |
| volume         | REAL    |                                |
| delivery_volume| REAL    | Nullable (NSE API only)        |
| source         | TEXT    |                                |

**Unique constraint**: (symbol, trading_date)

### corporate_actions
| Column            | Type    | Notes                              |
|-------------------|---------|------------------------------------|
| action_id         | TEXT PK | MD5(symbol\|type\|date)            |
| company_id        | TEXT FK |                                    |
| symbol            | TEXT    |                                    |
| action_type       | TEXT    | SPLIT / BONUS / RIGHTS / MERGER / DEMERGER / BUYBACK / OTHER |
| action_date       | DATE    |                                    |
| ex_date           | DATE    |                                    |
| record_date       | DATE    |                                    |
| adjustment_factor | REAL    | e.g. 10.0 for 10:1 split          |
| description       | TEXT    | Raw string from source             |
| source            | TEXT    |                                    |

### etl_runs (audit table)
| Column              | Type    |
|---------------------|---------|
| run_id              | TEXT PK |
| started_at          | DATETIME|
| finished_at         | DATETIME|
| status              | TEXT    | RUNNING / SUCCESS / FAILED |
| companies_loaded    | INTEGER |
| dividends_loaded    | INTEGER |
| prices_loaded       | INTEGER |
| corp_actions_loaded | INTEGER |
| errors              | TEXT    |

---

## Corporate Action Handling

Yahoo Finance `Adj Close` prices are already adjusted for splits and bonuses using a rolling backward adjustment method. The `adjusted_close` column stores these prices.

The `corporate_actions` table records the raw events (with `adjustment_factor` where parseable) so that future analysis can:
1. Verify or override Yahoo's adjustments
2. Identify windows around split/bonus dates to exclude from dividend analysis
3. Apply custom adjustment methods

For **splits** (e.g., 10:1): `adjustment_factor = 10.0` means pre-split prices should be divided by 10 to compare with post-split prices.

For **bonus issues** (e.g., 1:1): `adjustment_factor = 2.0` means one new share per existing share.

---

## Running the Pipeline

### Full pipeline (first run)
```bash
cd "D:\Dataset Divident"
python run_etl.py --mode full --workers 6
```

### Incremental update (subsequent runs)
```bash
python run_etl.py --mode incremental --workers 6
```
Incremental mode:
- Re-fetches dividend events for all symbols (NSE API returns recent events quickly)
- Only fetches price data from the last known date forward per symbol
- Upserts without creating duplicates

### Skip Excel export (faster)
```bash
python run_etl.py --mode full --no-excel
```

### Limit parallelism (if rate-limited)
```bash
python run_etl.py --workers 2
```

---

## Validation

After each run, `logs/validation_report.csv` is generated with columns:
- `level`: ERROR / WARNING / INFO
- `entity`: companies / dividend_events / daily_prices / corporate_actions
- `identifier`: symbol or event_id
- `issue`: human-readable description

Common warnings to expect:
- Missing ISIN (many smaller NSE companies)
- Price gaps > 10 calendar days (holidays, exchange halts, newly listed companies)
- Missing sector/industry (Yahoo Finance doesn't always provide these for NSE)

---

## Scheduling Incremental Updates

To keep the warehouse current, schedule a weekly incremental run:

**Windows Task Scheduler**:
```
Program: python
Arguments: D:\Dataset Divident\run_etl.py --mode incremental --workers 4
Start in: D:\Dataset Divident
```

**Or as a batch file** (`update.bat`):
```bat
cd /d "D:\Dataset Divident"
python run_etl.py --mode incremental --workers 4
```

---

## Notes for Phase 2

- The `adjusted_close` column is suitable for return calculations (already split/bonus adjusted)
- Use `trading_date` for all date arithmetic — do NOT use calendar days for trading-day windows
- The `corporate_actions` table can be used to identify and exclude confounding events around ex-dividend dates
- Event IDs are deterministic: re-running the pipeline will never create duplicates
- The ETL audit table (`etl_runs`) records every execution for reproducibility
