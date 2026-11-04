# Parkside Smart Parking

A Flask parking-management app with a browser interface and JSON API. Drivers can sign in using a password-protected account keyed by a vehicle number or driving-licence identifier, book separate car or bike spaces, and view/cancel their reservations. Admins can manage spaces and all reservations. Local development uses SQLite; the live service uses Neon PostgreSQL.

## Requirements

- Python 3.10 or newer
- Windows, macOS, or Linux

## Run on Windows

Open PowerShell in this project folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

If PowerShell blocks activation, use the venv interpreter directly:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open <http://127.0.0.1:5000> for the driver view, or <http://127.0.0.1:5000/#admin> to open the admin overview directly. Stop the server with Ctrl+C. The local database is created at `instance/parking.sqlite3`; existing SQLite databases are migrated in place. The app supplies eight car spaces and four bike spaces when those defaults are missing.

## Driver Accounts and Pricing

Create an account with either a vehicle number or driving-licence identifier, plus a password of at least 8 characters. The identifier is normalized and stored as a hash; the password is stored as a salted password hash. The app does not verify driving-licence documents, so the identifier is a sign-in name, not proof of legal identity.

Cars cost Rs 100 per hour and bikes cost Rs 50 per hour. Duration is 1-24 whole hours. Each booking stores its vehicle category, hourly rate, duration, and total so later rate changes do not alter past charges. Car and bike reservations use separate spaces.

## PostgreSQL Configuration

The live deployment uses a Neon PostgreSQL connection URL in `DATABASE_URL`. Copy `.env.example` to `.env` for local PostgreSQL use; `.env` is ignored by Git. Set a long unique `ADMIN_PASSWORD` and `SECRET_KEY`, and never commit or share them. The application accepts `postgresql://`, `postgres://`, and `postgresql+psycopg://` URLs. Existing databases receive additive schema migrations at startup; older bookings are retained and treated as one-hour car bookings at Rs 100.

Driver availability and reservation lists refresh every five seconds. Public availability does not expose driver or vehicle details; driver history and admin management APIs require sign-in.

## Deploy on Render

1. Create a Neon PostgreSQL project and copy its pooled connection URL.
2. Push this repository to a private GitHub repository.
3. In Render, create a Blueprint from that repository and use `render.yaml`.
4. When prompted, set `DATABASE_URL` to the Neon URL and choose a long random `ADMIN_PASSWORD`. Render generates `SECRET_KEY` for the service.
5. Deploy and open the Render URL. The health check uses `/api/health`.

The Blueprint uses Render's free web-service plan. Free instances can sleep when idle and take time to wake; choose a paid plan in Render if you need an always-on service. Neon free-plan limits can change; confirm current storage and compute limits in the Neon dashboard. For local Windows development, continue using `python app.py`.

**Admin access:** the password is supplied through the `ADMIN_PASSWORD` environment variable; do not put it in source code or chat. Admin routes use a signed, HTTP-only session cookie. Use HTTPS in deployment (`SESSION_COOKIE_SECURE=true`, already set by the Render Blueprint).

## Tests

The focused tests use Python's built-in `unittest` and a temporary SQLite database:

```powershell
python -m unittest discover -s tests -v
```

## API

All errors use `{ "error": { "code": "...", "message": "...", "details": ... } }`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Health check |
| `GET` | `/api/driver/session` | Check driver login state |
| `POST` | `/api/driver/register` | Create an account with name, identifier type/value, and password |
| `POST` | `/api/driver/login` | Sign in with identifier type/value and password |
| `POST` | `/api/driver/logout` | Sign out |
| `GET` | `/api/driver/bookings` | List the signed-in driver's reservations |
| `GET` | `/api/admin/session` | Check admin session/configuration |
| `POST` | `/api/admin/login` | Sign in with `{"password":"..."}` |
| `POST` | `/api/admin/logout` | Sign out |
| `GET` | `/api/slots` | List spaces and current availability |
| `POST` | `/api/bookings` | Book an enabled, available space (driver sign-in required) |
| `DELETE` | `/api/bookings/{cancellation_reference}` | Cancel an active booking |
| `GET` | `/api/bookings` | List bookings for the signed-in admin |
| `POST` | `/api/slots` | Add an enabled car or bike space (admin) |
| `PATCH` | `/api/slots/{slot_id}` | Update a space label, category, and/or enabled state (admin) |

Booking request example:

```json
{
  "slot_id": 1,
  "vehicle_registration": "AB12 CDE",
  "vehicle_type": "car",
  "duration_hours": 2
}
```

Register or sign in first. Identifier type is `vehicle` or `license`; account creation also includes `driver_name` and `password`. The booking response includes the calculated rate, total, and a unique `cancellation_reference`. Transactions serialize booking writes, and a partial unique index independently guarantees no more than one active booking per space in both SQLite and PostgreSQL.
