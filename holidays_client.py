"""
School holiday checker via OpenHolidays API (openholidaysapi.org).

Usage:
    result = await get_school_holiday("NI")
    # → {"name": "Sommerferien", "end_date": "2026-07-15"} or None
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger("bus-board.holidays")

_BASE_URL = "https://openholidaysapi.org/SchoolHolidays"
_BERLIN = ZoneInfo("Europe/Berlin")
_TTL = 3600.0  # seconds

# Cache: state_code → (timestamp, result)
_cache: dict[str, tuple[float, dict | None]] = {}


async def get_school_holiday(state_code: str | None) -> dict | None:
    """Return active school holiday for *state_code* (e.g. "NI"), or None.

    Result dict: {"name": "Sommerferien", "end_date": "2026-07-15"}
    Returns None when no holiday is active or state_code is falsy.
    Falls back to stale cache on network / parse errors.
    """
    if not state_code:
        return None

    cached_ts, cached_val = _cache.get(state_code, (0.0, None))
    if time.monotonic() - cached_ts < _TTL:
        return cached_val

    today = datetime.now(tz=_BERLIN).date().isoformat()
    params = {
        "countryIsoCode": "DE",
        "subdivisionCode": f"DE-{state_code}",
        "languageIsoCode": "DE",
        "validFrom": today,
        "validTo": today,
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(_BASE_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        logger.warning("holidays_client: request failed for %s: %s", state_code, exc)
        # Fall back to stale cache value (could be None on first call)
        return cached_val

    result: dict | None = None
    if data:
        entry = data[0]
        try:
            name = entry["name"][0]["text"]
        except (KeyError, IndexError, TypeError):
            name = "Schulferien"
        end_date = entry.get("endDate", "")
        result = {"name": name, "end_date": end_date}

    _cache[state_code] = (time.monotonic(), result)
    return result
