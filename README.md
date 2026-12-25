# Golden Hour Atlas
 
**Where do crash victims die waiting?** A corridor-planning dashboard that maps, kilometre by kilometre, how long a crash victim on a highway takes to reach a hospital that can actually treat them. It then shows where new ambulances or hospital upgrades close the gaps, and simulates dispatch to the nearest *capable* hospital.
 
> Road Safety Innovation Challenge & Hackathon 2027 · **Theme 3: Emergency Care that Saves Crash Victims**
> Team **MNNITBugs** · Motilal Nehru National Institute of Technology Allahabad
 
> ⚠️ **Prototype notice:** Facility details, fleet positions and risk weights are illustrative placeholders stored in `data.json`. This prototype is for planning demonstrations and does **not** connect to 112 or any live emergency service.
 
---
 
## 1. Theme and problem
 
**Theme:** Theme 3, Emergency Care that Saves Crash Victims.
 
India's road crashes are getting deadlier: deaths per 100 accidents rose from **21.6 in 2005 to 36.3 in 2024**. **70.8%** of deaths happen in rural areas, and National Highways carry **36.6%** of deaths on about 31% of accidents. The Law Commission of India's 201st Report says doctors estimate about half of accident victims could be saved with timely care.
 
Emergency resources are planned by district and population, not by crash risk and distance to *capable* care. This creates three gaps:
 
- **Trauma deserts nobody watches.** Long highway stretches sit more than 60 minutes from a hospital with CT, neurosurgery/orthopaedics, a blood bank and an ICU. Researchers have measured this in one-time studies of single areas, but no tool planners use tracks it continuously.
- **Nearest ≠ right.** Ambulances take victims to the nearest facility. If it can't treat major trauma, the victim needs a second transfer that uses up the golden hour.
- **Guesswork in spending.** Planners can't measure how many high-risk highway kilometres a new ambulance base or hospital upgrade actually brings within 60 minutes.
 
**Road users protected:** crash victims on high-speed rural highways, especially two-wheeler riders (46.2% of 2024 deaths) and people aged 18–45 (66.1%).
 
**Pilot place:** NH-16 in Odisha (Bhubaneswar–Cuttack–Balasore).
 
---
 
## 2. Solution overview
 
Golden Hour Atlas is a self-hosted web dashboard for exploring trauma-care access along the NH-16 pilot stretch. It does three things:
 
| Layer | What it does |
|---|---|
| **Measure:** coverage and travel-time map | Colours every ~1 km segment by time to a capable hospital: green ≤ 45 min, amber 45–60 min, red > 60 min. There are separate views for day, night and monsoon. |
| **Decide:** resource optimisation | Picks candidate ambulance bases and hospital capability upgrades that maximise risk-weighted 60-minute coverage, and exports the scenario as GeoJSON. |
| **Act:** simulated dispatch and alerts | Click any segment to simulate a crash. The system assigns the nearest available ambulance and the nearest *capable* hospital, then tracks the incident until it's resolved. |
 
**Who uses it**
 
| User | Use |
|---|---|
| State Health Department and 108 ambulance operator | Ambulance base placement, trauma upgrades, dispatch routing |
| NHAI / PWD | Placing route-patrol vehicles and training toll-plaza and highway staff as first responders (Rah-Veer clusters) in red zones |
| District Road Safety Committees | Tracking golden-hour coverage every quarter |
| Hospitals | Updating capability flags and receiving pre-alerts |
 
---
 
## 3. How it works
 
### Architecture
 
```
            data.json (facilities, fleet, risk weights: illustrative)
                                   │
                                   ▼
 ┌───────────────────────── Flask backend ─────────────────────────┐
 │                                                                  │
 │  Layer 1: MEASURE          Layer 2: DECIDE       Layer 3: ACT    │
 │  ~1 km segments            Max covering          Simulated       │
 │  × speed profile           location model        dispatch        │
 │  (Day 1.0×, Night 1.15×,   PuLP/CBC +            nearest free    │
 │   Monsoon 1.4×)            greedy fallback       ambulance +     │
 │  travel time via OSRM      → GeoJSON export      capable hospital│
 │  (straight-line fallback)                        → Web Push alert│
 │                                                                  │
 │  Auth (hashed passwords) · CSRF-protected API · SQLite store     │
 └──────────────────────────────────┬───────────────────────────────┘
                                    ▼
               Leaflet dashboard (OpenStreetMap tiles)
               + Service Worker for opt-in Web Push
```
 
### Components
 
**Layer 1: Coverage and travel-time map (Measure)**
- Splits the pilot highway into ~1 km segments.
- Travel times come from the OSRM road network. If OSRM can't be reached, the app falls back to straight-line estimates.
- Speed assumptions: **Day 1.0×**, **Night 1.15×**, **Monsoon 1.4×** travel-time multipliers.
- A hospital counts as *capable* only if it has CT, neurosurgery, orthopaedics, a blood bank, an ICU and 24×7 availability.
 
**Layer 2: Resource optimisation (Decide)**
- Solves the **Maximal Covering Location Problem** with **PuLP/CBC**, with a greedy fallback.
- Chooses candidate ambulance bases and hospital capability upgrades that maximise risk-weighted 60-minute coverage.
- Exports active scenarios and helper-awareness zones (derived from segment priority) as **GeoJSON**.
 
**Layer 3: Simulated dispatch and alerts (Act)**
- Clicking a highway segment creates an incident and assigns the nearest available ambulance and capable hospital.
- Resolving or cancelling an incident returns the unit to the available pool. Taking a unit offline reduces coverage. When no unit is free, incidents stay unassigned.
- Optional, opt-in **Web Push** alerts use locally generated VAPID keys.
 
**Security and persistence**
- Accounts are created by an operator, and passwords are stored hashed.
- API routes are CSRF-protected.
- SQLite (`instance/atlas.sqlite3`) stores capability edits, fleet state and incident history.
 
### Tech stack
 
| Part | Technology |
|---|---|
| Backend | Python, Flask, SQLite, PuLP/CBC, pywebpush |
| Frontend | HTML/JS, Leaflet, OpenStreetMap tiles, Service Worker (Web Push) |
| Routing | OSRM: public demo server by default, optional self-hosted Docker instance; straight-line fallback |
 
---
 
## 4. Setup and run
 
**Prerequisites:** Python 3.10+ and an internet connection (for map tiles and the public OSRM server).
 
### Windows (PowerShell)
 
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = & python -c "import secrets; print(secrets.token_hex(32))"
python -m flask --app app create-user
python app.py
```
 
### macOS / Linux
 
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
python -m flask --app app create-user
python app.py
```
 
Then open the address printed in the terminal (Flask's default is `http://127.0.0.1:5000`) and log in with the account you just created.
 
**Try it**
1. Switch between **Day / Night / Monsoon** to see segments change colour.
2. Run the **optimiser** and compare coverage before and after.
3. **Click a highway segment** to simulate a crash and watch the ambulance and hospital assignment.
4. Optional: enable **Web Push** in the browser to receive incident alerts.
 
**Optional: self-hosted OSRM.** For heavier use, run OSRM in Docker instead of the public demo server and point the app at it. `[Add the exact setting or environment variable used in app.py.]`
 
---
 
## 5. Data or components
 
The project is software only and needs no hardware.
 
| Data | Use | Source | Notes |
|---|---|---|---|
| `data.json`: facilities, capability flags, fleet positions, risk weights | Hospitals, ambulances, segment risk | Created by the team | **Illustrative placeholders, not verified real-world data** |
| Road network and routing | Travel times | OSRM over OpenStreetMap data | © OpenStreetMap contributors, ODbL |
| Map tiles | Base map | OpenStreetMap | © OpenStreetMap contributors |
| Road-death statistics | Problem statement | 2024 MoRTH figures quoted in the hackathon brief | — |
 
**Libraries:** Flask, PuLP (CBC solver), pywebpush, Leaflet, SQLite. Full list in `requirements.txt`.
 
**Cost:** ₹0 to run locally. Everything is open source, and the app runs on a single laptop or a small server.
 
**To deploy for real**, `data.json` would be replaced with verified data: hospital capability lists checked with hospitals, actual 108 base locations, and crash or black-spot records from NHAI or the State.
 
**Prior work we build on:**
- Ahuja, Tiwari & Bhalla, *Going to the nearest hospital vs designated trauma centre for road traffic crashes* (Delhi).
- *Road accidents on Indian National Highways: ambulance reachability and transportation of injured*, J. Family Medicine & Primary Care (2024).
- S. Wajid, *Ambulance location optimization for enhanced coverage and survivability in Delhi*, IIT Delhi (2023).
 
---
 
## 6. Results
 
> These local measurements use the **illustrative data in `data.json`** and show prototype behavior, not real-world coverage on NH-16. OSRM was intentionally made unreachable for the run, so travel times use the straight-line estimate fallback. Measurements used an isolated temporary database; optimizer timings are single-run results and may vary by machine and load.
 
| Test | Condition | Result |
|---|---|---|
| Segments scored on the pilot stretch | Day / Night / Monsoon | 179 risk-scored route samples for each profile; dashboard emits 178 route intervals. Routing mode was straight-line estimate fallback for all profiles. |
| Baseline risk-weighted coverage within 60 min | Night profile (1.15×) | 22.2538056961% (75.2024608162 / 337.930787404 risk weight). Context: Day 24.3362692741%; Monsoon 18.5590439437%. |
| Coverage after optimiser (up to 3 new sites, 0 upgrades) | Night profile | 26.9005805229%; PuLP/CBC selected Jagatpur and Khantapada (2 sites; 3 is the maximum). |
| Optimiser solve time (PuLP/CBC vs greedy) | Local machine | PuLP exact: 222.117 ms, 26.9005805229% coverage. Greedy: 15.219 ms, 26.9005805229% coverage. |
| Dispatch picks a capable hospital over a nearer non-capable one | Simulated incidents across 178 intervals | 123/178 cases. Examples (night transport estimates): segment 39, H3 Chandikhole CHC 26.1 min vs H2 Cuttack medical college 27.6 min; segment 40, H3 24.6 min vs H2 29.0 min. |
| Behaviour when all units are busy or offline | Simulated | After all 5 ambulances were busy, the next incident was unassigned. With all 5 offline, an incident was also unassigned. |
| OSRM outage | Demo server unreachable | Confirmed: engine reported `ESTIMATE (OSRM unreachable)` and used straight-line estimates. |
 
### Where it fails (known limitations)
 
- **Placeholder data.** Facilities, fleet and risk weights are illustrative, so coverage numbers don't describe the real NH-16 yet.
- **Speed multipliers are assumptions.** The Night (1.15×) and Monsoon (1.4×) factors haven't been calibrated against real ambulance trips, so rain and night conditions may be worse than shown.
- **Straight-line fallback underestimates time.** When OSRM is unavailable, the straight-line estimates ignore road layout and will look faster than reality on winding rural roads.
- **Public OSRM demo server.** It has usage limits and no uptime guarantee, so it isn't suitable for production. A real deployment needs a self-hosted instance.
- **Rural map quality.** Missing or wrongly tagged OpenStreetMap roads in rural areas can distort travel times.
- **Capability flags go stale.** A hospital's CT scanner or surgeon may be unavailable on a given day. Flags are only as accurate as their last update.
- **Not a live dispatch system.** Dispatch is simulated and isn't connected to 112. Real-world impact depends on authorities acting on the plans.
 
---
 
## 7. Demo and pitch links
 
| Item | Link |
|---|---|
| Demo video (≤ 2 min) | `https://drive.google.com/file/d/16WtijrIi_hBIHGSSQ-d6S9j0Nh5cDJ1H/view?usp=sharing` |
| Pitch deck | [Golden Hour Atlas - Pitch Deck.pdf](https://github.com/user-attachments/files/36818673/Golden.Hour.Atlas.-.Pitch.Deck.pdf)|
| Idea submission | [Golden Hour Atlas - Idea Submission (1).pdf](https://github.com/user-attachments/files/36818677/Golden.Hour.Atlas.-.Idea.Submission.1.pdf)

 
**What the demo shows:** the NH-16 map in day vs monsoon view → a red stretch beyond 60 minutes → the optimiser adding sites and the coverage rising → a click on a segment dispatching an ambulance to a capable hospital instead of the nearest one → a Web Push alert. Everything in the video runs from this repository.
 
---
 
## 8. Team
 
**Team MNNITBugs** · Motilal Nehru National Institute of Technology Allahabad
 
| Member | Role | Built |
|---|---|---|
| **Astha Jaiswal** | Backend, dispatch and security | <ul><li>Flask application structure and API routes</li><li>OSRM routing integration with straight-line fallback</li><li>Layer 3 simulated dispatch: incident lifecycle, fleet availability, offline units, unassigned incidents</li><li>SQLite persistence for capability edits, fleet state and incident history</li><li>Operator accounts, password hashing, CSRF protection</li><li>Web Push alerts (pywebpush, VAPID keys, Service Worker)</li></ul> |
| **Vaishnavi Tiwari** | Data, optimisation and frontend | <ul><li>`data.json` dataset: facilities, capability flags, fleet positions, risk weights</li><li>Layer 1 coverage map: ~1 km segmenting, Day/Night/Monsoon speed profiles, colour bands</li><li>Layer 2 optimiser: max covering location model in PuLP/CBC, greedy fallback, GeoJSON export</li><li>Leaflet dashboard and map interactions</li><li>Demo video, pitch deck and idea submission</li></ul> |
 
**Shared:** problem research, architecture design, testing, the README, and the results in Section 6.
 
---
 
*Map data © OpenStreetMap contributors (ODbL). Problem statistics are from the hackathon brief (2024 MoRTH figures). This prototype is a planning and demonstration tool. It isn't connected to emergency services and doesn't replace medical or dispatcher judgement.*
 
