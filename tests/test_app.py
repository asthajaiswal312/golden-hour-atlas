import atexit
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from requests import ConnectionError

os.environ["OSRM_URL"] = "http://127.0.0.1:1"
TEST_STARTUP_DIR = tempfile.TemporaryDirectory()
os.environ["ATLAS_DB"] = os.path.join(TEST_STARTUP_DIR.name, "startup.sqlite3")
atexit.register(TEST_STARTUP_DIR.cleanup)

import app as server


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.db_dir = tempfile.TemporaryDirectory()
        server.DB_PATH = os.path.join(self.db_dir.name, "test.sqlite3")
        server.init_database()
        self.client = server.app.test_client()
        with server.database() as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (
                    "tester",
                    server.generate_password_hash("test-password-123"),
                    "test",
                ),
            )
        self.client.get("/login")
        csrf = self.client.get("/api/auth").get_json()["csrf_token"]
        login = self.client.post(
            "/login",
            data={
                "username": "tester",
                "password": "test-password-123",
                "csrf_token": csrf,
            },
        )
        self.assertEqual(login.status_code, 302)
        self.client.environ_base["HTTP_X_CSRF_TOKEN"] = (
            self.client.get("/api/auth").get_json()["csrf_token"]
        )

    def tearDown(self):
        self.db_dir.cleanup()

    def test_incident_dispatch_and_resolution_return_ambulance(self):
        with patch.dict(os.environ, {
            "VAPID_PUBLIC_KEY": "",
            "VAPID_PRIVATE_KEY": "",
            "VAPID_SUBJECT": "",
        }):
            response = self.client.post(
                "/api/incident", json={"km": 0, "profile": "night"}
            )
        self.assertEqual(response.status_code, 201)
        incident = response.get_json()
        self.assertEqual(incident["status"], "dispatched")
        self.assertIsNotNone(incident["ambulance_id"])
        self.assertEqual(incident["notifications"]["status"], "not_configured")

        ambulances = self.client.get("/api/ambulances").get_json()["ambulances"]
        assigned = next(a for a in ambulances if a["id"] == incident["ambulance_id"])
        self.assertEqual(assigned["status"], "busy")

        resolved = self.client.patch(
            f"/api/incidents/{incident['id']}", json={"status": "resolved"}
        )
        self.assertEqual(resolved.status_code, 200)
        ambulances = self.client.get("/api/ambulances").get_json()["ambulances"]
        assigned = next(a for a in ambulances if a["id"] == incident["ambulance_id"])
        self.assertEqual(assigned["status"], "available")

    def test_incident_rejects_invalid_segment(self):
        response = self.client.post("/api/incident", json={"km": -1})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.get_json())

    def test_dashboard_and_api_require_login(self):
        client = server.app.test_client()
        self.assertEqual(client.get("/").status_code, 302)
        self.assertEqual(client.get("/api/atlas").status_code, 401)
        self.assertEqual(client.get("/api/health").status_code, 200)

    def test_service_worker_is_available_without_login(self):
        with server.app.test_client().get("/service-worker.js") as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("javascript", response.content_type)
            self.assertEqual(response.headers["Cache-Control"], "no-cache")

    def test_state_changes_require_csrf_token(self):
        token = self.client.environ_base.pop("HTTP_X_CSRF_TOKEN")
        response = self.client.patch("/api/hospitals/H1", json={"ct": False})
        self.assertEqual(response.status_code, 400)
        self.client.environ_base["HTTP_X_CSRF_TOKEN"] = token

    def test_push_subscription_is_saved_only_for_valid_push_endpoints(self):
        subscription = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/test-token",
            "keys": {"p256dh": "cDI1Ng", "auth": "YXV0aA"},
        }
        response = self.client.post(
            "/api/push/subscribe", json={"subscription": subscription}
        )
        self.assertEqual(response.status_code, 200)
        with server.database() as conn:
            saved = conn.execute(
                "SELECT username FROM push_subscriptions WHERE endpoint = ?",
                (subscription["endpoint"],),
            ).fetchone()
        self.assertEqual(saved["username"], "tester")

        invalid = dict(subscription, endpoint="http://127.0.0.1/internal")
        response = self.client.post(
            "/api/push/subscribe", json={"subscription": invalid}
        )
        self.assertEqual(response.status_code, 400)

    def test_push_test_reports_unconfigured_provider(self):
        with patch.dict(os.environ, {
            "VAPID_PUBLIC_KEY": "",
            "VAPID_PRIVATE_KEY": "",
            "VAPID_SUBJECT": "",
        }):
            response = self.client.post("/api/push/test")
        self.assertEqual(response.status_code, 503)
        self.assertIn("not configured", response.get_json()["error"])

    def test_push_test_reports_invalid_vapid_configuration(self):
        settings = {
            "VAPID_PUBLIC_KEY": "public",
            "VAPID_PRIVATE_KEY": os.path.join(self.db_dir.name, "missing.pem"),
            "VAPID_SUBJECT": "mailto:test@example.com",
        }
        with patch.dict(os.environ, settings):
            response = self.client.post("/api/push/test")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.get_json()["notifications"]["status"], "configuration_error"
        )

    def test_push_sender_reports_success_without_contacting_push_service(self):
        subscription = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/test-token",
            "keys": {"p256dh": "cDI1Ng", "auth": "YXV0aA"},
        }
        with server.database() as conn:
            conn.execute(
                "INSERT INTO push_subscriptions (endpoint, username, subscription) "
                "VALUES (?, ?, ?)",
                (
                    subscription["endpoint"],
                    "tester",
                    json.dumps(subscription),
                ),
            )
        with tempfile.NamedTemporaryFile() as key_file:
            settings = {
                "VAPID_PUBLIC_KEY": "public",
                "VAPID_PRIVATE_KEY": key_file.name,
                "VAPID_SUBJECT": "mailto:test@example.com",
            }
            with patch.dict(os.environ, settings):
                with patch("pywebpush.webpush") as sender:
                    result = server.send_push_notifications(
                        {"title": "test"}, username="tester"
                    )
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["sent"], 1)
        sender.assert_called_once()

    def test_push_sender_removes_expired_subscription(self):
        subscription = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/expired-token",
            "keys": {"p256dh": "cDI1Ng", "auth": "YXV0aA"},
        }
        with server.database() as conn:
            conn.execute(
                "INSERT INTO push_subscriptions (endpoint, username, subscription) "
                "VALUES (?, ?, ?)",
                (
                    subscription["endpoint"],
                    "tester",
                    json.dumps(subscription),
                ),
            )
        from pywebpush import WebPushException

        expired = WebPushException(
            "expired", response=SimpleNamespace(status_code=410)
        )
        with tempfile.NamedTemporaryFile() as key_file:
            settings = {
                "VAPID_PUBLIC_KEY": "public",
                "VAPID_PRIVATE_KEY": key_file.name,
                "VAPID_SUBJECT": "mailto:test@example.com",
            }
            with patch.dict(os.environ, settings):
                with patch("pywebpush.webpush", side_effect=expired):
                    result = server.send_push_notifications(
                        {"title": "test"}, username="tester"
                    )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["errors"], [410])
        with server.database() as conn:
            remaining = conn.execute(
                "SELECT 1 FROM push_subscriptions WHERE endpoint = ?",
                (subscription["endpoint"],),
            ).fetchone()
        self.assertIsNone(remaining)

    def test_push_sender_reports_network_failures(self):
        subscription = {
            "endpoint": "https://fcm.googleapis.com/fcm/send/offline-token",
            "keys": {"p256dh": "cDI1Ng", "auth": "YXV0aA"},
        }
        with server.database() as conn:
            conn.execute(
                "INSERT INTO push_subscriptions (endpoint, username, subscription) "
                "VALUES (?, ?, ?)",
                (
                    subscription["endpoint"],
                    "tester",
                    json.dumps(subscription),
                ),
            )
        with tempfile.NamedTemporaryFile() as key_file:
            settings = {
                "VAPID_PUBLIC_KEY": "public",
                "VAPID_PRIVATE_KEY": key_file.name,
                "VAPID_SUBJECT": "mailto:test@example.com",
            }
            with patch.dict(os.environ, settings):
                with patch("pywebpush.webpush", side_effect=ConnectionError):
                    result = server.send_push_notifications(
                        {"title": "test"}, username="tester"
                    )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["errors"], ["network_error"])

    def test_hospital_capability_is_persisted(self):
        response = self.client.patch("/api/hospitals/H1", json={"ct": False})
        self.assertEqual(response.status_code, 200)
        hospital = next(
            h for h in self.client.get("/api/hospitals").get_json()["hospitals"]
            if h["id"] == "H1"
        )
        self.assertFalse(hospital["ct"])

    def test_incident_without_available_ambulance_is_recorded_unassigned(self):
        for ambulance in self.client.get("/api/ambulances").get_json()["ambulances"]:
            self.client.patch(
                f"/api/ambulances/{ambulance['id']}", json={"status": "offline"}
            )
        response = self.client.post("/api/incident", json={"km": 0})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["status"], "unassigned")
        self.assertIsNone(response.get_json()["ambulance_id"])

    def test_incident_without_capable_hospital_does_not_assign_ambulance(self):
        for hospital in self.client.get("/api/hospitals").get_json()["hospitals"]:
            self.client.patch(
                f"/api/hospitals/{hospital['id']}",
                json={cap: False for cap in server.E.CAPS},
            )
        response = self.client.post("/api/incident", json={"km": 0})
        incident = response.get_json()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(incident["status"], "unassigned")
        self.assertIsNone(incident["hospital"])
        self.assertIsNone(incident["ambulance_id"])
        self.assertIsNone(incident["ambulance"])
        self.assertTrue(all(
            a["status"] == "available"
            for a in self.client.get("/api/ambulances").get_json()["ambulances"]
        ))
        self.client.patch(
            "/api/hospitals/H1",
            json={cap: True for cap in server.E.CAPS},
        )
        dispatched = self.client.post("/api/incident", json={"km": 0}).get_json()
        self.assertEqual(dispatched["status"], "dispatched")
        closed = self.client.patch(
            f"/api/incidents/{incident['id']}", json={"status": "resolved"}
        )
        self.assertEqual(closed.status_code, 200)
        ambulance = next(
            a for a in self.client.get("/api/ambulances").get_json()["ambulances"]
            if a["id"] == dispatched["ambulance_id"]
        )
        self.assertEqual(ambulance["status"], "busy")

    def test_hospital_hours_and_scheme_flags_are_persisted_separately(self):
        response = self.client.patch(
            "/api/hospitals/H1",
            json={"cashless_scheme_designated": False},
        )
        self.assertEqual(response.status_code, 200)
        hospital_id = next(
            index for index, item in enumerate(server.E.D["hospitals"])
            if item["id"] == "H1"
        )
        hospitals = self.client.get("/api/hospitals").get_json()["hospitals"]
        self.assertIn(hospital_id, server.E.capable(hospitals))
        response = self.client.patch("/api/hospitals/H1", json={"open_24x7": False})
        self.assertEqual(response.status_code, 200)
        hospitals = self.client.get("/api/hospitals").get_json()["hospitals"]
        hospital = next(h for h in hospitals if h["id"] == "H1")
        self.assertFalse(hospital["open_24x7"])
        self.assertFalse(hospital["cashless_scheme_designated"])
        self.assertNotIn(hospital_id, server.E.capable(hospitals))

    def test_validation_samples_store_prediction_and_report_error_by_profile(self):
        empty = self.client.get("/api/validation").get_json()
        self.assertEqual(empty["sample_count"], 0)
        response = self.client.post(
            "/api/validation",
            json={
                "km": 0,
                "profile": "night",
                "observed_minutes": 70.0,
                "source_type": "field_drive",
            },
        )
        self.assertEqual(response.status_code, 201)
        sample = response.get_json()
        self.assertGreater(sample["predicted_minutes"], 0)
        self.assertEqual(
            sample["absolute_error_minutes"],
            round(abs(70.0 - sample["predicted_minutes"]), 2),
        )
        summary = self.client.get("/api/validation").get_json()
        self.assertEqual(summary["sample_count"], 1)
        self.assertEqual(summary["by_profile"][0]["profile"], "night")
        self.assertEqual(summary["by_profile"][0]["sample_count"], 1)

    def test_validation_rejects_nonfinite_times_and_unapproved_sources(self):
        bad_time = self.client.post(
            "/api/validation",
            json={
                "km": 0,
                "profile": "day",
                "observed_minutes": float("nan"),
                "source_type": "field_drive",
            },
        )
        self.assertEqual(bad_time.status_code, 400)
        bad_source = self.client.post(
            "/api/validation",
            json={
                "km": 0,
                "profile": "day",
                "observed_minutes": 20,
                "source_type": "unverified",
            },
        )
        self.assertEqual(bad_source.status_code, 400)

    def test_validation_requires_available_model_resources(self):
        for hospital in self.client.get("/api/hospitals").get_json()["hospitals"]:
            self.client.patch(
                f"/api/hospitals/{hospital['id']}",
                json={cap: False for cap in server.E.CAPS},
            )
        response = self.client.post(
            "/api/validation",
            json={
                "km": 0,
                "profile": "day",
                "observed_minutes": 30,
                "source_type": "field_drive",
            },
        )
        self.assertEqual(response.status_code, 409)

    def test_atlas_returns_complete_dashboard_metadata_and_layers(self):
        with patch.object(server.E, "optimise", return_value=([], [], "test")):
            response = self.client.get("/api/atlas?nb=0&nu=0")
        self.assertEqual(response.status_code, 200)
        atlas = response.get_json()
        self.assertIsInstance(atlas["provenance"]["summary"], str)
        self.assertTrue(atlas["provenance"]["summary"])
        self.assertEqual(atlas["geojson"]["type"], "FeatureCollection")
        self.assertTrue(atlas["geojson"]["features"])
        self.assertEqual(atlas["helper_zones"]["type"], "FeatureCollection")
        self.assertIsInstance(atlas["before"], (float, int))
        self.assertIsInstance(atlas["after"], (float, int))
        self.assertIn("sites", atlas)
        self.assertIn("upgrades", atlas)

    def test_atlas_reports_no_coverage_when_no_ambulances_are_available(self):
        for ambulance in self.client.get("/api/ambulances").get_json()["ambulances"]:
            self.client.patch(
                f"/api/ambulances/{ambulance['id']}", json={"status": "offline"}
            )
        response = self.client.get("/api/atlas?nb=0&nu=0")
        self.assertEqual(response.status_code, 200)
        atlas = response.get_json()
        self.assertEqual(atlas["before"], 0)
        self.assertEqual(atlas["provenance"]["status"], "illustrative_unverified")
        self.assertTrue(atlas["provenance"]["summary"])
        self.assertEqual(atlas["helper_zones"]["type"], "FeatureCollection")
        self.assertTrue(all(
            feature["properties"]["total"] is None
            for feature in atlas["geojson"]["features"]
        ))


if __name__ == "__main__":
    unittest.main()
