# Golden Hour Atlas

A self-hosted corridor-planning dashboard for exploring trauma-care access along a pilot section of NH-16 in Odisha. It combines a simplified road map, hospital capability flags, ambulance availability, simulated incident dispatch, and a coverage optimizer in one workspace.

> **Prototype notice:** Facility details, fleet positions, and risk weights are illustrative placeholders stored in `data.json`. This prototype is for planning demonstrations and does not connect to 112 or live emergency services.

## Key Features

- **Coverage & Travel-Time Map:** Color-coded ~1 km highway segments (green ≤ 45 min, amber 45–60 min, red > 60 min) under **Day (1.0×)**, **Night (1.15×)**, and **Monsoon (1.4×)** assumptions.
- **Resource Optimization:** Maximizes risk-weighted 60-minute coverage by selecting candidate ambulance bases and hospital capability upgrades using **PuLP/CBC** (with a greedy fallback).
- **Simulated Dispatch Lifecycle:** Click any highway segment to assign the nearest available ambulance and capable hospital (CT, neurosurgery, orthopaedics, blood bank, ICU, and 24×7 availability). Resolving or canceling returns the unit to available; offline units drop coverage and yield unassigned incidents when depleted.
- **Persistence & Security:** Operator-created accounts with hashed passwords, CSRF-protected API routes, and SQLite persistence for capability edits, fleet state, and incident history.
- **GeoJSON Export & Helper Zones:** Export the active route scenario and priority-derived helper-awareness zones as GeoJSON.
- **Model Validation Loop:** Record observed travel times alongside frozen model estimates to compute absolute error and signed bias by travel profile.
- **Best-Effort Alerts:** Optional opt-in Web Push notifications using locally generated VAPID keys.

## Tech Stack

- **Backend:** Python, Flask, SQLite, PuLP/CBC, `pywebpush`
- **Frontend:** HTML/JS, Leaflet (OpenStreetMap tiles), Service Worker (Web Push)
- **Routing:** OSRM road network (public demo server by default, optional self-hosted Docker instance) with straight-line fallback estimates

## Quick Start

### Windows (PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
\$env:SECRET_KEY = & python -c "import secrets; print(secrets.token_hex(32))"
python -m flask --app app create-user
python app.py
