import sqlite3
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
        self.driver_identifier = "AB12 CDE"
        self.driver_password = "test-driver-password"
        self.register_driver(
            self.client,
            identifier_type="vehicle",
            identifier=self.driver_identifier,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_driver(
        self,
        client,
        identifier_type="vehicle",
        identifier="AB12 CDE",
        name="Taylor Driver",
        password="test-driver-password",
    ):
        return client.post(
            "/api/driver/register",
            json={
                "driver_name": name,
                "identifier_type": identifier_type,
                "identifier": identifier,
                "password": password,
            },
        )

    def login_driver(self, client=None, identifier_type="vehicle", identifier=None):
        client = client or self.client
        return client.post(
            "/api/driver/login",
            json={
                "identifier_type": identifier_type,
                "identifier": identifier or self.driver_identifier,
                "password": self.driver_password,
            },
        )

    def new_driver_client(self, identifier):
        client = self.app.test_client()
        self.register_driver(client, identifier=identifier)
        return client

    def book(self, slot_id=1, name="Taylor Driver", registration="AB12 CDE", vehicle_type="car", duration_hours=1):
        return self.client.post(
            "/api/bookings",
            json={
                "slot_id": slot_id,
                "vehicle_registration": registration,
                "vehicle_type": vehicle_type,
                "duration_hours": duration_hours,
            },
        )

    def login_admin(self, client=None):
        client = client or self.client
        return client.post("/api/admin/login", json={"password": "test-admin-password"})

    def test_seed_slots_and_health(self):
        self.assertEqual(self.client.get("/api/health").json, {"status": "healthy"})
        response = self.client.get("/api/slots")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["slots"]), 12)
        self.assertEqual(
            sum(slot["vehicle_type"] == "bike" for slot in response.json["slots"]),
            4,
        )
        self.assertEqual(
            sum(slot["vehicle_type"] == "car" for slot in response.json["slots"]),
            8,
        )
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
            self.assertEqual(len(client.get("/api/slots").json["slots"]), 12)
        app.extensions["database_engine"].dispose()

    def test_existing_database_migrates_booking_pricing_without_losing_rows(self):
        database_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        connection = sqlite3.connect(database_path)
        connection.executescript(
            """
            CREATE TABLE parking_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL COLLATE NOCASE UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot_id INTEGER NOT NULL,
                driver_name TEXT NOT NULL,
                vehicle_registration TEXT NOT NULL,
                cancellation_reference TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                cancelled_at TEXT
            );
            CREATE UNIQUE INDEX one_active_booking_per_slot
                ON bookings(slot_id) WHERE status = 'active';
            INSERT INTO parking_slots (id, label, enabled, created_at)
                VALUES (1, 'A-01', 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO bookings
                (id, slot_id, driver_name, vehicle_registration, cancellation_reference, created_at)
                VALUES (1, 1, 'Taylor Driver', 'AB12 CDE', 'legacy-reference', '2026-01-01T00:00:00+00:00');
            """
        )
        connection.commit()
        connection.close()

        app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(database_path),
                "SECRET_KEY": "migration-test-secret",
            }
        )
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        migrated_booking = connection.execute(
            "SELECT vehicle_type, duration_hours, hourly_rate, total_amount "
            "FROM bookings WHERE id = 1"
        ).fetchone()
        connection.close()
        app.extensions["database_engine"].dispose()

        self.assertEqual(dict(migrated_booking), {
            "vehicle_type": "car",
            "duration_hours": 1,
            "hourly_rate": 100,
            "total_amount": 100,
        })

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

    def test_driver_account_supports_vehicle_or_licence_login(self):
        client = self.app.test_client()
        registered = self.register_driver(
            client,
            identifier_type="license",
            identifier="DL-2048-XY",
            password="license-login-password",
        )
        self.assertEqual(registered.status_code, 201)
        self.assertTrue(registered.json["authenticated"])
        client.post("/api/driver/logout")

        logged_in = client.post(
            "/api/driver/login",
            json={
                "identifier_type": "license",
                "identifier": "dl-2048-xy",
                "password": "license-login-password",
            },
        )
        self.assertEqual(logged_in.status_code, 200)
        self.assertTrue(logged_in.json["authenticated"])
        wrong_password = client.post(
            "/api/driver/login",
            json={
                "identifier_type": "license",
                "identifier": "DL-2048-XY",
                "password": "wrong-password",
            },
        )
        self.assertEqual(wrong_password.status_code, 401)

    def test_booking_requires_driver_login(self):
        anonymous = self.app.test_client()
        response = anonymous.post(
            "/api/bookings",
            json={
                "slot_id": 1,
                "vehicle_registration": "AB12 CDE",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
        )
        self.assertEqual(response.status_code, 401)

    def test_hourly_price_and_space_type_are_enforced(self):
        bike_slot_id = next(
            slot["id"]
            for slot in self.client.get("/api/slots").json["slots"]
            if slot["vehicle_type"] == "bike"
        )
        bike = self.book(slot_id=bike_slot_id, vehicle_type="bike", duration_hours=3)
        self.assertEqual(bike.status_code, 201)
        self.assertEqual(bike.json["booking"]["hourly_rate"], 50)
        self.assertEqual(bike.json["booking"]["total_amount"], 150)

        car_on_bike_slot = self.book(
            slot_id=next(
                slot["id"]
                for slot in self.client.get("/api/slots").json["slots"]
                if slot["vehicle_type"] == "bike" and slot["available"]
            ),
            vehicle_type="car",
        )
        self.assertEqual(car_on_bike_slot.status_code, 409)
        self.assertEqual(car_on_bike_slot.json["error"]["code"], "SLOT_TYPE_MISMATCH")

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
            json={
                "slot_id": 1,
                "vehicle_registration": "??",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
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
        conflict = self.book(name="Another Driver", registration="AB12 CDE")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["error"]["code"], "SLOT_UNAVAILABLE")

    def test_concurrent_requests_cannot_double_book(self):
        def reserve(index):
            with self.app.test_client() as client:
                self.login_driver(client)
                return client.post(
                    "/api/bookings",
                    json={
                        "slot_id": 1,
                        "vehicle_registration": "AB12 CDE",
                        "vehicle_type": "car",
                        "duration_hours": 1,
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
        created = self.client.post(
            "/api/slots", json={"label": "C-01", "vehicle_type": "bike"}
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["slot"]["vehicle_type"], "bike")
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
                "vehicle_registration": "AB12 CDE",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
        )
        self.assertEqual(unavailable.status_code, 401)

        driver_client = self.new_driver_client("CD34 EFG")
        unavailable = driver_client.post(
            "/api/bookings",
            json={
                "slot_id": slot_id,
                "vehicle_registration": "CD34 EFG",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
        )
        self.assertEqual(unavailable.status_code, 409)

    def test_cannot_enable_slot_with_active_booking(self):
        self.login_admin()
        slot = self.client.post("/api/slots", json={"label": "C-10"}).json["slot"]
        driver_client = self.new_driver_client("EF56 GHI")
        booked = driver_client.post(
            "/api/bookings",
            json={
                "slot_id": slot["id"],
                "vehicle_registration": "EF56 GHI",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
        )
        self.assertEqual(booked.status_code, 201)
        self.client.patch(f"/api/slots/{slot['id']}", json={"enabled": False})
        response = self.client.patch(
            f"/api/slots/{slot['id']}", json={"enabled": True}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["error"]["code"], "ACTIVE_BOOKING")

    def test_admin_can_rename_occupied_slot_without_changing_its_type(self):
        self.login_admin()
        slot = self.client.post("/api/slots", json={"label": "C-20"}).json["slot"]
        driver_client = self.new_driver_client("MN44 PQR")
        booked = driver_client.post(
            "/api/bookings",
            json={
                "slot_id": slot["id"],
                "vehicle_registration": "MN44 PQR",
                "vehicle_type": "car",
                "duration_hours": 1,
            },
        )
        self.assertEqual(booked.status_code, 201)

        updated = self.client.patch(
            f"/api/slots/{slot['id']}",
            json={"label": "C-21", "vehicle_type": "car"},
        )

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["slot"]["label"], "C-21")


if __name__ == "__main__":
    unittest.main()
