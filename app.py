import datetime
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from getpass import getpass
from urllib.parse import urlsplit
from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from requests import RequestException
from werkzeug.security import check_password_hash, generate_password_hash
import engine as E

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "").lower() in ("1", "true"),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
DB_PATH = os.getenv(
    "ATLAS_DB",
    os.path.join(os.path.dirname(__file__), "instance", "atlas.sqlite3"),
)
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)


@contextmanager
def database():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_database():
    with database() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hospitals "
            "(id TEXT PRIMARY KEY, capabilities TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS ambulances "
            "(id TEXT PRIMARY KEY, base_index INTEGER NOT NULL, name TEXT NOT NULL, "
            "status TEXT NOT NULL CHECK(status IN ('available', 'busy', 'offline')))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS incidents "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, "
            "km INTEGER NOT NULL, profile TEXT NOT NULL, status TEXT NOT NULL, "
            "ambulance_id TEXT, payload TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS users "
            "(username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS push_subscriptions "
            "(endpoint TEXT PRIMARY KEY, username TEXT NOT NULL, subscription TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS validation_samples "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, "
            "km INTEGER NOT NULL, profile TEXT NOT NULL, predicted_minutes REAL NOT NULL, "
            "observed_minutes REAL NOT NULL, source_type TEXT NOT NULL, username TEXT NOT NULL)"
        )
        for hospital in E.D["hospitals"]:
            capabilities = {flag: bool(hospital[flag]) for flag in E.HOSPITAL_FLAGS}
            conn.execute(
                "INSERT OR IGNORE INTO hospitals (id, capabilities) VALUES (?, ?)",
                (hospital["id"], json.dumps(capabilities)),
            )
        for index, base in enumerate(E.D["bases"]):
            conn.execute(
                "INSERT OR IGNORE INTO ambulances (id, base_index, name, status) "
                "VALUES (?, ?, ?, 'available')",
                (f"AMB-{index + 1:02}", index, f"Ambulance {index + 1:02}"),
            )


init_database()
G = E.build()


@app.cli.command("create-user")
def create_user():
    """Create a login account without exposing passwords in command history."""
    username = input("Username: ").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}", username):
        raise SystemExit("Use 3-64 characters: letters, numbers, dot, underscore, or hyphen.")
    password = getpass("Password (at least 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")
    if len(password) < 12:
        raise SystemExit("Password must be at least 12 characters.")
    with database() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise SystemExit("That username already exists.")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
            (
                username,
                generate_password_hash(password),
                datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            ),
        )
    print(f"Created account '{username}'.")


@app.before_request
def require_login_and_csrf():
    if request.path in ("/login", "/service-worker.js"):
        return None
    if request.path in ("/api/health", "/api/auth"):
        return None
    if "username" not in session:
        if request.path.startswith("/api/"):
            return jsonify(error="Authentication required"), 401
        return redirect(url_for("login"))
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        expected = session.get("csrf_token")
        supplied = request.headers.get("X-CSRF-Token", "")
        if not expected or not hmac.compare_digest(expected, supplied):
            if request.path.startswith("/api/"):
                return jsonify(error="Missing or invalid CSRF token"), 400
            return "Missing or invalid CSRF token", 400
    return None


def current_hospitals():
    hospitals = []
    with database() as conn:
        rows = {
            row["id"]: json.loads(row["capabilities"])
            for row in conn.execute("SELECT id, capabilities FROM hospitals")
        }
    for original in E.D["hospitals"]:
        hospital = dict(original)
        hospital.update(rows[hospital["id"]])
        hospitals.append(hospital)
    return hospitals


def vapid_settings():
    return (
        os.getenv("VAPID_PUBLIC_KEY"),
        os.getenv("VAPID_PRIVATE_KEY"),
        os.getenv("VAPID_SUBJECT"),
    )


def valid_push_endpoint(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 4096:
        return False
    try:
        parsed = urlsplit(endpoint)
        port = parsed.port
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    allowed = (
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "notify.windows.com",
        "web.push.apple.com",
    )
    return (
        parsed.scheme == "https"
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
        and bool(parsed.path)
        and any(host == domain or host.endswith("." + domain) for domain in allowed)
    )


def send_push_notifications(payload, username=None):
    public_key, private_key, subject = vapid_settings()
    if not public_key or not subject:
        return {"status": "not_configured", "sent": 0, "failed": 0}
    if not subject.startswith(("mailto:", "https://")):
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": 0,
            "error": "VAPID_SUBJECT must be a mailto: or https:// contact",
        }
    if not private_key or not os.path.isfile(private_key):
        return {
            "status": "configuration_error",
            "sent": 0,
            "failed": 0,
            "error": "VAPID_PRIVATE_KEY must point to a readable PEM file",
        }
    with database() as conn:
        if username is None:
            rows = conn.execute(
                "SELECT endpoint, subscription FROM push_subscriptions"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT endpoint, subscription FROM push_subscriptions WHERE username = ?",
                (username,),
            ).fetchall()
    if not rows:
        return {"status": "no_subscribers", "sent": 0, "failed": 0}
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return {
            "status": "error",
            "sent": 0,
            "failed": len(rows),
            "error": "pywebpush is missing; install requirements.txt",
        }

    sent, failures = 0, []
    for row in rows:
        try:
            webpush(
                subscription_info=json.loads(row["subscription"]),
                data=json.dumps(payload),
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                ttl=300,
                timeout=5,
            )
            sent += 1
        except WebPushException as error:
            status_code = error.status_code
            failures.append(status_code or "push_error")
            if status_code in (404, 410):
                with database() as conn:
                    conn.execute(
                        "DELETE FROM push_subscriptions WHERE endpoint = ?",
                        (row["endpoint"],),
                    )
        except RequestException:
            failures.append("network_error")
    status = "sent" if not failures else ("partial_failure" if sent else "failed")
    result = {"status": status, "sent": sent, "failed": len(failures)}
    if failures:
        result["errors"] = failures
    return result


def json_body():
    body = request.get_json()
    if not isinstance(body, dict):
        return None
    return body


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(405)
def api_error(error):
    return jsonify(error=error.description or "Request failed"), error.code


@app.get("/")
def home():
    return app.send_static_file("index.html")


@app.get("/service-worker.js")
def service_worker():
    response = app.send_static_file("service-worker.js")
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/login", methods=["GET", "POST"])
def login():
    csrf_token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
    if request.method == "GET":
        if "username" in session:
            return redirect(url_for("home"))
        return render_template("login.html", csrf_token=csrf_token, error=None)

    if not hmac.compare_digest(csrf_token, request.form.get("csrf_token", "")):
        return render_template(
            "login.html", csrf_token=csrf_token, error="Session expired. Please try again."
        ), 400
    username = request.form.get("username", "").strip().lower()
    password = request.form.get("password", "")
    with database() as conn:
        user = conn.execute(
            "SELECT username, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password):
        return render_template(
            "login.html", csrf_token=csrf_token, error="Invalid username or password."
        ), 401
    session.clear()
    session.permanent = True
    session["username"] = user["username"]
    session["csrf_token"] = secrets.token_urlsafe(32)
    return redirect(url_for("home"))


@app.get("/api/auth")
def auth_status():
    csrf_token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return jsonify(
        authenticated="username" in session,
        username=session.get("username"),
        csrf_token=csrf_token,
    )


@app.get("/api/push/config")
def push_config():
    public_key, private_key, subject = vapid_settings()
    enabled = bool(
        public_key
        and private_key
        and os.path.isfile(private_key)
        and subject
        and subject.startswith(("mailto:", "https://"))
    )
    return jsonify(
        enabled=enabled,
        public_key=public_key if enabled else None,
    )


@app.post("/api/push/subscribe")
def push_subscribe():
    body = json_body()
    subscription = body.get("subscription") if body else None
    endpoint = subscription.get("endpoint") if isinstance(subscription, dict) else None
    keys = subscription.get("keys") if isinstance(subscription, dict) else None
    if (
        not valid_push_endpoint(endpoint)
        or not isinstance(keys, dict)
        or not all(isinstance(keys.get(key), str) and keys[key] for key in ("p256dh", "auth"))
    ):
        return jsonify(error="A valid browser push subscription is required"), 400
    with database() as conn:
        conn.execute(
            "INSERT INTO push_subscriptions (endpoint, username, subscription) "
            "VALUES (?, ?, ?) ON CONFLICT(endpoint) DO UPDATE SET "
            "username = excluded.username, subscription = excluded.subscription",
            (endpoint, session["username"], json.dumps(subscription)),
        )
    return jsonify(ok=True)


@app.delete("/api/push/subscribe")
def push_unsubscribe():
    body = json_body()
    endpoint = body.get("endpoint") if body else None
    if not valid_push_endpoint(endpoint):
        return jsonify(error="A valid browser push endpoint is required"), 400
    with database() as conn:
        conn.execute(
            "DELETE FROM push_subscriptions WHERE endpoint = ? AND username = ?",
            (endpoint, session["username"]),
        )
    return jsonify(ok=True)


@app.post("/api/push/test")
def push_test():
    result = send_push_notifications(
        {
            "title": "Golden Hour Atlas test",
            "body": "This is a test browser notification, not an emergency alert.",
            "url": "/",
        },
        username=session["username"],
    )
    if result["status"] == "not_configured":
        return jsonify(error="Browser push is not configured"), 503
    if result["status"] == "no_subscribers":
        return jsonify(error="Enable browser notifications on this device first"), 409
    if result["status"] in (
        "error",
        "configuration_error",
        "failed",
        "partial_failure",
    ):
        return jsonify(
            error="One or more browser notifications failed",
            notifications=result,
        ), 502
    return jsonify(ok=True, **result)


@app.post("/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/health")
def health():
    return jsonify(ok=True, routing_source=G["source"])


@app.get("/api/atlas")
def atlas():
    args = request.args
    profile = args.get("profile", "night")
    if profile not in E.SPEED:
        return jsonify(error="profile must be day, night, or monsoon"), 400
    try:
        nb, nu = int(args.get("nb", 2)), int(args.get("nu", 2))
    except ValueError:
        return jsonify(error="nb and nu must be integers"), 400
    if not 0 <= nb <= len(E.D["sites"]) or not 0 <= nu <= len(E.D["hospitals"]):
        return jsonify(error="nb or nu is outside the supported range"), 400
    view = args.get("view", "after")
    if view not in ("before", "after"):
        return jsonify(error="view must be before or after"), 400

    hospitals = current_hospitals()
    capable_indices = {
        index for index, hospital in enumerate(hospitals)
        if all(hospital[cap] for cap in E.CAPS)
    }

    with database() as conn:
        ambulances = [
            dict(row) for row in conn.execute(
                "SELECT id, name, base_index, status FROM ambulances ORDER BY base_index"
            )
        ]
    active_bases = [a["base_index"] for a in ambulances if a["status"] == "available"]
    sites, upgrades, solver = E.optimise(
        G,
        profile,
        nb,
        nu,
        base_indices=active_bases,
        hospital_indices=capable_indices,
    )
    before = E.evaluate(
        G,
        profile,
        base_indices=active_bases,
        hospital_indices=capable_indices,
    )
    after = E.evaluate(
        G,
        profile,
        sites,
        upgrades,
        base_indices=active_bases,
        hospital_indices=capable_indices,
    )
    evaluation = before if view == "before" else after
    features = []
    for i in range(len(G["seg"]) - 1):
        metrics = evaluation[i]
        reachable = metrics["response"] < 1e6 and metrics["transport"] < 1e6
        total = metrics["total"] if reachable else None
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": G["seg"][i:i + 2]},
            "properties": {
                "km": i,
                "base": metrics["base"],
                "hosp": metrics["hosp"],
                "response": metrics["response"] if reachable else None,
                "transport": metrics["transport"] if reachable else None,
                "total": total,
                "risk": G["risk"][i],
                "priority": G["risk"][i] * max(0, total - 60) if reachable else None,
            },
        })
    helper_zones = []
    for feature in sorted(
        (
            feature for feature in features
            if feature["properties"]["priority"] is not None
            and feature["properties"]["priority"] > 0
        ),
        key=lambda feature: feature["properties"]["priority"],
        reverse=True,
    )[:5]:
        start, end = feature["geometry"]["coordinates"]
        properties = feature["properties"]
        helper_zones.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2],
            },
            "properties": {
                "km": properties["km"],
                "priority": properties["priority"],
                "total": properties["total"],
                "kind": "candidate_helper_awareness_zone",
            },
        })
    return jsonify(
        geojson={"type": "FeatureCollection", "features": features},
        helper_zones={"type": "FeatureCollection", "features": helper_zones},
        provenance=E.D["provenance"],
        source=G["source"],
        solver=solver,
        before=E.coverage(G, before),
        after=E.coverage(G, after),
        hospitals=hospitals,
        bases=E.D["bases"],
        ambulances=ambulances,
        sites=[E.D["sites"][i] for i in sites],
        upgrades=[hospitals[j]["id"] for j in upgrades],
    )


@app.get("/api/validation")
def validation_summary():
    with database() as conn:
        summary = [
            dict(row)
            for row in conn.execute(
                "SELECT profile, COUNT(*) AS sample_count, "
                "ROUND(AVG(ABS(observed_minutes - predicted_minutes)), 2) AS mae_minutes, "
                "ROUND(AVG(observed_minutes - predicted_minutes), 2) AS mean_bias_minutes "
                "FROM validation_samples GROUP BY profile ORDER BY profile"
            )
        ]
        samples = [
            dict(row)
            for row in conn.execute(
                "SELECT id, created_at, km, profile, predicted_minutes, "
                "observed_minutes, source_type FROM validation_samples "
                "ORDER BY id DESC LIMIT 20"
            )
        ]
    return jsonify(
        sample_count=sum(item["sample_count"] for item in summary),
        by_profile=summary,
        samples=samples,
        note="Samples are operator-entered; metrics are not a validation claim until the source data is independently checked.",
    )


@app.post("/api/validation")
def add_validation_sample():
    body = json_body()
    if body is None:
        return jsonify(error="A JSON object is required"), 400
    raw_segment = body.get("km")
    if isinstance(raw_segment, bool) or not isinstance(raw_segment, int):
        return jsonify(error="km must be an integer route segment"), 400
    segment = raw_segment
    if not 0 <= segment < len(G["seg"]) - 1:
        return jsonify(error=f"km must be between 0 and {len(G['seg']) - 2}"), 400
    profile = body.get("profile")
    if profile not in E.SPEED:
        return jsonify(error="profile must be day, night, or monsoon"), 400
    observed = body.get("observed_minutes")
    if (
        isinstance(observed, bool)
        or not isinstance(observed, (int, float))
        or not 0 < observed <= 600
        or not math.isfinite(observed)
    ):
        return jsonify(error="observed_minutes must be a number greater than 0 and at most 600"), 400
    source_type = body.get("source_type")
    if source_type not in ("field_drive", "authorized_108_log"):
        return jsonify(error="source_type must be field_drive or authorized_108_log"), 400

    hospitals = current_hospitals()
    capable_indices = {
        index for index, hospital in enumerate(hospitals)
        if all(hospital[cap] for cap in E.CAPS)
    }
    with database() as conn:
        active_bases = [
            row["base_index"] for row in conn.execute(
                "SELECT base_index FROM ambulances WHERE status = 'available'"
            )
        ]
    estimate = E.evaluate(
        G,
        profile,
        base_indices=active_bases,
        hospital_indices=capable_indices,
    )[segment]
    if estimate["response"] >= 1e6 or estimate["transport"] >= 1e6:
        return jsonify(
            error="Cannot capture a comparison without an available ambulance and a capable hospital in the current model."
        ), 409

    created_at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    predicted = round(estimate["total"], 2)
    with database() as conn:
        cursor = conn.execute(
            "INSERT INTO validation_samples "
            "(created_at, km, profile, predicted_minutes, observed_minutes, source_type, username) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                created_at,
                segment,
                profile,
                predicted,
                float(observed),
                source_type,
                session["username"],
            ),
        )
        sample_id = cursor.lastrowid
    return jsonify(
        id=sample_id,
        created_at=created_at,
        km=segment,
        profile=profile,
        predicted_minutes=predicted,
        observed_minutes=float(observed),
        source_type=source_type,
        absolute_error_minutes=round(abs(float(observed) - predicted), 2),
    ), 201


@app.post("/api/incident")
def incident():
    """Create a simulated emergency and dispatch available local resources."""
    body = json_body()
    if body is None:
        return jsonify(error="A JSON object is required"), 400
    try:
        segment = int(body["km"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="km must be an integer route segment"), 400
    if not 0 <= segment < len(G["seg"]) - 1:
        return jsonify(error=f"km must be between 0 and {len(G['seg']) - 2}"), 400
    profile = body.get("profile", "night")
    if profile not in E.SPEED:
        return jsonify(error="profile must be day, night, or monsoon"), 400

    hospitals = current_hospitals()
    capable = [
        index for index, hospital in enumerate(hospitals)
        if all(hospital[cap] for cap in E.CAPS)
    ]
    speed_factor = E.SPEED[profile]
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        ambulances = conn.execute(
            "SELECT id, name, base_index FROM ambulances "
            "WHERE status = 'available' ORDER BY base_index"
        ).fetchall()
        ambulance = min(
            ambulances,
            key=lambda item: G["amb"][segment][item["base_index"]],
            default=None,
        )
        hospital_index = min(
            capable, key=lambda index: G["hosp"][segment][index], default=None
        )
        if hospital_index is None:
            ambulance = None
        response = (
            round(G["amb"][segment][ambulance["base_index"]] * speed_factor, 1)
            if ambulance else None
        )
        transport = (
            round(G["hosp"][segment][hospital_index] * speed_factor, 1)
            if hospital_index is not None else None
        )
        total = round(5 + response + 12 + transport, 1) if (
            response is not None and transport is not None
        ) else None
        created_at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        status = "dispatched" if ambulance and hospital_index is not None else "unassigned"
        record = {
            "km": segment,
            "profile": profile,
            "time": created_at,
            "status": status,
            "ambulance_id": ambulance["id"] if ambulance else None,
            "ambulance": ambulance["name"] if ambulance else None,
            "hospital": hospitals[hospital_index]["name"] if hospital_index is not None else None,
            "response": response,
            "transport": transport,
            "total": total,
        }
        cursor = conn.execute(
            "INSERT INTO incidents (created_at, km, profile, status, ambulance_id, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (created_at, segment, profile, status, record["ambulance_id"], json.dumps(record)),
        )
        record["id"] = cursor.lastrowid
        if ambulance and hospital_index is not None:
            conn.execute(
                "UPDATE ambulances SET status = 'busy' WHERE id = ?",
                (ambulance["id"],),
            )
        conn.execute(
            "UPDATE incidents SET payload = ? WHERE id = ?",
            (json.dumps(record), record["id"]),
        )
    notifications = send_push_notifications(
        {
            "title": "New simulated incident",
            "body": f"Highway incident at km {segment}: {record['status']}.",
            "url": "/",
            "tag": f"atlas-incident-{record['id']}",
        }
    )
    record["notifications"] = notifications
    with database() as conn:
        conn.execute(
            "UPDATE incidents SET payload = ? WHERE id = ?",
            (json.dumps(record), record["id"]),
        )
    return jsonify(record), 201


@app.get("/api/incidents")
def incidents():
    with database() as conn:
        records = []
        for row in conn.execute("SELECT payload FROM incidents ORDER BY id DESC LIMIT 100"):
            records.append(json.loads(row["payload"]))
    return jsonify(incidents=records)


@app.patch("/api/incidents/<int:incident_id>")
def update_incident(incident_id):
    body = json_body()
    if body is None or body.get("status") not in ("resolved", "cancelled"):
        return jsonify(error="status must be resolved or cancelled"), 400
    with database() as conn:
        row = conn.execute(
            "SELECT status, ambulance_id, payload FROM incidents WHERE id = ?",
            (incident_id,),
        ).fetchone()
        if row is None:
            return jsonify(error="Incident not found"), 404
        if row["status"] not in ("dispatched", "unassigned"):
            return jsonify(error="Incident is already closed"), 409
        record = json.loads(row["payload"])
        record["status"] = body["status"]
        conn.execute(
            "UPDATE incidents SET status = ?, payload = ? WHERE id = ?",
            (body["status"], json.dumps(record), incident_id),
        )
        if row["ambulance_id"]:
            conn.execute(
                "UPDATE ambulances SET status = 'available' "
                "WHERE id = ? AND status = 'busy'",
                (row["ambulance_id"],),
            )
    return jsonify(record)


@app.get("/api/ambulances")
def ambulances():
    with database() as conn:
        records = [
            dict(row) for row in conn.execute(
                "SELECT id, name, base_index, status FROM ambulances ORDER BY base_index"
            )
        ]
    return jsonify(ambulances=records)


@app.patch("/api/ambulances/<ambulance_id>")
def update_ambulance(ambulance_id):
    body = json_body()
    if body is None or body.get("status") not in ("available", "offline"):
        return jsonify(error="status must be available or offline"), 400
    with database() as conn:
        result = conn.execute(
            "UPDATE ambulances SET status = ? WHERE id = ? AND status != 'busy'",
            (body["status"], ambulance_id),
        )
        if result.rowcount == 0:
            found = conn.execute(
                "SELECT 1 FROM ambulances WHERE id = ?", (ambulance_id,)
            ).fetchone()
            if not found:
                return jsonify(error="Ambulance not found"), 404
            return jsonify(error="A dispatched ambulance cannot be changed"), 409
        row = conn.execute(
            "SELECT id, name, base_index, status FROM ambulances WHERE id = ?",
            (ambulance_id,),
        ).fetchone()
    return jsonify(dict(row))


@app.get("/api/hospitals")
def hospitals():
    return jsonify(hospitals=current_hospitals(), capabilities=list(E.HOSPITAL_FLAGS))


@app.patch("/api/hospitals/<hospital_id>")
def update_hospital(hospital_id):
    body = json_body()
    if body is None or not body or any(
        cap not in E.HOSPITAL_FLAGS or not isinstance(value, bool)
        for cap, value in body.items()
    ):
        return jsonify(error=f"Provide boolean hospital fields from: {', '.join(E.HOSPITAL_FLAGS)}"), 400
    with database() as conn:
        row = conn.execute(
            "SELECT capabilities FROM hospitals WHERE id = ?", (hospital_id,)
        ).fetchone()
        if row is None:
            return jsonify(error="Hospital not found"), 404
        capabilities = json.loads(row["capabilities"])
        capabilities.update(body)
        conn.execute(
            "UPDATE hospitals SET capabilities = ? WHERE id = ?",
            (json.dumps(capabilities), hospital_id),
        )
    return jsonify(id=hospital_id, capabilities=capabilities)


if __name__ == "__main__":
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")))
