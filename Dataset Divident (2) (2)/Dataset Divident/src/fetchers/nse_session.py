"""
Manages a persistent requests.Session with NSE cookies.

NSE requires a valid browser session (cookies) before it accepts API calls.
We do a one-time GET to the homepage to acquire cookies, then reuse the session.
"""

import time
import requests
from src.config.settings import NSE_BASE_URL, NSE_HEADERS, API_DELAY_SECONDS
from src.utils.logger import get_logger

log = get_logger(__name__)

_session: requests.Session | None = None


def get_nse_session() -> requests.Session:
    """Return a singleton requests.Session pre-loaded with NSE cookies."""
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(NSE_HEADERS)
        try:
            log.info("Initialising NSE session (fetching homepage for cookies)...")
            resp = _session.get(NSE_BASE_URL, timeout=15)
            resp.raise_for_status()
            time.sleep(API_DELAY_SECONDS)
            log.info("NSE session ready.")
        except Exception as exc:
            log.warning(f"Could not initialise NSE session: {exc}")
    return _session


def nse_get(url: str, params: dict | None = None, timeout: int = 30) -> dict | list | None:
    """
    GET wrapper for NSE JSON API.
    Returns parsed JSON or None on failure.
    """
    sess = get_nse_session()
    try:
        resp = sess.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        time.sleep(API_DELAY_SECONDS)
        return resp.json()
    except requests.exceptions.JSONDecodeError:
        log.warning(f"Non-JSON response from {url}")
        return None
    except Exception as exc:
        log.warning(f"NSE GET failed [{url}]: {exc}")
        return None
