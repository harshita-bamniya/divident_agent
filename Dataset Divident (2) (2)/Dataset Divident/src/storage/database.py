"""
Database session management and upsert helpers.
"""

from contextlib import contextmanager
from typing import List, Type

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.config.settings import DB_URL, DB_PATH
from src.storage.models import Base, init_db
from src.utils.logger import get_logger

log = get_logger(__name__)

_engine = None
_SessionLocal = None


def get_engine():
    global _engine
    if _engine is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            DB_URL,
            connect_args={"check_same_thread": False, "timeout": 30},
            echo=False,
        )
        # WAL mode allows concurrent reads + one writer without "database is locked"
        with _engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
            conn.commit()
        init_db(_engine)
        log.info(f"Database initialised at {DB_PATH}")
    return _engine


def get_session_factory():
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), autocommit=False, autoflush=False)
    return _SessionLocal


@contextmanager
def session_scope() -> Session:
    """Provide a transactional scope around a series of operations."""
    factory = get_session_factory()
    db: Session = factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


SQLITE_MAX_PARAMS = 32766      # modern SQLite bound-parameter limit
SQLITE_MAX_ROWS   = 500        # cap rows per INSERT to avoid "too many terms" errors


def bulk_upsert(db: Session, model_class: Type[Base], records: List[dict], conflict_columns: List[str]):
    """
    SQLite-compatible batch upsert.
    Chunks by both parameter count and row count to stay inside SQLite limits.
    """
    if not records:
        return 0

    mapper  = inspect(model_class)
    pk_cols = {col.key for col in mapper.primary_key}
    n_cols  = len(records[0])
    # Stay under both the parameter limit and the row limit
    chunk_size = min(SQLITE_MAX_ROWS, max(1, SQLITE_MAX_PARAMS // max(n_cols, 1)))

    total = 0
    for i in range(0, len(records), chunk_size):
        chunk = records[i : i + chunk_size]
        stmt = sqlite_insert(model_class).values(chunk)
        update_cols = {
            k: getattr(stmt.excluded, k)
            for k in chunk[0].keys()
            if k not in pk_cols
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=conflict_columns,
            set_=update_cols,
        )
        db.execute(stmt)
        total += len(chunk)

    return total
