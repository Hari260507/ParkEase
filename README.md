# ParkEase

ParkEase is a Flask and SQLite parking reservation system for malls and cinemas in Chennai. Users can register, choose a location and parking slot, reserve a time range, view active and completed bookings, and track late fines. An authenticated admin dashboard provides location management, booking checkout, reports, and user information.

## Features

- User registration and login with hashed passwords
- Car and bike slot availability across four floors
- 11 predefined Chennai parking locations
- Location open/closed status and schedule management
- Booking overlap prevention for the same location and slot
- Active, cancelled, and completed booking history
- Server-calculated checkout time and late fines
- Admin dashboard with booking, slot, and user summaries
- CSV exports for bookings and users
- Demo SMS history records
- Responsive web interface

## Technology Stack

- Python 3.10+
- Flask
- SQLite
- Waitress
- HTML, CSS, and JavaScript

## Project Structure

```text
ParkEase/
|-- app.py                     # Flask application and API routes
|-- parkease.db                # SQLite database, created automatically
|-- requirements.txt           # Python dependencies
|-- index.html                 # Landing page
|-- login.html                 # User login
|-- signup.html                # User registration
|-- dashboard.html             # User dashboard
|-- places.html                # Parking location selection
|-- booking.html               # Slot booking
|-- mybooking.html             # Booking history and fines
|-- admin-login.html           # Admin login
|-- admin-dashboard.html       # Admin dashboard
|-- api.js                     # Shared frontend API helpers
|-- tests/                     # Automated tests
|-- README_BACKEND.txt         # Additional backend setup notes
|-- LATE_FINE_FEATURE.txt      # Late fine feature notes
```

## Local Setup

### 1. Create a virtual environment

From the repository root in Windows PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

If script execution is disabled, use Command Prompt instead:

```bat
.venv\Scripts\activate.bat
```

### 2. Install dependencies

```powershell
py -m pip install -r requirements.txt
```

### 3. Start the application

```powershell
py app.py
```

Open `http://127.0.0.1:5000` in a browser. Run the Flask application rather than opening HTML files directly with Live Server.

The SQLite database is created automatically at `parkease.db`.

## Demo Accounts

These credentials are intended only for local development and testing:

| Account | Username/Phone | Password |
|---|---|---|
| Admin | `admin` | `ParkEase@123` |
| User | Create through the signup page | Selected during signup |

The admin login page is available at `http://127.0.0.1:5000/admin-login.html`.

## Running Tests

```powershell
py -m pip install pytest
py -m pytest tests/test_location_bookings.py -q
```

## Late Fine Rules

- The server records the actual checkout time.
- A grace period of 5 minutes applies after the booked end time.
- Charges begin after the grace period.
- The fine is calculated for each started 30-minute block.
- Checkout and fine amounts are visible under My Bookings.
- Admins can mark a fine as paid after confirming that payment was received.

This project does not process online payments. Fine payment status is maintained by the admin manually.

## Environment Variables

Use environment variables to configure private credentials and session security.

| Variable | Purpose |
|---|---|
| `PARKEASE_ENV` | Set to `production` for production checks |
| `PARKEASE_SECRET_KEY` | Flask session secret; at least 32 characters |
| `PARKEASE_ADMIN_USERNAME` | Private admin username |
| `PARKEASE_ADMIN_PASSWORD` | Private admin password; at least 12 characters |

Example PowerShell setup:

```powershell
$env:PARKEASE_ENV = "production"
$env:PARKEASE_SECRET_KEY = py -c "import secrets; print(secrets.token_hex(32))"
$env:PARKEASE_ADMIN_USERNAME = "your-private-admin-name"
$env:PARKEASE_ADMIN_PASSWORD = "your-private-password-at-least-12-characters"
```

The app refuses to start in production unless private, sufficiently strong credentials are configured.

## Production Server

Do not expose the Flask development server directly to the public internet. Use Waitress with an HTTPS reverse proxy:

```powershell
waitress-serve --listen=127.0.0.1:5000 app:app
```

Configure the reverse proxy for HTTPS and keep all environment values private.

## API Summary

Major API route groups include:

- `/api/register` and `/api/login` for user accounts
- `/api/places` and `/api/availability` for parking locations
- `/api/bookings` for booking creation and history
- `/api/admin/login` for admin authentication
- `/api/admin/summary` and `/api/admin/bookings` for dashboard data
- `/api/admin/users` for registered user information
- `/api/admin/export/<report>` for CSV reports

## Notes

- SMS history is demo data stored in SQLite. It does not send real SMS messages.
- Existing SQLite databases are migrated automatically when the application starts.
- CSV reports contain personal information and should be kept private.
