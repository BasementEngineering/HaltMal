"""
Bus departure board — FastAPI server.

Usage:
    python server.py                       # start the board
    python server.py --discover "Name"     # find stop IDs and exit
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import hafas_client
import holidays_client
import weather_client

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("bus-board")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
CONFIG_PATH = BASE_DIR / "config.yaml"

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    # Top-level defaults
    cfg.setdefault("poll_interval_seconds", 30)
    cfg.setdefault("port", 8080)
    # Validate stops list
    if not cfg.get("stops"):
        raise ValueError("config.yaml must contain a non-empty 'stops' list")
    for stop in cfg["stops"]:
        if not stop.get("name"):
            raise ValueError("Each stop in config.yaml must have a 'name'")
        stop.setdefault("line_filter", [])
        stop.setdefault("direction_filter", [])
        stop.setdefault("max_departures", 3)
        stop.setdefault("stop_id", None)
        stop.setdefault("bundesland", None)
    return cfg


config = load_config()


class StopRenameRequest(BaseModel):
    name: str


def save_config() -> None:
    """Serialise *config* dict back to config.yaml (comments are not preserved)."""
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        yaml.dump(config, fh, allow_unicode=True, sort_keys=False)


async def resolve_stop(stop: dict) -> None:
    """Resolve stop_id (and lat/lon) for *stop* in place.

    If stop_id is already set, converts it to str.
    If lat/lon are missing, does a HAFAS name lookup to obtain them.
    Raises HTTPException on failure.
    """
    if stop.get("stop_id"):
        stop["stop_id"] = str(stop["stop_id"])
        logger.info("Stop '%s': using configured stop_id=%s", stop["name"], stop["stop_id"])
        # Fetch coordinates if not yet stored (needed for weather)
        if stop.get("lat") is None or stop.get("lon") is None:
            try:
                matches = await hafas_client.find_stops(stop["name"])
                if matches:
                    stop["lat"] = matches[0]["lat"]
                    stop["lon"] = matches[0]["lon"]
                    logger.info(
                        "Resolved coordinates for '%s': (%.6f, %.6f)",
                        stop["name"], stop["lat"], stop["lon"],
                    )
            except Exception as exc:
                logger.warning("Could not resolve coordinates for '%s': %s", stop["name"], exc)
        return
    logger.info("Resolving stop ID for '%s' …", stop["name"])
    try:
        matches = await hafas_client.find_stops(stop["name"])
    except Exception as exc:
        logger.error("HAFAS error resolving '%s': %s", stop["name"], exc)
        raise HTTPException(status_code=502, detail=f"HAFAS unreachable: {exc}") from exc
    if not matches:
        logger.warning("No stops found for '%s'", stop["name"])
        raise HTTPException(status_code=404, detail=f"No stop found for '{stop['name']}'")
    stop["stop_id"] = matches[0]["id"]
    stop["lat"] = matches[0].get("lat")
    stop["lon"] = matches[0].get("lon")
    logger.info(
        "Resolved '%s' → stop_id=%s (%s)",
        stop["name"],
        stop["stop_id"],
        matches[0]["name"],
    )


# ---------------------------------------------------------------------------
# Connected clients
# ---------------------------------------------------------------------------
_clients: list[WebSocket] = []
_stop_clients: dict[int, list[WebSocket]] = {}


async def broadcast(message: dict[str, Any]) -> None:
    """Send *message* (as JSON) to all connected WebSocket clients."""
    dead: list[WebSocket] = []
    payload = json.dumps(message, ensure_ascii=False)
    for ws in list(_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _clients.remove(ws)


async def broadcast_to_stop(stop_index: int, message: dict[str, Any]) -> None:
    """Send *message* (as JSON) to all clients connected to /ws/{stop_index}."""
    clients = _stop_clients.get(stop_index, [])
    if not clients:
        return
    dead: list[WebSocket] = []
    payload = json.dumps(message, ensure_ascii=False)
    for ws in list(clients):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.remove(ws)


# ---------------------------------------------------------------------------
# Poll loop
# ---------------------------------------------------------------------------
_stops: list[dict] = []


async def poll_loop() -> None:
    """Fetch departures and broadcast to clients on a fixed interval."""
    interval = config["poll_interval_seconds"]
    logger.info("Poll loop started (every %ds)", interval)

    while True:
        try:
            await _fetch_and_broadcast()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unexpected error in poll loop: %s", exc)
            await broadcast(_error_msg(str(exc)))

        await asyncio.sleep(interval)


async def _fetch_one_stop(stop: dict) -> dict:
    max_deps: int = stop["max_departures"]
    departures, wx, holiday = await asyncio.gather(
        hafas_client.get_departures(
            stop_id=stop["stop_id"],
            when=datetime.now(tz=timezone.utc),
            max_trips=max(20, max_deps * 5),
        ),
        weather_client.get_weather(stop["lat"], stop["lon"])
        if stop.get("lat") is not None and stop.get("lon") is not None
        else asyncio.sleep(0),  # no-op coroutine when coords unavailable
        holidays_client.get_school_holiday(stop.get("bundesland")),
    )

    if stop["line_filter"]:
        departures = [d for d in departures if d["line"] in stop["line_filter"]]

    if stop["direction_filter"]:
        lc = [f.lower() for f in stop["direction_filter"]]
        departures = [d for d in departures if any(s in d["direction"].lower() for s in lc)]

    departures.sort(key=lambda d: d.get("scheduled") or "")

    return {
        "stop_name": stop["name"],
        "departures": departures[:max_deps],
        "weather": wx if isinstance(wx, dict) else None,
        "school_holiday": holiday,
    }


async def _fetch_and_broadcast() -> None:
    results = await asyncio.gather(
        *[_fetch_one_stop(s) for s in _stops],
        return_exceptions=True,
    )

    stops_payload: list[dict] = []
    for stop, result in zip(_stops, results):
        if isinstance(result, Exception):
            logger.error("Failed to fetch stop '%s': %s", stop["name"], result)
            stops_payload.append({"stop_name": stop["name"], "departures": []})
        else:
            stops_payload.append(result)

    message = {
        "type": "departures",
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "stops": stops_payload,
    }

    if _clients:
        total = sum(len(s["departures"]) for s in stops_payload)
        logger.info(
            "Broadcasting %d departure(s) across %d stop(s) to %d client(s)",
            total, len(stops_payload), len(_clients),
        )
    await broadcast(message)

    for i, clients in list(_stop_clients.items()):
        if clients and 0 <= i < len(stops_payload):
            per_stop_msg = {
                "type": "departures",
                "timestamp": message["timestamp"],
                "stops": [stops_payload[i]],
            }
            await broadcast_to_stop(i, per_stop_msg)


def _error_msg(text: str) -> dict[str, Any]:
    return {
        "type": "error",
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "message": text,
    }


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _stops

    for stop in config["stops"]:
        try:
            await resolve_stop(stop)
        except HTTPException as exc:
            logger.error("Failed to resolve stop '%s': %s", stop["name"], exc.detail)
            sys.exit(1)
        except Exception as exc:
            logger.error("Failed to resolve stop '%s': %s", stop["name"], exc)
            sys.exit(1)

    _stops = config["stops"]
    save_config()  # persist lat/lon resolved above

    # Start poll loop as background task
    poll_task = asyncio.create_task(poll_loop())

    yield

    poll_task.cancel()
    try:
        await poll_task
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(title="Bus Departure Board", lifespan=lifespan)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    _clients.append(ws)
    logger.info("WebSocket client connected (total: %d)", len(_clients))

    # Send latest data immediately on connect
    try:
        await _fetch_and_broadcast()
    except Exception as exc:
        logger.warning("Initial fetch failed: %s", exc)

    try:
        while True:
            # Keep connection alive; client messages are ignored
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        if ws in _clients:
            _clients.remove(ws)
        logger.info("WebSocket client disconnected (total: %d)", len(_clients))


@app.get("/stops/{stop_index}")
async def stop_page(stop_index: int) -> FileResponse:
    if stop_index < 0 or stop_index >= len(_stops):
        raise HTTPException(status_code=404, detail="Stop index out of range")
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.websocket("/ws/{stop_index}")
async def websocket_stop_endpoint(ws: WebSocket, stop_index: int) -> None:
    if stop_index < 0 or stop_index >= len(_stops):
        await ws.close(code=1008)
        return
    await ws.accept()
    if stop_index not in _stop_clients:
        _stop_clients[stop_index] = []
    _stop_clients[stop_index].append(ws)
    logger.info(
        "WebSocket per-stop client connected (stop=%d, total for stop: %d)",
        stop_index, len(_stop_clients[stop_index]),
    )

    try:
        stop = _stops[stop_index]
        result = await _fetch_one_stop(stop)
        initial_msg = {
            "type": "departures",
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "stops": [result],
        }
        await ws.send_text(json.dumps(initial_msg, ensure_ascii=False))
    except Exception as exc:
        logger.warning("Initial fetch for stop %d failed: %s", stop_index, exc)

    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        clients = _stop_clients.get(stop_index, [])
        if ws in clients:
            clients.remove(ws)
        logger.info(
            "WebSocket per-stop client disconnected (stop=%d, total for stop: %d)",
            stop_index, len(_stop_clients.get(stop_index, [])),
        )


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@app.post("/api/stops")
async def add_stop(body: StopRenameRequest):
    """Add a new stop, resolve its ID, persist to config.yaml, and broadcast."""
    new_name = body.name.strip()
    if not new_name:
        raise HTTPException(status_code=422, detail="Name must not be empty")

    max_deps = config["stops"][0]["max_departures"] if config["stops"] else 3
    stop: dict[str, Any] = {
        "name": new_name,
        "stop_id": None,
        "line_filter": [],
        "direction_filter": [],
        "max_departures": max_deps,
    }

    await resolve_stop(stop)  # raises HTTPException on failure; nothing appended yet

    config["stops"].append(stop)  # _stops references the same list
    save_config()

    try:
        await _fetch_and_broadcast()
    except Exception as exc:
        logger.warning("Broadcast after add failed: %s", exc)

    return {"ok": True, "index": len(config["stops"]) - 1, "stop_id": stop["stop_id"], "resolved_name": stop["name"]}


@app.delete("/api/stops/{index}")
async def delete_stop(index: int):
    """Delete a stop by index, persist to config.yaml, and broadcast."""
    if index < 0 or index >= len(config["stops"]):
        raise HTTPException(status_code=422, detail="Stop index out of range")
    if len(config["stops"]) <= 1:
        raise HTTPException(status_code=422, detail="Cannot delete the last stop")

    config["stops"].pop(index)  # _stops references the same list
    save_config()

    try:
        await _fetch_and_broadcast()
    except Exception as exc:
        logger.warning("Broadcast after delete failed: %s", exc)

    return {"ok": True}


@app.patch("/api/stops/{index}")
async def rename_stop(index: int, body: StopRenameRequest):
    """Rename a stop, re-resolve its ID, persist to config.yaml, and broadcast."""
    if index < 0 or index >= len(config["stops"]):
        raise HTTPException(status_code=422, detail="Stop index out of range")
    new_name = body.name.strip()
    if not new_name:
        raise HTTPException(status_code=422, detail="Name must not be empty")

    stop = config["stops"][index]
    old_name = stop["name"]
    old_stop_id = stop.get("stop_id")

    stop["name"] = new_name
    stop["stop_id"] = None

    try:
        await resolve_stop(stop)
    except HTTPException:
        stop["name"] = old_name
        stop["stop_id"] = old_stop_id
        raise

    save_config()

    try:
        await _fetch_and_broadcast()
    except Exception as exc:
        logger.warning("Broadcast after rename failed: %s", exc)

    return {"ok": True, "stop_id": stop["stop_id"], "resolved_name": stop["name"]}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _cli_discover(stop_name: str) -> None:
    """Print matching stop IDs for *stop_name* and exit."""

    async def _run() -> None:
        print(f"Searching for stops matching '{stop_name}' …\n")
        try:
            matches = await hafas_client.find_stops(stop_name)
        except Exception as exc:
            print(f"Error: {exc}")
            sys.exit(1)

        if not matches:
            print("No stops found.")
            sys.exit(0)

        print(f"{'ID':<15}  {'Name':<50}  {'Lat':>10}  {'Lon':>10}")
        print("-" * 90)
        for m in matches:
            print(f"{m['id']:<15}  {m['name']:<50}  {m['lat']:>10.6f}  {m['lon']:>10.6f}")

    asyncio.run(_run())


def main() -> None:
    parser = argparse.ArgumentParser(description="Bus departure board")
    parser.add_argument(
        "--discover",
        metavar="STOP_NAME",
        help="Find stop IDs matching STOP_NAME and exit",
    )
    args = parser.parse_args()

    if args.discover:
        _cli_discover(args.discover)
        sys.exit(0)

    import uvicorn

    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=config["port"],
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
