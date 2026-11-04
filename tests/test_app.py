import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import create_app


class ParkingAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "parking-test.sqlite3"),
                "ADMIN_PASSWORD": "test-admin-password",
                "SECRET_KEY": "test-secret-key",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def book(self, slot_id=1, name="Taylor Driver", registration="AB12 CDE"):
        return self.client.post(
            "/api/bookings",
            json={
                "slot_id": slot_id,
                "driver_name": name,
                "vehicle_registration": registration,
            },
        )

    def login_admin(self, client=None):
        client = client or self.client
        return client.post("/api/admin/login", json={"password": "test-admin-password"})

    def test_seed_slots_and_health(self):
        self.assertEqual(self.client.get("/api/health").json, {"status": "healthy"})
        response = self.client.get("/api/slots")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["slots"]), 8)
        self.assertTrue(all(slot["available"] for slot in response.json["slots"]))

    def test_database_url_configuration(self):
        database_path = Path(self.temp_dir.name) / "url-configured.sqlite3"
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
            }
        )
        with app.test_client() as client:
            self.assertEqual(client.get("/api/health").status_code, 200)
            self.assertEqual(len(client.get("/api/slots").json["slots"]), 8)
        app.extensions["database_engine"].dispose()

    def test_hosted_configuration_requires_database_and_admin_secret(self):
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
            create_app({"TESTING": True, "REQUIRE_DATABASE_URL": True})
        with self.assertRaisesRegex(RuntimeError, "ADMIN_PASSWORD"):
            create_app(
                {
                    "TESTING": True,
                    "DATABASE_URL": "sqlite:///:memory:",
                    "REQUIRE_ADMIN_PASSWORD": True,
                }
            )

    def test_public_availability_does_not_expose_driver_details(self):
        self.assertEqual(self.book().status_code, 201)
        active_booking = self.client.get("/api/slots").json["slots"][0]["active_booking"]
        self.assertNotIn("driver_name", active_booking)
        self.assertNotIn("vehicle_registration", active_booking)

    def test_admin_routes_require_login(self):
        self.assertEqual(self.client.get("/api/bookings").status_code, 401)
        self.assertEqual(
            self.client.post("/api/slots", json={"label": "C-01"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/admin/login", json={"password": "wrong"}).status_code,
            401,
        )
        self.assertEqual(self.login_admin().status_code, 200)
        self.assertEqual(self.client.get("/api/bookings").status_code, 200)
        self.assertEqual(self.client.post("/api/admin/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/bookings").status_code, 401)

    def test_driver_page_and_not_found_error(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Available spaces", page.data)
        missing = self.client.get("/api/not-a-route")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json["error"]["code"], "NOT_FOUND")

    def test_booking_persists_and_cancellation_releases_slot(self):
        response = self.book()
        self.assertEqual(response.status_code, 201)
        booking = response.json["booking"]
        self.assertTrue(booking["cancellation_reference"])
        self.assertEqual(booking["vehicle_registration"], "AB12 CDE")
        self.assertFalse(self.client.get("/api/slots").json["slots"][0]["available"])
        self.login_admin()
        self.assertEqual(len(self.client.get("/api/bookings").json["bookings"]), 1)
        restarted = create_app(
            {
                "TESTING": True,
                "DATABASE": self.app.config["DATABASE"],
                "ADMIN_PASSWORD": "test-admin-password",
                "SECRET_KEY": "test-secret-key",
            }
        )
        with restarted.test_client() as client:
            self.login_admin(client)
            self.assertEqual(len(client.get("/api/bookings").json["bookings"]), 1)
        restarted.extensions["database_engine"].dispose()

        cancelled = self.client.delete(
            f"/api/bookings/{booking['cancellation_reference']}"
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertTrue(self.client.get("/api/slots").json["slots"][0]["available"])
        self.assertEqual(
            self.client.get("/api/bookings").json["bookings"][0]["status"], "cancelled"
        )

    def test_invalid_booking_and_unknown_cancel_have_clear_errors(self):
        invalid = self.client.post(
            "/api/bookings",
            json={"slot_id": 1, "driver_name": "", "vehicle_registration": "??"},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json["error"]["code"], "VALIDATION_ERROR")
        self.assertIn("details", invalid.json["error"])

        missing = self.client.delete("/api/bookings/no-such-reference")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json["error"]["code"], "BOOKING_NOT_FOUND")

    def test_admin_can_cancel_booking_using_admin_reservation_record(self):
        self.assertEqual(self.book().status_code, 201)
        self.login_admin()
        booking = self.client.get("/api/bookings").json["bookings"][0]
        self.assertTrue(booking["cancellation_reference"])

        cancelled = self.client.delete(
            f"/api/bookings/{booking['cancellation_reference']}"
        )

        self.assertEqual(cancelled.status_code, 200)
        self.assertTrue(self.client.get("/api/slots").json["slots"][0]["available"])
        self.assertEqual(
            self.client.get("/api/bookings").json["bookings"][0]["status"],
            "cancelled",
        )

    def test_duplicate_booking_is_rejected(self):
        self.assertEqual(self.book().status_code, 201)
        conflict = self.book(name="Another Driver", registration="CD34 EFG")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["error"]["code"], "SLOT_UNAVAILABLE")

    def test_concurrent_requests_cannot_double_book(self):
        def reserve(index):
            with self.app.test_client() as client:
                return client.post(
                    "/api/bookings",
                    json={
                        "slot_id": 1,
                        "driver_name": f"Driver {index}",
                        "vehicle_registration": f"XY{index:02} ZZZ",
                    },
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(reserve, (1, 2)))
        self.assertCountEqual(statuses, [201, 409])
        self.login_admin()
        active = [
            booking
            for booking in self.client.get("/api/bookings").json["bookings"]
            if booking["status"] == "active"
        ]
        self.assertEqual(len(active), 1)

    def test_admin_can_add_update_and_disable_slot(self):
        self.login_admin()
        created = self.client.post("/api/slots", json={"label": "C-01"})
        self.assertEqual(created.status_code, 201)
        slot_id = created.json["slot"]["id"]
        self.assertEqual(
            self.client.patch(f"/api/slots/{slot_id}", json={"label": "C-02"}).json[
                "slot"
            ]["label"],
            "C-02",
        )
        disabled = self.client.patch(
            f"/api/slots/{slot_id}", json={"enabled": False}
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.json["slot"]["available"])
        unavailable = self.client.post(
            "/api/bookings",
            json={
                "slot_id": slot_id,
                "driver_name": "Taylor Driver",
                "vehicle_registration": "AB12 CDE",
            },
        )
        self.assertEqual(unavailable.status_code, 409)

    def test_cannot_enable_slot_with_active_booking(self):
        self.login_admin()
        slot = self.client.post("/api/slots", json={"label": "C-10"}).json["slot"]
        booked = self.client.post(
            "/api/bookings",
            json={
                "slot_id": slot["id"],
                "driver_name": "Taylor Driver",
                "vehicle_registration": "AB12 CDE",
            },
        )
        self.assertEqual(booked.status_code, 201)
        self.client.patch(f"/api/slots/{slot['id']}", json={"enabled": False})
        response = self.client.patch(
            f"/api/slots/{slot['id']}", json={"enabled": True}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["error"]["code"], "ACTIVE_BOOKING")


if __name__ == "__main__":
    unittest.main()
