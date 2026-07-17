"""
Centralized logging setup.
Every module imports `get_logger(__name__)` and uses it for structured logging.
"""

import logging
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler

from src.config.settings import ETL_LOG


def get_logger(name: str) -> logging.Logger:
    """Return a logger that writes to both console and the rotating ETL log file."""
    logger = logging.getLogger(name)

    if logger.handlers:          # already configured in this process
        return logger

    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler – INFO and above
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # File handler – DEBUG and above, 10 MB per file, 5 backups
    ETL_LOG.parent.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(ETL_LOG, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    logger.propagate = False
    return logger
