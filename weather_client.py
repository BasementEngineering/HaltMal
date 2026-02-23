"""
Weather client — Open-Meteo API (free, no API key required).

Returns current temperature and precipitation condition for a given lat/lon.
Results are cached in memory for 5 minutes to avoid redundant requests.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
_CACHE_TTL = 300  # seconds (5 minutes)

# (lat_rounded, lon_rounded) -> (monotonic_timestamp, weather_dict)
_cache: dict[tuple[float, float], tuple[float, dict[str, Any]]] = {}


def _wmo_to_condition(code: int) -> str:
    """Map a WMO weather interpretation code to a simple condition string."""
    if code == 0:
        return "clear"
    if code in (1, 2, 3):
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "thunderstorm"
    return "cloudy"


async def get_weather(lat: float, lon: float) -> dict[str, Any] | None:
    """
    Return current weather for *lat*/*lon*, or None on error.

    Returned dict keys:
      temperature_c   float | None — current air temperature in °C
      precipitation_mm float | None — current precipitation in mm/h
      condition       str — "clear" | "cloudy" | "fog" | "rain" | "snow" | "thunderstorm"
    """
    key = (round(lat, 4), round(lon, 4))
    now = time.monotonic()

    cached_ts, cached_data = _cache.get(key, (0.0, {}))
    if cached_data and (now - cached_ts) < _CACHE_TTL:
        return cached_data

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                _OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,precipitation,weather_code",
                    "timezone": "auto",
                },
            )
            resp.raise_for_status()
            data = resp.json()

        current = data.get("current", {})
        weather_code = int(current.get("weather_code") or 0)
        result: dict[str, Any] = {
            "temperature_c": current.get("temperature_2m"),
            "precipitation_mm": current.get("precipitation"),
            "condition": _wmo_to_condition(weather_code),
        }
        _cache[key] = (now, result)
        logger.debug(
            "Weather for (%.4f, %.4f): %.1f°C, %s",
            lat, lon, result["temperature_c"] or 0, result["condition"],
        )
        return result

    except Exception as exc:
        logger.warning("Weather fetch failed for (%.4f, %.4f): %s", lat, lon, exc)
        # Return stale cache if available rather than nothing
        if cached_data:
            return cached_data
        return None
