# Parkside Smart Parking

A Flask parking-management app with a browser interface and JSON API. Drivers can view spaces, make and cancel reservations; the admin tab can add, rename, enable/disable spaces, and monitor reservations. It uses SQLite for local development and supports PostgreSQL for a hosted deployment.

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

Open <http://127.0.0.1:5000> for the driver view, or <http://127.0.0.1:5000/#admin> to open the admin overview directly. Stop the server with Ctrl+C. The local database is created at `instance/parking.sqlite3` the first time the app starts. Existing SQLite databases are retained. Eight example spaces are inserted only when the database has no spaces.

## Supabase PostgreSQL

Create a Supabase project and copy its PostgreSQL Transaction Pooler connection URL into `DATABASE_URL`. Keep the `sslmode=require` query parameter. Copy `.env.example` to `.env` for local use; `.env` is ignored by Git. Set a long unique `ADMIN_PASSWORD` and `SECRET_KEY`. Never commit or share these values. The application accepts `postgresql://`, `postgres://`, and `postgresql+psycopg://` URLs.

The tables and booking constraints are initialized automatically at startup. Driver availability and the admin activity view refresh every five seconds against the database. The public availability API does not expose driver or vehicle details; reservation history and space-management routes require admin sign-in.

## Deploy on Render

1. Create a Supabase project and prepare its PostgreSQL Transaction Pooler URL.
2. Push this repository to a private GitHub repository.
3. In Render, create a Blueprint from that repository and use `render.yaml`.
4. When prompted, set `DATABASE_URL` to the Supabase URL and choose a long random `ADMIN_PASSWORD`. Render generates `SECRET_KEY` for the service.
5. Deploy and open the Render URL. The health check uses `/api/health`.

The Blueprint uses Render's free web-service plan. Free instances can sleep when idle and take time to wake; choose a paid plan in Render if you need an always-on service. Supabase and Render plan limits and pricing can change, so check their current terms before deploying. For local Windows development, continue using `python app.py`.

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
| `GET` | `/api/admin/session` | Check admin session/configuration |
| `POST` | `/api/admin/login` | Sign in with `{"password":"..."}` |
| `POST` | `/api/admin/logout` | Sign out |
| `GET` | `/api/slots` | List spaces and current availability |
| `POST` | `/api/bookings` | Book an enabled, available space |
| `DELETE` | `/api/bookings/{cancellation_reference}` | Cancel an active booking |
| `GET` | `/api/bookings` | List bookings for the signed-in admin |
| `POST` | `/api/slots` | Add an enabled space (admin) |
| `PATCH` | `/api/slots/{slot_id}` | Update a space label and/or enabled state (admin) |

Booking request example:

```json
{
  "slot_id": 1,
  "driver_name": "Alex Morgan",
  "vehicle_registration": "AB12 CDE"
}
```

The response includes a unique `cancellation_reference`; keep it to cancel the booking. Transactions serialize booking writes, and a partial unique index independently guarantees no more than one active booking per space in both SQLite and PostgreSQL.
