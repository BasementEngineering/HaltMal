"""
HAFAS client — pyhafas with httpx fallback.

Targets a standard HAFAS mgate.exe endpoint with AID authentication
(no checksum, no mic-mac). Configure HAFAS_URL and _AUTH below.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
HAFAS_URL = "https://fahrplan.vos.info/bin/mgate.exe"
_AUTH = {"type": "AID", "aid": "PnYowCQP7Tp1V"}
_CLIENT = {"type": "WEB", "id": "SWO", "name": "webapp"}
_VER = "1.18"


# ---------------------------------------------------------------------------
# pyhafas profile (primary path)
# ---------------------------------------------------------------------------

def _build_pyhafas_client():
    """Return a pyhafas HafasClient configured for the target HAFAS endpoint, or None on import error."""
    try:
        from pyhafas import HafasClient
        from pyhafas.profile import BaseProfile
        from pyhafas.profile.interfaces import ProfileInterface

        class HafasProfile(BaseProfile, ProfileInterface):
            baseUrl = HAFAS_URL
            addChecksum = False
            addMicMac = False
            requestBody = {
                "auth": _AUTH,
                "client": _CLIENT,
                "ver": _VER,
                "lang": "de",
            }

        return HafasClient(HafasProfile())
    except Exception as exc:
        logger.warning("pyhafas unavailable or profile failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# httpx fallback helpers
# ---------------------------------------------------------------------------

def _mgate_body(svc_list: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "auth": _AUTH,
        "client": _CLIENT,
        "ver": _VER,
        "lang": "de",
        "svcReqL": svc_list,
    }


def _hafas_ts(dt: datetime) -> tuple[str, str]:
    """Return (date_str, time_str) in HAFAS format from a datetime."""
    return dt.strftime("%Y%m%d"), dt.strftime("%H%M%S")


async def _post_mgate(body: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            HAFAS_URL,
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        resp.raise_for_status()
        return resp.json()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def find_stops(name: str) -> list[dict[str, Any]]:
    """
    Return a list of stops matching *name*.
    Each dict has ``id``, ``name``, ``lat``, ``lon``.
    """
    body = _mgate_body([
        {
            "meth": "LocMatch",
            "req": {
                "input": {
                    "loc": {"type": "S", "name": name},
                    "maxLoc": 10,
                    "field": "S",
                },
            },
        }
    ])
    data = await _post_mgate(body)
    try:
        matches = data["svcResL"][0]["res"]["match"]["locL"]
    except (KeyError, IndexError, TypeError):
        logger.warning("LocMatch returned unexpected structure: %s", data)
        return []

    results = []
    for loc in matches:
        stop_id = loc.get("extId") or loc.get("id", "")
        results.append({
            "id": stop_id,
            "name": loc.get("name", ""),
            "lat": loc.get("crd", {}).get("y", 0) / 1_000_000,
            "lon": loc.get("crd", {}).get("x", 0) / 1_000_000,
        })
    return results


async def get_departures(
    stop_id: str,
    when: datetime | None = None,
    max_trips: int = 20,
) -> list[dict[str, Any]]:
    """
    Return departures for *stop_id* starting at *when* (default: now).
    Each dict has: line, direction, scheduled, realtime, delay_minutes,
    platform, cancelled.
    """
    if when is None:
        when = datetime.now(tz=timezone.utc)

    # Try pyhafas first (sync, wrapped in thread)
    client = _build_pyhafas_client()
    if client is not None:
        try:
            return await asyncio.to_thread(_pyhafas_departures, client, stop_id, when, max_trips)
        except Exception as exc:
            logger.warning("pyhafas departure call failed (%s), using httpx fallback", exc)

    # httpx fallback
    return await _httpx_departures(stop_id, when, max_trips)


# ---------------------------------------------------------------------------
# pyhafas implementation
# ---------------------------------------------------------------------------

def _pyhafas_departures(
    client: Any,
    stop_id: str,
    when: datetime,
    max_trips: int,
) -> list[dict[str, Any]]:
    from pyhafas.types.fptf import Station

    station = Station(id=stop_id)
    deps = client.departures(
        station=station,
        date=when,
        max_trips=max_trips,
        products=None,
    )

    results = []
    for dep in deps:
        line_name = ""
        direction = ""
        try:
            line_name = dep.name or (dep.line.name if dep.line else "")
            direction = dep.direction or ""
        except AttributeError:
            pass

        scheduled = dep.dateTime
        realtime = getattr(dep, "realDateTime", None) or scheduled
        delay = _calc_delay(scheduled, realtime)

        results.append({
            "line": line_name,
            "direction": direction,
            "scheduled": _iso(scheduled),
            "realtime": _iso(realtime),
            "delay_minutes": delay,
            "platform": getattr(dep, "platform", None),
            "cancelled": getattr(dep, "cancelled", False) or False,
        })
    return results


# ---------------------------------------------------------------------------
# httpx / manual HAFAS implementation
# ---------------------------------------------------------------------------

async def _httpx_departures(
    stop_id: str,
    when: datetime,
    max_trips: int,
) -> list[dict[str, Any]]:
    date_str, time_str = _hafas_ts(when)

    body = _mgate_body([
        {
            "meth": "StationBoard",
            "req": {
                "type": "DEP",
                "stbLoc": {"type": "S", "extId": stop_id},
                "maxJny": max_trips,
                "date": date_str,
                "time": time_str,
            },
        }
    ])
    data = await _post_mgate(body)

    try:
        res = data["svcResL"][0]["res"]
        jny_list = res.get("jnyL", [])
        common = res.get("common", {})
        prod_list = common.get("prodL", [])
        rem_list = common.get("remL", [])
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected StationBoard response structure: {exc}") from exc

    results = []
    for jny in jny_list:
        stb_stop = jny.get("stbStop", {})
        prod_idx = jny.get("prodX")

        line_name = ""
        direction = jny.get("dirTxt", "")
        if prod_idx is not None and prod_idx < len(prod_list):
            prod = prod_list[prod_idx]
            ctx = prod.get("prodCtx", {})
        line_name = ctx.get("line", "") or prod.get("nameS", "") or prod.get("number", "") or prod.get("name", "")

        # Scheduled time
        dep_date = stb_stop.get("dTimeS", "") or stb_stop.get("dTime", "")
        sch_dt = _parse_hafas_dt(jny.get("date", date_str), dep_date)

        # Realtime time (dTimeR = realtime departure)
        rt_str = stb_stop.get("dTimeR")
        rt_dt = _parse_hafas_dt(jny.get("date", date_str), rt_str) if rt_str else sch_dt

        delay = _calc_delay(sch_dt, rt_dt)

        # Cancelled flag
        cancelled = bool(stb_stop.get("dCncl") or jny.get("isCncl"))

        results.append({
            "line": line_name,
            "direction": direction,
            "scheduled": _iso(sch_dt),
            "realtime": _iso(rt_dt),
            "delay_minutes": delay,
            "platform": stb_stop.get("dPlatfS") or stb_stop.get("dPlatfR") or None,
            "cancelled": cancelled,
        })
    return results


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_hafas_dt(date_str: str, time_str: str | None) -> datetime:
    """
    HAFAS dates are YYYYMMDD, times are HHMMSS (may be > 235959 for next-day).
    """
    if not time_str:
        return datetime.now(tz=timezone.utc)
    # Handle times > 235959 (next-day overflow)
    h = int(time_str[0:2])
    day_offset = 0
    if h >= 24:
        h -= 24
        day_offset = 1
    clean_time = f"{h:02d}{time_str[2:4]}"
    try:
        dt = datetime.strptime(f"{date_str}{clean_time}", "%Y%m%d%H%M")
        from datetime import timedelta
        dt += timedelta(days=day_offset)
        # HAFAS times are local (Europe/Berlin) — attach UTC offset naively
        # pyhafas handles this; for our fallback we mark as local naive and
        # convert using a fixed +01:00 / +02:00 heuristic is complex, so we
        # return UTC-aware by assuming CET (UTC+1) as a conservative default.
        from datetime import timezone as tz_mod
        import zoneinfo
        try:
            berlin = zoneinfo.ZoneInfo("Europe/Berlin")
            dt = dt.replace(tzinfo=berlin)
        except Exception:
            from datetime import timedelta as td
            dt = dt.replace(tzinfo=timezone(td(hours=1)))
        return dt
    except ValueError:
        return datetime.now(tz=timezone.utc)


def _calc_delay(scheduled: datetime, realtime: datetime) -> int:
    if scheduled is None or realtime is None:
        return 0
    delta = realtime - scheduled
    return int(delta.total_seconds() / 60)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat()
