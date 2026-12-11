# ParkEase Backend (Flask + SQLite)

## Requirements
- Python 3.10 or newer
- Internet is needed to install Flask and Waitress.

## Run on Windows / VS Code
1. Extract this ZIP folder.
2. Open the extracted `parking slot` folder in VS Code.
3. Open Terminal > New Terminal.
4. Run:

   ```powershell
   py -m venv .venv
   .venv\Scripts\activate
   py -m pip install -r requirements.txt
   py app.py
   ```

5. Open **http://127.0.0.1:5000** in your browser. Do not open `index.html` directly or use Live Server; the backend must be running.
6. Keep the terminal open while using the site. Press `Ctrl+C` to stop it.

## Backend features
- Signup with hashed passwords and unique mobile numbers
- Login/logout using a server session cookie
- Profile update
- SQLite database (`parkease.db`) created automatically
- 11 Chennai locations, each with 70 car slots and 80 bike slots
- Admin-managed Open/Closed status and opening/closing times for each location; closed locations cannot be booked
- Overlapping-time booking prevention per location and slot on the server
- My bookings, cancellation, completed booking history
- Admin checkout records the actual return time and charges ₹50 for each started hour after the booked end time; the estimated fine is shown while the booking is active.
- Demo notification records stored in the database under SMS History

## Important
- The SMS feature is a **demo notification record**; it does not send a real SMS. Real SMS requires an SMS provider and credentials.
- This is a college project/demo setup. Local development uses demo admin credentials and a development-only session key.
- Before starting with `PARKEASE_ENV=production`, set `PARKEASE_SECRET_KEY` to a random value of at least 32 characters, `PARKEASE_ADMIN_USERNAME` to a private username, and `PARKEASE_ADMIN_PASSWORD` to a private password of at least 12 characters. The app refuses to start in production with missing or demo credentials, disables Flask debug mode, and marks session cookies secure.
- Production deployments must use HTTPS and a production WSGI server; do not expose Flask's development server to the public internet.
- The old localStorage-based accounts/bookings are not automatically imported. Create a new account through the backend signup page.
- The database file is created next to `app.py` the first time you start the server.


## Admin Dashboard (Step 1)
- Open http://127.0.0.1:5000/admin-login.html
- Demo username: admin
- Demo password: ParkEase@123
- Admin dashboard shows slot totals, users, bookings, and booking statuses.
- Open **Location Status** to manually set each mall/cinema as Open or Closed and save its displayed opening/closing times. Times are informational; status does not change automatically.
- These demo credentials are for local college testing only. Before deployment, set PARKEASE_ADMIN_USERNAME and PARKEASE_ADMIN_PASSWORD environment variables to private values.


## Booking Reports (Step 3)
- In the Admin Dashboard, click “Booking CSV” to download all booking records.
- Use “Mark returned” on an active booking to finish checkout and calculate its final late fine. Overdue bookings keep their slots occupied until admin checkout.
- Click “Users CSV” to download registered users and booking counts.
- CSV files can be opened with Excel or Google Sheets. Export endpoints require admin login.
- Reports contain personal information (such as names, phone numbers and addresses); keep downloaded files private.
- Existing bookings are retained when the database is upgraded. Their historical location is left blank if it was not stored before this update.

## Production server (Windows)
Do not use `py app.py` for a public deployment. Install the requirements, configure production credentials, then run the Waitress WSGI server from the folder containing `app.py`:

```powershell
$env:PARKEASE_ENV = "production"
$env:PARKEASE_SECRET_KEY = py -c "import secrets; print(secrets.token_hex(32))"
$env:PARKEASE_ADMIN_USERNAME = "your-private-admin-name"
$env:PARKEASE_ADMIN_PASSWORD = "your-private-password-at-least-12-characters"
waitress-serve --listen=127.0.0.1:5000 app:app
```

Keep these values private and configure the reverse proxy to serve HTTPS. `127.0.0.1` is intended for a local reverse proxy; do not expose the development server directly to the internet.
