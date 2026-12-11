import csv
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import app as parkease


class LocationBookingTests(unittest.TestCase):
    def setUp(self):
        self.original_db_path = parkease.DB_PATH
        self.temp_dir = tempfile.TemporaryDirectory()
        parkease.DB_PATH = os.path.join(self.temp_dir.name, "test.db")
        parkease.init_db()
        parkease.app.config.update(TESTING=True)
        self.client = parkease.app.test_client()

    def tearDown(self):
        parkease.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def create_user(self):
        response = self.client.post("/api/register", json={
            "name": "Test User",
            "address": "Test address",
            "vehicle": "TN01AA1234",
            "type": "Car",
            "phone": "9876543210",
            "password": "testpass123",
        })
        self.assertEqual(response.status_code, 200)
        response = self.client.post("/api/login", json={
            "phone": "9876543210",
            "password": "testpass123",
        })
        self.assertEqual(response.status_code, 200)

    def booking_payload(self, place):
        start = datetime.now().astimezone() + timedelta(days=1)
        return {
            "place": place,
            "slot": "C1",
            "vehicle": "TN01AA1234",
            "date": start.strftime("%Y-%m-%d"),
            "time": start.strftime("%H:%M"),
            "duration": 60,
        }

    def test_places_endpoint_returns_location_catalog(self):
        response = self.client.get("/api/places")
        self.assertEqual(response.status_code, 200)
        places = response.get_json()["places"]
        self.assertEqual(len(places), 11)
        self.assertEqual(places[0]["car_slots"], 70)
        self.assertEqual(places[0]["bike_slots"], 80)
        self.assertEqual(places[0]["id"], "M1")
        self.assertTrue(places[0]["is_open"])
        self.assertIsNone(places[0]["opening_time"])
        self.assertIsNone(places[0]["closing_time"])

    def test_admin_controls_place_status_and_closed_locations_reject_bookings(self):
        self.create_user()
        admin = parkease.app.test_client()
        self.assertEqual(admin.get("/api/admin/places").status_code, 401)
        self.assertEqual(
            admin.post("/api/admin/login", json={
                "username": "admin",
                "password": "ParkEase@123",
            }).status_code,
            200,
        )

        updated = admin.put("/api/admin/places/M1", json={
            "is_open": False,
            "opening_time": "09:00",
            "closing_time": "21:30",
        })
        self.assertEqual(updated.status_code, 200)
        self.assertFalse(updated.get_json()["place"]["is_open"])
        self.assertEqual(updated.get_json()["place"]["opening_time"], "09:00")
        self.assertEqual(updated.get_json()["place"]["closing_time"], "21:30")

        public_place = next(
            place for place in self.client.get("/api/places").get_json()["places"]
            if place["id"] == "M1"
        )
        self.assertFalse(public_place["is_open"])
        self.assertEqual(public_place["opening_time"], "09:00")
        self.assertEqual(public_place["closing_time"], "21:30")
        self.assertEqual(
            self.client.post(
                "/api/bookings", json=self.booking_payload("M1")
            ).status_code,
            409,
        )

        invalid_hours = admin.put("/api/admin/places/M1", json={
            "is_open": True,
            "opening_time": "09:00",
            "closing_time": "",
        })
        self.assertEqual(invalid_hours.status_code, 400)
        self.assertEqual(
            admin.put("/api/admin/places/M1", json={
                "is_open": True,
                "opening_time": "25:00",
                "closing_time": "21:30",
            }).status_code,
            400,
        )

        self.assertEqual(
            admin.put("/api/admin/places/M1", json={
                "is_open": True,
                "opening_time": "09:00",
                "closing_time": "21:30",
            }).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/bookings", json=self.booking_payload("M1")
            ).status_code,
            201,
        )

    def test_static_routes_only_expose_public_frontend_files(self):
        for path in ("/index.html", "/dashboard.html", "/style.css", "/api.js"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                response.close()

        for path in (
            "/.env", "/.gitignore", "/README_BACKEND.txt", "/app.py",
            "/parkease.db", "/requirements.txt", "/parking%20slot/app.py",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404)
                response.close()

    def test_bookings_are_isolated_per_place_and_prevent_overlaps(self):
        self.create_user()
        payload = self.booking_payload("M1")
        self.assertEqual(self.client.post("/api/bookings", json=payload).status_code, 201)

        other_place = {**payload, "place": "M2"}
        self.assertEqual(self.client.post("/api/bookings", json=other_place).status_code, 201)
        self.assertEqual(self.client.post("/api/bookings", json=payload).status_code, 409)

        response = self.client.get("/api/slots?place=M1")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["place"]["id"], "M1")
        self.assertEqual([booking["place_id"] for booking in data["bookings"]], ["M1"])

    def test_availability_endpoint_reports_live_capacity(self):
        self.create_user()
        payload = self.booking_payload("M1")
        booking_response = self.client.post("/api/bookings", json=payload)
        self.assertEqual(booking_response.status_code, 201)

        response = self.client.get("/api/availability")
        self.assertEqual(response.status_code, 200)
        availability = response.get_json()["availability"]
        m1 = next(place for place in availability if place["id"] == "M1")
        self.assertEqual(m1["total_slots"], 150)
        self.assertEqual(m1["occupied_slots"], 1)
        self.assertEqual(m1["available_slots"], 149)

    def test_booking_rejects_malformed_dates_times_and_non_integer_durations(self):
        self.create_user()
        payload = self.booking_payload("M1")
        invalid_payloads = (
            {**payload, "date": "2026-2-3"},
            {**payload, "date": "2026-02-30"},
            {**payload, "time": "9:30"},
            {**payload, "time": "24:00"},
            {**payload, "duration": 60.5},
            {**payload, "duration": True},
        )

        for invalid in invalid_payloads:
            with self.subTest(payload=invalid):
                response = self.client.post("/api/bookings", json=invalid)
                self.assertEqual(response.status_code, 400)

        self.assertEqual(
            self.client.post(
                "/api/bookings", json={**payload, "duration": 0}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/bookings", json={**payload, "duration": 1441}
            ).status_code,
            400,
        )

    def test_overdue_active_booking_keeps_slot_locked_until_admin_checkout(self):
        self.create_user()
        payload = self.booking_payload("M1")
        created = self.client.post("/api/bookings", json=payload)
        self.assertEqual(created.status_code, 201)
        booking_id = created.get_json()["booking"]["id"]

        now = datetime.now(timezone.utc)
        with parkease.db() as connection:
            connection.execute(
                "UPDATE bookings SET start_time=?, end_time=? WHERE id=?",
                (
                    (now - timedelta(hours=3)).isoformat(),
                    (now - timedelta(hours=1)).isoformat(),
                    booking_id,
                ),
            )

        next_booking = {
            **payload,
            "date": (datetime.now().astimezone() + timedelta(days=2)).strftime("%Y-%m-%d"),
            "time": (datetime.now().astimezone() + timedelta(hours=2)).strftime("%H:%M"),
        }
        self.assertEqual(self.client.post("/api/bookings", json=next_booking).status_code, 409)

        self.assertEqual(
            self.client.post(
                "/api/admin/login",
                json={"username": "admin", "password": "ParkEase@123"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/api/admin/bookings/{booking_id}/checkout").status_code,
            200,
        )
        self.assertEqual(self.client.post("/api/admin/logout").status_code, 200)
        self.assertEqual(self.client.post("/api/login", json={
            "phone": "9876543210",
            "password": "testpass123",
        }).status_code, 200)
        self.assertEqual(self.client.post("/api/bookings", json=next_booking).status_code, 201)

    def test_concurrent_overlapping_bookings_only_create_one_reservation(self):
        self.create_user()
        second_client = parkease.app.test_client()
        registration = second_client.post("/api/register", json={
            "name": "Second User",
            "address": "Second address",
            "vehicle": "TN02BB5678",
            "type": "Car",
            "phone": "9876543211",
            "password": "testpass123",
        })
        self.assertEqual(registration.status_code, 200)
        login = second_client.post("/api/login", json={
            "phone": "9876543211",
            "password": "testpass123",
        })
        self.assertEqual(login.status_code, 200)

        barrier = threading.Barrier(2)
        payload = self.booking_payload("M1")

        def submit_booking(client):
            barrier.wait(timeout=5)
            return client.post("/api/bookings", json=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit_booking, (self.client, second_client)))

        self.assertEqual(sorted(results), [201, 409])
        connection = sqlite3.connect(parkease.DB_PATH)
        try:
            active_count = connection.execute(
                "SELECT COUNT(*) FROM bookings WHERE place_id='M1' AND slot='C1' AND status='Active'"
            ).fetchone()[0]
            notification_count = connection.execute(
                "SELECT COUNT(*) FROM sms_history"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(active_count, 1)
        self.assertEqual(notification_count, 1)

    def test_production_startup_rejects_demo_or_missing_credentials(self):
        environment = os.environ.copy()
        for key in (
            "PARKEASE_SECRET_KEY",
            "PARKEASE_ADMIN_USERNAME",
            "PARKEASE_ADMIN_PASSWORD",
        ):
            environment.pop(key, None)
        environment["PARKEASE_ENV"] = "production"

        result = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=os.path.dirname(parkease.__file__),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PARKEASE_SECRET_KEY", result.stderr)
        self.assertIn("PARKEASE_ADMIN_USERNAME", result.stderr)
        self.assertIn("PARKEASE_ADMIN_PASSWORD", result.stderr)

        environment.update({
            "PARKEASE_SECRET_KEY": "x" * 48,
            "PARKEASE_ADMIN_USERNAME": "admin",
            "PARKEASE_ADMIN_PASSWORD": "ParkEase@123",
        })
        demo_result = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=os.path.dirname(parkease.__file__),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(demo_result.returncode, 0)
        self.assertIn("PARKEASE_ADMIN_USERNAME", demo_result.stderr)
        self.assertIn("PARKEASE_ADMIN_PASSWORD", demo_result.stderr)

        environment.update({
            "PARKEASE_ADMIN_USERNAME": "private-admin",
            "PARKEASE_ADMIN_PASSWORD": "long-test-only-password",
        })
        configured_result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import app; print(app.app.config['SESSION_COOKIE_SECURE'])",
            ],
            cwd=os.path.dirname(parkease.__file__),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(configured_result.returncode, 0, configured_result.stderr)
        self.assertIn("True", configured_result.stdout)

    def test_vehicle_type_selection_allows_matching_bike_slot_for_car_profile(self):
        self.create_user()
        payload = {
            **self.booking_payload("M1"),
            "slot": "B1",
            "vehicle_type": "Bike",
        }

        response = self.client.post("/api/bookings", json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["booking"]["slot"], "B1")

        invalid_type = {**payload, "vehicle_type": "Car"}
        self.assertEqual(self.client.post("/api/bookings", json=invalid_type).status_code, 400)

    def test_admin_exports_require_auth_and_include_location(self):
        self.create_user()
        booking = self.client.post(
            "/api/bookings", json=self.booking_payload("M1")
        )
        self.assertEqual(booking.status_code, 201)
        self.assertEqual(
            self.client.get("/api/admin/export/bookings.csv").status_code, 401
        )
        self.assertEqual(self.client.post("/api/admin/login", json={
            "username": "admin",
            "password": "ParkEase@123",
        }).status_code, 200)

        response = self.client.get("/api/admin/export/bookings.csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["place_name"], "Phoenix Marketcity")
        self.assertIn("fine_amount", rows[0])
        self.assertIn("checkout_time", rows[0])

        response = self.client.get("/api/admin/export/users.csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(rows[0]["name"], "Test User")
        self.assertEqual(self.client.get("/api/admin/export/unknown.csv").status_code, 404)

    def test_admin_checkout_calculates_late_fine_and_releases_slot(self):
        self.create_user()
        response = self.client.post(
            "/api/bookings", json=self.booking_payload("M1")
        )
        self.assertEqual(response.status_code, 201)
        booking_id = response.get_json()["booking"]["id"]
        admin = parkease.app.test_client()
        self.assertEqual(admin.post("/api/admin/login", json={
            "username": "admin",
            "password": "ParkEase@123",
        }).status_code, 200)
        self.assertEqual(
            admin.post(
                f"/api/admin/bookings/{booking_id}/checkout"
            ).status_code,
            409,
        )

        checked_out = datetime.now(timezone.utc)
        end_time = checked_out - timedelta(minutes=61)
        start_time = end_time - timedelta(hours=1)
        connection = sqlite3.connect(parkease.DB_PATH)
        try:
            connection.execute(
                "UPDATE bookings SET start_time=?, end_time=? WHERE id=?",
                (start_time.isoformat(), end_time.isoformat(), booking_id),
            )
            connection.commit()
        finally:
            connection.close()

        slots = self.client.get("/api/slots?place=M1").get_json()["bookings"]
        self.assertEqual([booking["id"] for booking in slots], [booking_id])
        self.assertEqual(slots[0]["estimated_fine_amount"], 100)
        self.assertEqual(
            self.client.post(
                "/api/bookings", json=self.booking_payload("M1")
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                f"/api/bookings/{booking_id}/cancel"
            ).status_code,
            409,
        )

        checkout = admin.post(
            f"/api/admin/bookings/{booking_id}/checkout"
        )
        self.assertEqual(checkout.status_code, 200)
        booking = checkout.get_json()["booking"]
        self.assertEqual(booking["status"], "Completed")
        self.assertEqual(booking["fine_amount"], 100)
        self.assertIsNotNone(booking["checkout_time"])
        self.assertEqual(
            admin.post(
                f"/api/admin/bookings/{booking_id}/checkout"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/api/slots?place=M1").get_json()["bookings"], []
        )
        self.assertEqual(
            self.client.post(
                "/api/bookings", json=self.booking_payload("M1")
            ).status_code,
            201,
        )

    def test_profile_update_booking_notifications_and_cancellation(self):
        self.create_user()
        profile = self.client.put("/api/profile", json={
            "name": "Updated User",
            "address": "Updated address",
            "vehicle": "TN02BB5678",
            "type": "Car",
            "password": "updatedpass",
        })
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.get_json()["user"]["name"], "Updated User")

        booking = self.client.post(
            "/api/bookings", json=self.booking_payload("C1")
        )
        self.assertEqual(booking.status_code, 201)
        booking_data = booking.get_json()["booking"]
        self.assertEqual(booking_data["place_name"], "Sathyam Cinemas")

        messages = self.client.get("/api/sms").get_json()["messages"]
        self.assertEqual(len(messages), 1)
        self.assertIn("Sathyam Cinemas", messages[0]["message"])

        cancelled = self.client.post(
            f"/api/bookings/{booking_data['id']}/cancel"
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.get_json()["booking"]["status"], "Cancelled")
        self.assertEqual(self.client.delete("/api/sms").status_code, 200)
        self.assertEqual(self.client.get("/api/sms").get_json()["messages"], [])

        self.client.post("/api/logout")
        login = self.client.post("/api/login", json={
            "phone": "9876543210",
            "password": "updatedpass",
        })
        self.assertEqual(login.status_code, 200)

    def test_existing_booking_schema_is_migrated_without_losing_rows(self):
        old_db_path = os.path.join(self.temp_dir.name, "old.db")
        connection = sqlite3.connect(old_db_path)
        with connection:
            connection.execute("""CREATE TABLE bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                slot TEXT NOT NULL,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                vehicle TEXT NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                duration INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Active'
            )""")
            connection.execute("""INSERT INTO bookings(
                user_id,slot,name,phone,vehicle,date,time,duration,start_time,end_time,created_at
            ) VALUES(1,'C1','Old User','9876543210','TN01AA1234',
                '2026-10-21','10:00',60,'2026-10-21T10:00:00+00:00',
                '2026-10-21T11:00:00+00:00','2026-10-20T00:00:00+00:00')""")
        connection.close()

        parkease.DB_PATH = old_db_path
        parkease.init_db()
        connection = sqlite3.connect(old_db_path)
        try:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(bookings)")}
            row = connection.execute("SELECT slot,place_id FROM bookings").fetchone()
        finally:
            connection.close()
        self.assertTrue({
            "place_id", "place_type", "place_name", "place_address",
            "checkout_time", "fine_amount",
        } <= columns)
        self.assertEqual(row, ("C1", None))


if __name__ == "__main__":
    unittest.main()
