"""Smart Parking application."""

from __future__ import annotations

import os
import re
import secrets
import hashlib
import hmac
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, current_app, g, jsonify, render_template, request, session
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    func,
    inspect,
    text,
)
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.engine import Connection, CursorResult
from sqlalchemy.pool import NullPool
from werkzeug.security import check_password_hash, generate_password_hash


DEFAULT_CAR_SLOTS = ("A-01", "A-02", "A-03", "A-04", "B-01", "B-02", "B-03", "B-04")
DEFAULT_BIKE_SLOTS = ("BK-01", "BK-02", "BK-03", "BK-04")
DEFAULT_SLOTS = DEFAULT_CAR_SLOTS + DEFAULT_BIKE_SLOTS
HOURLY_RATES = {"bike": 50, "car": 100}
VEHICLE_PATTERN = re.compile(r"^[A-Z0-9 -]{2,15}$")
LICENSE_PATTERN = re.compile(r"^[A-Z0-9 -]{4,32}$")
metadata = MetaData()
parking_slots = Table(
    "parking_slots",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("label", String(30), nullable=False, unique=True),
    Column("vehicle_type", String(10), nullable=False, server_default=text("'car'")),
    Column("enabled", Boolean, nullable=False, server_default=text("TRUE")),
    Column("created_at", String, nullable=False),
    CheckConstraint("enabled IN (TRUE, FALSE)", name="slot_enabled"),
    CheckConstraint("vehicle_type IN ('bike', 'car')", name="slot_vehicle_type"),
)
driver_accounts = Table(
    "driver_accounts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("driver_name", String(80), nullable=False),
    Column("identifier_type", String(10), nullable=False),
    Column("identifier_hash", String(64), nullable=False, unique=True),
    Column("password_hash", String(255), nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint("identifier_type IN ('license', 'vehicle')", name="driver_identifier_type"),
)
bookings = Table(
    "bookings",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("slot_id", Integer, ForeignKey("parking_slots.id"), nullable=False),
    Column("driver_account_id", Integer, ForeignKey("driver_accounts.id")),
    Column("driver_name", String(80), nullable=False),
    Column("vehicle_registration", String(15), nullable=False),
    Column("vehicle_type", String(10), nullable=False, server_default=text("'car'")),
    Column("duration_hours", Integer, nullable=False, server_default=text("1")),
    Column("hourly_rate", Integer, nullable=False, server_default=text("100")),
    Column("total_amount", Integer, nullable=False, server_default=text("100")),
    Column("cancellation_reference", String, nullable=False, unique=True),
    Column("created_at", String, nullable=False),
    Column("status", String, nullable=False, server_default=text("'active'")),
    Column("cancelled_at", String),
    CheckConstraint("status IN ('active', 'cancelled')", name="booking_status"),
    CheckConstraint("vehicle_type IN ('bike', 'car')", name="booking_vehicle_type"),
    CheckConstraint("duration_hours BETWEEN 1 AND 24", name="booking_duration"),
    CheckConstraint("total_amount = hourly_rate * duration_hours", name="booking_total"),
)
Index("uq_parking_slots_label_lower", func.lower(parking_slots.c.label), unique=True)
Index(
    "one_active_booking_per_slot",
    bookings.c.slot_id,
    unique=True,
    sqlite_where=text("status = 'active'"),
    postgresql_where=text("status = 'active'"),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_driver_identifier(identifier_type: str, identifier: str) -> str | None:
    if not isinstance(identifier, str):
        return None
    normalized = " ".join(identifier.strip().upper().split())
    pattern = VEHICLE_PATTERN if identifier_type == "vehicle" else LICENSE_PATTERN
    return normalized if pattern.fullmatch(normalized) else None


def _driver_identifier_hash(identifier_type: str, identifier: str) -> str:
    secret = current_app.config["SECRET_KEY"].encode()
    message = f"{identifier_type}:{identifier}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def get_db() -> Connection:
    if "db" not in g:
        g.db = current_app.extensions["database_engine"].connect()
    return g.db


def _database_url(app: Flask) -> str:
    configured = app.config.get("DATABASE_URL") or app.config["DATABASE"]
    if configured.startswith(("postgres://", "postgresql://")):
        return configured.replace("postgres://", "postgresql+psycopg://", 1).replace(
            "postgresql://", "postgresql+psycopg://", 1
        )
    if "://" in configured:
        return configured
    database_path = Path(configured)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{database_path.as_posix()}"


def _execute(
    connection: Connection, statement: str, values: Sequence[Any] = ()
) -> CursorResult[Any]:
    parts = statement.split("?")
    if len(parts) == 1:
        return connection.execute(text(statement))
    bound_statement = parts[0]
    parameters = {}
    for index, part in enumerate(parts[1:]):
        key = f"p{index}"
        bound_statement += f":{key}{part}"
        parameters[key] = values[index]
    return connection.execute(text(bound_statement), parameters)


def _init_db(app: Flask) -> None:
    database_url = _database_url(app)
    engine_options = {"pool_pre_ping": True}
    if database_url.startswith("sqlite:"):
        engine_options["connect_args"] = {"timeout": 15, "check_same_thread": False}
        engine_options["poolclass"] = NullPool
    engine = create_engine(database_url, **engine_options)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_sqlite_constraints(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 15000")
            cursor.close()

    app.extensions["database_engine"] = engine
    metadata.create_all(engine)
    migrations = {
        "parking_slots": {
            "vehicle_type": "VARCHAR(10) NOT NULL DEFAULT 'car'",
        },
        "bookings": {
            "driver_account_id": "INTEGER REFERENCES driver_accounts(id)",
            "vehicle_type": "VARCHAR(10) NOT NULL DEFAULT 'car'",
            "duration_hours": "INTEGER NOT NULL DEFAULT 1",
            "hourly_rate": "INTEGER NOT NULL DEFAULT 100",
            "total_amount": "INTEGER NOT NULL DEFAULT 100",
        },
    }
    with engine.begin() as connection:
        for table_name, columns in migrations.items():
            existing_columns = {
                column["name"] for column in inspect(connection).get_columns(table_name)
            }
            for column_name, definition in columns.items():
                if column_name not in existing_columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
                    )
    with engine.begin() as connection:
        existing_labels = set(
            connection.execute(text("SELECT label FROM parking_slots")).scalars().all()
        )
        initial_slots = [
            {"label": label, "vehicle_type": "car", "enabled": True, "created_at": _utc_now()}
            for label in DEFAULT_CAR_SLOTS
        ] + [
            {"label": label, "vehicle_type": "bike", "enabled": True, "created_at": _utc_now()}
            for label in DEFAULT_BIKE_SLOTS
        ]
        new_slots = [slot for slot in initial_slots if slot["label"] not in existing_labels]
        if new_slots:
            connection.execute(parking_slots.insert(), new_slots)


def _error(message: str, code: str, status: int, details: Any = None):
    payload: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        payload["error"]["details"] = details
    return jsonify(payload), status


def _admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_authenticated"):
            return _error("Admin sign-in is required.", "UNAUTHORIZED", 401)
        return view(*args, **kwargs)

    return wrapped


def _driver_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("driver_id"):
            return _error("Driver sign-in is required.", "UNAUTHORIZED", 401)
        return view(*args, **kwargs)

    return wrapped


def _slot_dict(
    row: Mapping[str, Any], active_booking: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    is_available = bool(row["enabled"]) and active_booking is None
    return {
        "id": row["id"],
        "label": row["label"],
        "vehicle_type": row["vehicle_type"],
        "enabled": bool(row["enabled"]),
        "status": "available" if is_available else ("occupied" if active_booking else "disabled"),
        "available": is_available,
        "active_booking": (
            {"id": active_booking["id"]}
            if active_booking
            else None
        ),
    }


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    load_dotenv()
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        DATABASE=os.environ.get("SMARTPARKING_DATABASE", str(Path(app.instance_path) / "parking.sqlite3")),
        DATABASE_URL=os.environ.get("DATABASE_URL") or os.environ.get("SMARTPARKING_DATABASE_URL"),
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        REQUIRE_DATABASE_URL=os.environ.get("REQUIRE_DATABASE_URL", "false").lower() == "true",
        REQUIRE_ADMIN_PASSWORD=os.environ.get("REQUIRE_ADMIN_PASSWORD", "false").lower() == "true",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true",
    )
    if test_config:
        app.config.update(test_config)
    if app.config["REQUIRE_DATABASE_URL"] and not app.config["DATABASE_URL"]:
        raise RuntimeError("DATABASE_URL must be configured for this deployment.")
    if app.config["REQUIRE_ADMIN_PASSWORD"] and not app.config["ADMIN_PASSWORD"]:
        raise RuntimeError("ADMIN_PASSWORD must be configured for this deployment.")
    _init_db(app)

    @app.teardown_appcontext
    def close_db(_error: BaseException | None = None) -> None:
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        get_db().execute(text("SELECT 1"))
        return jsonify({"status": "healthy"})

    @app.get("/api/admin/session")
    def admin_session():
        return jsonify(
            {
                "authenticated": bool(session.get("admin_authenticated")),
                "configured": bool(current_app.config.get("ADMIN_PASSWORD")),
            }
        )

    @app.get("/api/driver/session")
    def driver_session():
        driver_id = session.get("driver_id")
        driver = None
        if driver_id:
            driver = _execute(
                get_db(), "SELECT id, driver_name FROM driver_accounts WHERE id = ?", (driver_id,)
            ).mappings().fetchone()
        if driver is None:
            session.pop("driver_id", None)
        return jsonify(
            {
                "authenticated": driver is not None,
                "driver_name": driver["driver_name"] if driver else None,
            }
        )

    @app.post("/api/driver/register")
    def register_driver():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return _error("Send account details as a JSON object.", "INVALID_REQUEST", 400)
        driver_name = payload.get("driver_name")
        identifier_type = payload.get("identifier_type")
        identifier = payload.get("identifier")
        password = payload.get("password")
        errors: dict[str, str] = {}
        if not isinstance(driver_name, str) or not driver_name.strip() or len(driver_name.strip()) > 80:
            errors["driver_name"] = "Enter a name between 1 and 80 characters."
        if identifier_type not in ("license", "vehicle"):
            errors["identifier_type"] = "Choose a driving licence or vehicle number."
            normalized_identifier = None
        else:
            normalized_identifier = _normalize_driver_identifier(identifier_type, identifier)
            if normalized_identifier is None:
                errors["identifier"] = "Enter a valid driving licence or vehicle number."
        if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
            errors["password"] = "Use a password between 8 and 128 characters."
        if errors:
            return _error("Please correct the account details.", "VALIDATION_ERROR", 400, errors)

        connection = get_db()
        try:
            driver_id = _execute(
                connection,
                """
                INSERT INTO driver_accounts
                    (driver_name, identifier_type, identifier_hash, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?) RETURNING id
                """,
                (
                    driver_name.strip(),
                    identifier_type,
                    _driver_identifier_hash(identifier_type, normalized_identifier),
                    generate_password_hash(password),
                    _utc_now(),
                ),
            ).scalar_one()
            connection.commit()
        except IntegrityError:
            connection.rollback()
            return _error("An account already uses that identifier.", "DUPLICATE_IDENTIFIER", 409)
        session.clear()
        session["driver_id"] = driver_id
        return jsonify({"authenticated": True, "driver_name": driver_name.strip()}), 201

    @app.post("/api/driver/login")
    def driver_login():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return _error("Send sign-in details as a JSON object.", "INVALID_REQUEST", 400)
        identifier_type = payload.get("identifier_type")
        identifier = payload.get("identifier")
        password = payload.get("password")
        normalized_identifier = (
            _normalize_driver_identifier(identifier_type, identifier)
            if identifier_type in ("license", "vehicle")
            else None
        )
        if normalized_identifier is None or not isinstance(password, str):
            return _error("The identifier or password is incorrect.", "INVALID_CREDENTIALS", 401)
        driver = _execute(
            get_db(),
            "SELECT id, driver_name, password_hash FROM driver_accounts WHERE identifier_hash = ?",
            (_driver_identifier_hash(identifier_type, normalized_identifier),),
        ).mappings().fetchone()
        if driver is None or not check_password_hash(driver["password_hash"], password):
            return _error("The identifier or password is incorrect.", "INVALID_CREDENTIALS", 401)
        session.clear()
        session["driver_id"] = driver["id"]
        return jsonify({"authenticated": True, "driver_name": driver["driver_name"]})

    @app.post("/api/driver/logout")
    def driver_logout():
        session.clear()
        return jsonify({"authenticated": False})

    @app.get("/api/driver/bookings")
    @_driver_required
    def list_driver_bookings():
        rows = _execute(
            get_db(),
            """
            SELECT b.id, b.slot_id, s.label AS slot_label, b.vehicle_registration,
                   b.vehicle_type, b.duration_hours, b.hourly_rate, b.total_amount,
                   b.created_at, b.status, b.cancellation_reference
            FROM bookings b JOIN parking_slots s ON s.id = b.slot_id
            WHERE b.driver_account_id = ? ORDER BY b.id DESC
            """,
            (session["driver_id"],),
        ).mappings().fetchall()
        return jsonify(
            {
                "bookings": [
                    {
                        "id": row["id"],
                        "slot_label": row["slot_label"],
                        "vehicle_registration": row["vehicle_registration"],
                        "vehicle_type": row["vehicle_type"],
                        "duration_hours": row["duration_hours"],
                        "hourly_rate": row["hourly_rate"],
                        "total_amount": row["total_amount"],
                        "created_at": row["created_at"],
                        "status": row["status"],
                        "cancellation_reference": row["cancellation_reference"],
                    }
                    for row in rows
                ]
            }
        )

    @app.post("/api/admin/login")
    def admin_login():
        password = current_app.config.get("ADMIN_PASSWORD")
        if not password:
            return _error("Admin sign-in is not configured on this server.", "ADMIN_NOT_CONFIGURED", 503)
        payload = request.get_json(silent=True)
        supplied = payload.get("password") if isinstance(payload, dict) else None
        if not isinstance(supplied, str) or not secrets.compare_digest(supplied, password):
            return _error("The password is incorrect.", "INVALID_CREDENTIALS", 401)
        session.clear()
        session["admin_authenticated"] = True
        return jsonify({"authenticated": True})

    @app.post("/api/admin/logout")
    def admin_logout():
        session.clear()
        return jsonify({"authenticated": False})

    @app.get("/api/slots")
    def list_slots():
        connection = get_db()
        slots = _execute(connection, "SELECT * FROM parking_slots ORDER BY label").mappings().fetchall()
        active = {
            row["slot_id"]: row
            for row in _execute(connection,
                "SELECT id, slot_id, driver_name, vehicle_registration, created_at "
                "FROM bookings WHERE status = 'active'"
            ).mappings().fetchall()
        }
        return jsonify({"slots": [_slot_dict(slot, active.get(slot["id"])) for slot in slots]})

    @app.post("/api/bookings")
    def create_booking():
        driver_id = session.get("driver_id")
        if not driver_id:
            return _error("Sign in before booking a parking space.", "UNAUTHORIZED", 401)
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return _error("Send booking details as a JSON object.", "INVALID_REQUEST", 400)

        slot_id = payload.get("slot_id")
        registration = payload.get("vehicle_registration")
        vehicle_type = payload.get("vehicle_type")
        duration_hours = payload.get("duration_hours")
        errors: dict[str, str] = {}
        if isinstance(slot_id, bool) or not isinstance(slot_id, int) or slot_id < 1:
            errors["slot_id"] = "Choose a valid parking slot."
        if not isinstance(registration, str):
            errors["vehicle_registration"] = "Enter a valid vehicle registration."
        else:
            registration = " ".join(registration.strip().upper().split())
            if not VEHICLE_PATTERN.fullmatch(registration):
                errors["vehicle_registration"] = (
                    "Use 2–15 letters, numbers, spaces, or hyphens."
                )
        if vehicle_type not in HOURLY_RATES:
            errors["vehicle_type"] = "Choose a bike or car space."
        if (
            isinstance(duration_hours, bool)
            or not isinstance(duration_hours, int)
            or not 1 <= duration_hours <= 24
        ):
            errors["duration_hours"] = "Choose a duration between 1 and 24 hours."
        if errors:
            return _error("Please correct the booking details.", "VALIDATION_ERROR", 400, errors)

        connection = get_db()
        try:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                connection.begin()
            driver = _execute(
                connection,
                "SELECT id, driver_name, identifier_type, identifier_hash "
                "FROM driver_accounts WHERE id = ?",
                (driver_id,),
            ).mappings().fetchone()
            if driver is None:
                connection.rollback()
                return _error("Sign in before booking a parking space.", "UNAUTHORIZED", 401)
            if (
                driver["identifier_type"] == "vehicle"
                and driver["identifier_hash"]
                != _driver_identifier_hash("vehicle", registration)
            ):
                connection.rollback()
                return _error(
                    "Use the vehicle number associated with your driver account.",
                    "VEHICLE_IDENTIFIER_MISMATCH",
                    400,
                )
            slot = _execute(connection,
                "SELECT id, label, enabled, vehicle_type FROM parking_slots WHERE id = ?", (slot_id,)
            ).mappings().fetchone()
            if slot is None:
                connection.rollback()
                return _error("That parking slot does not exist.", "SLOT_NOT_FOUND", 404)
            if not slot["enabled"]:
                connection.rollback()
                return _error("That parking slot is disabled.", "SLOT_DISABLED", 409)
            if slot["vehicle_type"] != vehicle_type:
                connection.rollback()
                return _error("Choose a space for the selected vehicle type.", "SLOT_TYPE_MISMATCH", 409)
            active = _execute(connection,
                "SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'active'", (slot_id,)
            ).fetchone()
            if active:
                connection.rollback()
                return _error("That parking slot has already been booked.", "SLOT_UNAVAILABLE", 409)

            reference = secrets.token_urlsafe(18)
            created_at = _utc_now()
            hourly_rate = HOURLY_RATES[vehicle_type]
            total_amount = hourly_rate * duration_hours
            booking_id = _execute(connection,
                """
                INSERT INTO bookings
                    (slot_id, driver_account_id, driver_name, vehicle_registration, vehicle_type,
                     duration_hours, hourly_rate, total_amount, cancellation_reference, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
                """,
                (
                    slot_id, driver_id, driver["driver_name"], registration, vehicle_type,
                    duration_hours, hourly_rate, total_amount, reference, created_at,
                ),
            ).scalar_one()
            connection.commit()
        except IntegrityError:
            connection.rollback()
            return _error("That parking slot has already been booked.", "SLOT_UNAVAILABLE", 409)
        except OperationalError:
            connection.rollback()
            return _error("The booking could not be saved. Please try again.", "DATABASE_BUSY", 503)

        return (
            jsonify(
                {
                    "booking": {
                        "id": booking_id,
                        "slot_id": slot_id,
                        "slot_label": slot["label"],
                        "driver_name": driver["driver_name"],
                        "vehicle_registration": registration,
                        "vehicle_type": vehicle_type,
                        "duration_hours": duration_hours,
                        "hourly_rate": hourly_rate,
                        "total_amount": total_amount,
                        "created_at": created_at,
                        "status": "active",
                        "cancellation_reference": reference,
                    }
                }
            ),
            201,
        )

    @app.delete("/api/bookings/<string:reference>")
    def cancel_booking(reference: str):
        connection = get_db()
        try:
            if connection.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                connection.begin()
            booking = _execute(connection,
                "SELECT id, slot_id, status FROM bookings WHERE cancellation_reference = ?",
                (reference,),
            ).mappings().fetchone()
            if booking is None:
                connection.rollback()
                return _error("No booking matches that cancellation reference.", "BOOKING_NOT_FOUND", 404)
            if booking["status"] != "active":
                connection.rollback()
                return _error("This booking has already been cancelled.", "BOOKING_CANCELLED", 409)
            _execute(connection,
                "UPDATE bookings SET status = 'cancelled', cancelled_at = ? WHERE id = ?",
                (_utc_now(), booking["id"]),
            )
            connection.commit()
        except OperationalError:
            connection.rollback()
            return _error("The cancellation could not be saved. Please try again.", "DATABASE_BUSY", 503)
        return jsonify({"message": "Booking cancelled.", "booking_id": booking["id"]})

    @app.get("/api/bookings")
    @_admin_required
    def list_bookings():
        rows = _execute(get_db(),
            """
                 SELECT b.id, b.slot_id, s.label AS slot_label, b.driver_name,
                         b.vehicle_registration, b.vehicle_type, b.duration_hours,
                         b.hourly_rate, b.total_amount, b.created_at, b.status, b.cancelled_at,
                     b.cancellation_reference
            FROM bookings b JOIN parking_slots s ON s.id = b.slot_id
            ORDER BY b.id DESC
            """
        ).mappings().fetchall()
        return jsonify(
            {
                "bookings": [
                    {
                        "id": row["id"],
                        "slot_id": row["slot_id"],
                        "slot_label": row["slot_label"],
                        "driver_name": row["driver_name"],
                        "vehicle_registration": row["vehicle_registration"],
                        "vehicle_type": row["vehicle_type"],
                        "duration_hours": row["duration_hours"],
                        "hourly_rate": row["hourly_rate"],
                        "total_amount": row["total_amount"],
                        "cancellation_reference": row["cancellation_reference"],
                        "created_at": row["created_at"],
                        "status": row["status"],
                        "cancelled_at": row["cancelled_at"],
                    }
                    for row in rows
                ]
            }
        )

    @app.post("/api/slots")
    @_admin_required
    def add_slot():
        payload = request.get_json(silent=True)
        label = payload.get("label") if isinstance(payload, dict) else None
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 30:
            return _error(
                "Enter a slot label between 1 and 30 characters.",
                "VALIDATION_ERROR",
                400,
                {"label": "Slot label is required and must be 30 characters or fewer."},
            )
        label = label.strip()
        vehicle_type = payload.get("vehicle_type", "car")
        if vehicle_type not in HOURLY_RATES:
            return _error("Choose a bike or car space.", "VALIDATION_ERROR", 400)
        connection = get_db()
        try:
            slot_id = _execute(connection,
                "INSERT INTO parking_slots (label, vehicle_type, enabled, created_at) "
                "VALUES (?, ?, 1, ?) RETURNING id",
                (label, vehicle_type, _utc_now()),
            ).scalar_one()
        except IntegrityError:
            return _error("A slot with that label already exists.", "DUPLICATE_SLOT", 409)
        connection.commit()
        row = _execute(connection, "SELECT * FROM parking_slots WHERE id = ?", (slot_id,)).mappings().fetchone()
        return jsonify({"slot": _slot_dict(row)}), 201

    @app.patch("/api/slots/<int:slot_id>")
    @_admin_required
    def update_slot(slot_id: int):
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not payload:
            return _error("Provide a slot label or enabled value to update.", "INVALID_REQUEST", 400)
        updates: list[str] = []
        values: list[Any] = []
        if "label" in payload:
            label = payload["label"]
            if not isinstance(label, str) or not label.strip() or len(label.strip()) > 30:
                return _error("Slot label must be between 1 and 30 characters.", "VALIDATION_ERROR", 400)
            updates.append("label = ?")
            values.append(label.strip())
        if "vehicle_type" in payload:
            vehicle_type = payload["vehicle_type"]
            if vehicle_type not in HOURLY_RATES:
                return _error("Choose a bike or car space.", "VALIDATION_ERROR", 400)
            connection = get_db()
            existing = _execute(
                connection, "SELECT vehicle_type FROM parking_slots WHERE id = ?", (slot_id,)
            ).mappings().fetchone()
            if existing and existing["vehicle_type"] != vehicle_type:
                active = _execute(
                    connection,
                    "SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'active'",
                    (slot_id,),
                ).fetchone()
                if active:
                    return _error("Cancel the active booking before changing its space type.", "ACTIVE_BOOKING", 409)
                updates.append("vehicle_type = ?")
                values.append(vehicle_type)
        if "enabled" in payload:
            if not isinstance(payload["enabled"], bool):
                return _error("'enabled' must be true or false.", "VALIDATION_ERROR", 400)
            connection = get_db()
            existing = _execute(connection,
                "SELECT enabled FROM parking_slots WHERE id = ?", (slot_id,)
            ).mappings().fetchone()
            if existing is None:
                return _error("That parking slot does not exist.", "SLOT_NOT_FOUND", 404)
            if payload["enabled"] and not existing["enabled"]:
                active = _execute(connection,
                    "SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'active'", (slot_id,)
                ).fetchone()
                if active:
                    return _error(
                        "Cancel the active booking before making this slot available.",
                        "ACTIVE_BOOKING",
                        409,
                    )
            updates.append("enabled = ?")
            values.append(payload["enabled"])
        if not updates:
            return _error("No supported slot fields were provided.", "INVALID_REQUEST", 400)

        connection = get_db()
        values.append(slot_id)
        try:
            cursor = _execute(connection,
                f"UPDATE parking_slots SET {', '.join(updates)} WHERE id = ?", tuple(values)
            )
        except IntegrityError:
            return _error("A slot with that label already exists.", "DUPLICATE_SLOT", 409)
        connection.commit()
        if cursor.rowcount == 0:
            return _error("That parking slot does not exist.", "SLOT_NOT_FOUND", 404)
        row = _execute(connection,
            "SELECT * FROM parking_slots WHERE id = ?", (slot_id,)
        ).mappings().fetchone()
        active = _execute(connection,
            "SELECT id, slot_id, driver_name, vehicle_registration, created_at "
            "FROM bookings WHERE slot_id = ? AND status = 'active'",
            (slot_id,),
        ).mappings().fetchone()
        return jsonify({"slot": _slot_dict(row, active)})

    @app.errorhandler(404)
    def not_found(_exception):
        return _error("The requested resource was not found.", "NOT_FOUND", 404)

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "").lower() == "true")
