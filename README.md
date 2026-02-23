# HaltMal
![alt text](docs/HaltMalLogo.png)
Real-time departure board for public transit stops.
Python + FastAPI backend, plain HTML/JS frontend, data via HAFAS API.

---

## Requirements

- Python 3.10+
- Internet access (HAFAS API endpoint configured in `hafas_client.py`)

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure your stops

Copy the example config and edit it:

```bash
cp config.example.yaml config.yaml
```

Edit `config.yaml` — set the stop names, optional line/direction filters, and departure count:

```yaml
stops:
  - name: "My Stop"
    line_filter: []        # e.g. ["11", "22"] — empty = show all lines
    direction_filter: []   # e.g. ["City Center"] — empty = show all directions
    max_departures: 3

poll_interval_seconds: 30
port: 8080
```

### 3. (Optional) Discover stop IDs

If stop name lookup is slow or ambiguous, find the exact stop ID first:

```bash
python server.py --discover "My Stop Name"
```

Copy the ID into `config.yaml` as `stop_id` to skip the lookup on every start:

```yaml
stops:
  - name: "My Stop"
    stop_id: "1234567"
```

### 4. Start the server

```bash
python server.py
```

Open `http://localhost:8080` in a browser.

---

## Features

- **Live WebSocket push** — board refreshes every 30 s without page reload
- **Multi-stop** — configure any number of stops; each renders as its own section
- **Line filter** — show only specific lines per stop
- **Direction filter** — show only departures toward a specific destination
- **Auto-reconnect** — exponential backoff (1 s → 30 s max) if connection drops
- **Delay display** — green (on time), yellow (delayed time), red (+N min badge)
- **Cancellations** — crossed-out time + "Ausfall" label
- **Dark board styling** — large text, orange line badges, monospace font

---

## File Structure

```
├── server.py              # FastAPI app, WebSocket, poll loop
├── hafas_client.py        # HAFAS data fetcher (pyhafas + httpx fallback)
├── config.yaml            # Your configuration (gitignored)
├── config.example.yaml    # Example configuration to copy from
├── requirements.txt       # Python dependencies
└── static/
    ├── index.html         # Board HTML shell
    ├── style.css          # Dark board styling
    └── app.js             # WebSocket client + DOM rendering
```

---

## Linux

Identical setup — `uvicorn[standard]` automatically uses `uvloop` on Linux for
better async performance. No extra configuration needed.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `No stops found` | Run `--discover` to verify stop name / get exact spelling |
| Board shows "Keine Abfahrten" | Check `line_filter` / `direction_filter` — set to `[]` to show all |
| WebSocket disconnect loop | Ensure port 8080 is free; try `port: 8081` in config |
| `pyhafas` profile warnings | Ignored — httpx fallback is used automatically |


## TODO
- Different views for the stops
   - Add different views for the stops (suburls)

- Additional Data Sources
   - Add wearther information for the stops
   - Add a data source to figure out whether or not it is a shool holiday

- Delay Probability
   - Add a backend servie to calculate the delay probability based on historical data and current conditions, we might need a database to store historical data for this.
   - Also consider weather for that
   - Display the delay probability on the frontend, perhaps as a percentage or a color-coded indicator