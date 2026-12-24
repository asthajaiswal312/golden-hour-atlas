# Golden Hour Atlas

> **Prototype notice:** Facility details, fleet positions, and risk weights are illustrative placeholders stored in `data.json`. This prototype is for planning demonstrations and does not connect to 112 or live emergency services.

---

## 1. Theme and Problem
**Theme:** Theme 3 — Emergency Care that Saves Crash Victims[cite: 6]

India’s road crashes are growing deadlier—rising from 21.6 deaths per 100 accidents in 2005 to **36.3 in 2024**, with **70.8%** of deaths occurring in rural areas and National Highways carrying **36.6%** of deaths[cite: 6]. Emergency resources are currently planned by district and population rather than by crash risk and distance to *capable* care, creating three gaps:
* **Invisible trauma deserts:** Long highway stretches sit more than 60 minutes from a hospital equipped with CT, neurosurgery/orthopaedics, blood bank, and ICU[cite: 6].
* **Nearest ≠ right:** Ambulances route victims to the nearest facility, leading to secondary transfers that consume the golden hour[cite: 6].
* **Guesswork in spending:** Planners cannot measure how many high-risk highway kilometres a new ambulance base or hospital upgrade actually brings within 60 minutes[cite: 6].

---

## 2. Solution Overview
Golden Hour Atlas is a self-hosted corridor-planning dashboard for exploring trauma-care access along a pilot stretch of **NH-16 in Odisha** (Bhubaneswar–Cuttack–Balasore)[cite: 6]. It maps where crash victims face delays, optimizes where to place ambulances and trauma upgrades, and simulates live dispatch to the nearest *capable* hospital[cite: 6, 7].

**Who uses it:**
* **State Health Department & 108 Ambulance Operator:** Deciding ambulance base placement, trauma upgrades, and dispatch routing[cite: 9].
* **NHAI / PWD:** Placing route-patrol vehicles and training toll-plaza/highway staff as first responders (Rah-Veer clusters) in red zones[cite: 7, 9].
* **District Road Safety Committees:** Tracking quarterly golden-hour coverage KPIs[cite: 9].
* **Hospitals:** Updating capability flags and receiving pre-alerts[cite: 9].

---

## 3. How It Works
The system operates in three layers inside a single web workspace[cite: 6, 7]:
* **Layer 1 — Coverage & Travel-Time Map (Measure):** Splits the pilot highway into ~1 km segments (green `≤ 45 min`, amber `45–60 min`, red `> 60 min`) under **Day (1.0×)**, **Night (1.15×)**, and **Monsoon (1.4×)** speed assumptions.
* **Layer 2 — Resource Optimization (Decide):** Solves the Maximal Covering Location Problem using **PuLP/CBC** (with a greedy fallback) to pick candidate ambulance bases and hospital capability upgrades that maximize risk-weighted 60-minute coverage. Exports active scenarios and priority-derived helper-awareness zones as **GeoJSON**.
* **Layer 3 — Simulated Dispatch & Alerts (Act):** Clicking any highway segment assigns the nearest available ambulance and capable hospital (checking CT, neurosurgery, orthopaedics, blood bank, ICU, and 24×7 availability). Resolving or canceling returns the unit to available; offline units drop coverage and yield unassigned incidents when depleted. Includes optional opt-in **Web Push** alerts using locally generated VAPID keys.

### Tech Stack
* **Backend:** Python, Flask, SQLite, PuLP/CBC, pywebpush
* **Frontend:** HTML/JS, Leaflet (OpenStreetMap tiles), Service Worker (Web Push)
* **Routing:** OSRM road network (public demo server by default, optional self-hosted Docker instance) with straight-line fallback estimates
* **Security & Persistence:** Operator-created accounts with hashed passwords, CSRF-protected API routes, and SQLite persistence (`instance/atlas.sqlite3`) for capability edits, fleet state, and incident history.

---

## 4. Setup and Run

### Windows (PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = & python -c "import secrets; print(secrets.token_hex(32))"
python -m flask --app app create-user
python app.py
