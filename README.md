# Parkside Smart Parking

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask)
![SQLite](https://img.shields.io/badge/Local%20DB-SQLite-003B57?logo=sqlite&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/Hosted%20DB-PostgreSQL-4169E1?logo=postgresql&logoColor=white)

Parkside Smart Parking is a Flask parking-management application with a browser interface and JSON API. Drivers can register and sign in, view available car or bike spaces, create reservations, and manage their own bookings. Administrators can manage parking spaces and review reservations.

## Features

### Driver experience
- Account registration and sign-in using a vehicle number or driving-licence identifier.
- Passwords are stored as salted password hashes; identifiers are normalized and stored as hashes.
- Browse current parking-space availability.
- Book a car or bike space for **1–24 whole hours**.
- View and cancel the signed-in driver's reservations.
- Availability and reservation views refresh periodically.

### Administrator tools
- Password-protected admin session.
- Add parking spaces and edit their labels, vehicle category, and enabled state.
- View all reservations and manage parking inventory.
- Health endpoint for deployment checks.

### Pricing and booking rules

| Vehicle type | Hourly rate |
| --- | ---: |
| Car | ₹100/hour |
| Bike | ₹50/hour |

The booking total is calculated when a reservation is created and stored with the booking. Later rate changes do not alter previous reservations. Car and bike spaces are separate; a space can have only one active reservation at a time.

## Technology

| Layer | Technology |
| --- | --- |
| Backend and API | Python, Flask |
| Database access | SQLAlchemy |
| Local persistence | SQLite |
| Hosted persistence | PostgreSQL |
| Frontend | HTML, CSS, JavaScript |
| Deployment | Gunicorn, Render Blueprint |

## Architecture

```mermaid
flowchart TD
    D[Driver browser] --> W[Flask application]
    A[Admin browser] --> W
    W --> AUTH[Session and role checks]
    W --> API[Booking and slot endpoints]
    API --> ORM[SQLAlchemy]
    ORM --> DB[(SQLite locally / PostgreSQL when hosted)]
```

## Run locally

**Requirements:** Python 3.10+ and pip.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

If PowerShell blocks virtual-environment activation, use the environment's interpreter directly:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000** for the driver interface. The admin overview is available from **http://127.0.0.1:5000/#admin**. Local development uses SQLite and creates the database under `instance/`.

## Environment configuration

Copy `.env.example` to `.env` for local configuration. The example file documents these settings:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Optional PostgreSQL connection URL; blank uses local SQLite |
| `ADMIN_PASSWORD` | Admin login secret |
| `SECRET_KEY` | Flask session-signing secret |
| `SESSION_COOKIE_SECURE` | Set to `true` when serving over HTTPS |
| `REQUIRE_DATABASE_URL` | Require a database URL in a hosted environment |
| `REQUIRE_ADMIN_PASSWORD` | Require an explicit admin password |

Never commit a real `.env` file or share its values. Use long, unique secrets for a hosted service.

## Deploy on Render

The repository includes a `render.yaml` Blueprint.

1. Create a PostgreSQL database (the project README uses Neon as an example provider).
2. Copy the database connection URL.
3. Create a Render Blueprint from this repository.
4. Set `DATABASE_URL` and a strong `ADMIN_PASSWORD` when prompted.
5. Allow Render to generate `SECRET_KEY`, deploy, and open the generated service URL.
6. Confirm the health check at `/api/health`.

The Blueprint configures Gunicorn, HTTPS-secure session cookies, and required hosted database/admin settings. Free service instances may sleep when idle; check current hosting-provider limits before relying on availability.

## API reference

All error responses use an object with an `error` field containing a code, message, and optional details.

| Method | Endpoint | Access | Purpose |
| --- | --- | --- | --- |
| GET | `/api/health` | Public | Health check |
| GET | `/api/driver/session` | Public | Driver session state |
| POST | `/api/driver/register` | Public | Register driver |
| POST | `/api/driver/login` | Public | Driver sign-in |
| POST | `/api/driver/logout` | Driver session | Sign out |
| GET | `/api/driver/bookings` | Driver session | List own bookings |
| GET | `/api/admin/session` | Public | Admin session/configuration state |
| POST | `/api/admin/login` | Public | Admin sign-in |
| POST | `/api/admin/logout` | Admin session | Sign out |
| GET | `/api/slots` | Public | List spaces and availability |
| POST | `/api/bookings` | Driver session | Create a booking |
| DELETE | `/api/bookings/{cancellation_reference}` | Cancellation reference | Cancel an active booking |
| GET | `/api/bookings` | Admin session | List all bookings |
| POST | `/api/slots` | Admin session | Add a parking space |
| PATCH | `/api/slots/{slot_id}` | Admin session | Update a parking space |

Example booking request:

```json
{
  "slot_id": 1,
  "vehicle_registration": "AB12 CDE",
  "vehicle_type": "car",
  "duration_hours": 2
}
```

Register or sign in before creating a booking. The response includes the calculated rate, total, and a unique cancellation reference.

## Tests

Run the built-in unit tests:

```bash
python -m unittest discover -s tests -v
```

The tests use a temporary SQLite database.

## Browser screenshots

These captures were rendered from the running Flask application in CI. They show the driver parking view and the administrator sign-in panel. The screenshots do not imply that a live database-backed booking was completed in the capture run.

**Driver parking view**

![Parkside driver parking view](docs/screenshots/01-driver-parking-view.png)

**Administrator sign-in**

![Parkside administrator sign-in](docs/screenshots/02-admin-sign-in.png)

## Security and data notes

- A vehicle number or driving-licence identifier is a sign-in identifier in this application; the app does not validate official licence documents or prove legal identity.
- Do not use real personal or payment data in an unreviewed demo deployment.
- Keep `DATABASE_URL`, `ADMIN_PASSWORD`, and `SECRET_KEY` private.
- Review authentication, privacy, session handling, and deployment configuration before production use.

## Repository

[Browse Parkside Smart Parking source code](https://github.com/gauravagarwa1/parkside-smartparking-app)
