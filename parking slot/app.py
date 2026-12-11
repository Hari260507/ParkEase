from flask import Flask, Response, request, jsonify, session, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
import csv, io, sqlite3, os, re
from datetime import datetime, timezone
from contextlib import contextmanager
from functools import wraps

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "parkease.db")
app = Flask(__name__, static_folder=BASE_DIR)
app.secret_key = os.environ.get("PARKEASE_SECRET_KEY", "change-this-demo-secret-before-deployment")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

# 150 total slots: 70 cars and 80 bikes across 4 floors.
FLOORS = {
    1: {"Car": [f"C{i}" for i in range(1, 19)], "Bike": [f"B{i}" for i in range(1, 21)]},
    2: {"Car": [f"C{i}" for i in range(19, 37)], "Bike": [f"B{i}" for i in range(21, 41)]},
    3: {"Car": [f"C{i}" for i in range(37, 54)], "Bike": [f"B{i}" for i in range(41, 61)]},
    4: {"Car": [f"C{i}" for i in range(54, 71)], "Bike": [f"B{i}" for i in range(61, 81)]},
}
VALID_SLOTS = {s for floor in FLOORS.values() for group in floor.values() for s in group}
CAR_SLOTS = {s for s in VALID_SLOTS if s.startswith("C")}
BIKE_SLOTS = {s for s in VALID_SLOTS if s.startswith("B")}
PLACES = [
    {"id": "M1", "name": "Phoenix Marketcity", "type": "Mall",
     "address": "Velachery Main Road, Velachery, Chennai"},
    {"id": "M2", "name": "Express Avenue Mall", "type": "Mall",
     "address": "Whites Road, Royapettah, Chennai"},
    {"id": "M3", "name": "VR Chennai", "type": "Mall",
     "address": "Jawaharlal Nehru Road, Anna Nagar, Chennai"},
    {"id": "M4", "name": "Forum Vijaya Mall", "type": "Mall",
     "address": "Vadapalani, Chennai"},
    {"id": "M5", "name": "Ampa Skywalk", "type": "Mall",
     "address": "Nelson Manickam Road, Aminjikarai, Chennai"},
    {"id": "C1", "name": "Sathyam Cinemas", "type": "Cinema",
     "address": "Royapettah, Chennai"},
    {"id": "C2", "name": "PVR INOX Grand Galada", "type": "Cinema",
     "address": "Pallavaram, Chennai"},
    {"id": "C3", "name": "PVR Escape", "type": "Cinema",
     "address": "Express Avenue, Royapettah, Chennai"},
    {"id": "C4", "name": "AGS Cinemas", "type": "Cinema",
     "address": "T. Nagar, Chennai"},
    {"id": "C5", "name": "Rohini Silver Screens", "type": "Cinema",
     "address": "Koyambedu, Chennai"},
    {"id": "C6", "name": "Luxe Cinemas", "type": "Cinema",
     "address": "Phoenix Marketcity, Velachery, Chennai"},
]
PLACE_BY_ID = {place["id"]: place for place in PLACES}
TOTAL_SLOTS_PER_PLACE = len(VALID_SLOTS)

@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, address TEXT NOT NULL,
          vehicle TEXT NOT NULL, vehicle_type TEXT NOT NULL, phone TEXT NOT NULL UNIQUE,
          password_hash TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bookings (
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
          slot TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL, vehicle TEXT NOT NULL,
          date TEXT NOT NULL, time TEXT NOT NULL, duration INTEGER NOT NULL,
          start_time TEXT NOT NULL, end_time TEXT NOT NULL, created_at TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'Active', place_id TEXT, place_type TEXT,
          place_name TEXT, place_address TEXT
        );
        CREATE TABLE IF NOT EXISTS sms_history (
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
          phone TEXT NOT NULL, message TEXT NOT NULL, type TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS place_settings (
          place_id TEXT PRIMARY KEY,
          is_open INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
          opening_time TEXT,
          closing_time TEXT
        );

        CREATE TABLE IF NOT EXISTS place_schedules (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          place_id TEXT NOT NULL,
          schedule_date TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'Closed',
          opening_time TEXT,
          closing_time TEXT,
          UNIQUE(place_id, schedule_date)
        );

        """)
        columns = {row["name"] for row in c.execute("PRAGMA table_info(bookings)")}
        for column in ("place_id", "place_type", "place_name", "place_address"):
            if column not in columns:
                c.execute(f"ALTER TABLE bookings ADD COLUMN {column} TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS idx_bookings_place_slot_time ON bookings(place_id, slot, start_time, end_time)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_bookings_slot_time ON bookings(slot, start_time, end_time)")
        c.executemany(
            "INSERT OR IGNORE INTO place_settings(place_id) VALUES(?)",
            [(place["id"],) for place in PLACES],
        )

init_db()

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def user_dict(row):
    return {"id": row["id"], "name": row["name"], "address": row["address"],
            "vehicle": row["vehicle"], "type": row["vehicle_type"], "phone": row["phone"]}

def booking_dict(row):
    return {k: row[k] for k in ["id","slot","name","phone","vehicle","date","time","duration",
                                 "start_time","end_time","created_at","status","place_id",
                                 "place_type","place_name","place_address"]}

def booking_overlap_exists(conn, place_id, slot, start_iso, end_iso):
    return conn.execute(
        """SELECT 1 FROM bookings
            WHERE place_id=? AND slot=? AND status='Active'
              AND ((start_time < ? AND end_time > ?) OR end_time <= ?)
            LIMIT 1""",
        (place_id, slot, end_iso, start_iso, now_iso()),
    ).fetchone() is not None

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify(error="Please login first."), 401
        return fn(*args, **kwargs)
    return wrapped

def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return jsonify(error="Admin login required."), 401
        return fn(*args, **kwargs)
    return wrapped

@app.get("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")

@app.get("/api/places")
def places():
    with db() as c:
        settings = {
            row["place_id"]: row
            for row in c.execute("SELECT * FROM place_settings").fetchall()
        }
    return jsonify(places=[
        {
            **place,
            "is_open": bool(settings[place["id"]]["is_open"]),
            "opening_time": settings[place["id"]]["opening_time"],
            "closing_time": settings[place["id"]]["closing_time"],
            "car_slots": len(CAR_SLOTS),
            "bike_slots": len(BIKE_SLOTS),
        }
        for place in PLACES
    ])

@app.get("/api/availability")
def availability():
    now = now_iso()
    with db() as c:
        settings = {row["place_id"]: row for row in c.execute("SELECT * FROM place_settings").fetchall()}
        occupied_by_place = {}
        for place in PLACES:
            occupied = c.execute(
                """SELECT DISTINCT slot FROM bookings
                   WHERE place_id=? AND status='Active'""",
                (place["id"],),
            ).fetchall()
            occupied_by_place[place["id"]] = {row["slot"] for row in occupied}

    availability_data = []
    for place in PLACES:
        occupied_slots = occupied_by_place.get(place["id"], set())
        total_slots = TOTAL_SLOTS_PER_PLACE
        place_settings = settings.get(place["id"])
        availability_data.append({
            "id": place["id"],
            "name": place["name"],
            "type": place["type"],
            "address": place["address"],
            "is_open": bool(place_settings["is_open"]) if place_settings is not None else True,
            "opening_time": place_settings["opening_time"] if place_settings is not None else None,
            "closing_time": place_settings["closing_time"] if place_settings is not None else None,
            "total_slots": total_slots,
            "occupied_slots": len(occupied_slots),
            "available_slots": max(0, total_slots - len(occupied_slots)),
            "car_slots": len(CAR_SLOTS),
            "bike_slots": len(BIKE_SLOTS),
        })
    return jsonify(availability=availability_data)

@app.get("/<path:path>")
def static_pages(path):
    if path.endswith((".py", ".db")) or path in ("requirements.txt",):
        return "Not found", 404
    return send_from_directory(BASE_DIR, path)

@app.post("/api/register")
def register():
    d = request.get_json(silent=True) or {}
    name, address = str(d.get("name","")).strip(), str(d.get("address","")).strip()
    vehicle = str(d.get("vehicle","")).strip().upper()
    vtype = str(d.get("type","")).strip().title()
    phone, password = str(d.get("phone","")).strip(), str(d.get("password",""))
    if not all([name,address,vehicle,vtype,phone,password]):
        return jsonify(error="Please fill all the details."), 400
    if vtype not in ("Car","Bike"):
        return jsonify(error="Vehicle type must be Car or Bike."), 400
    if not re.fullmatch(r"[6-9][0-9]{9}", phone):
        return jsonify(error="Enter a valid 10-digit mobile number."), 400
    if len(password) < 6:
        return jsonify(error="Password must contain at least 6 characters."), 400
    try:
        with db() as c:
            c.execute("""INSERT INTO users(name,address,vehicle,vehicle_type,phone,password_hash,created_at)
                         VALUES(?,?,?,?,?,?,?)""",
                      (name,address,vehicle,vtype,phone,generate_password_hash(password),now_iso()))
    except sqlite3.IntegrityError:
        return jsonify(error="This phone number is already registered. Please login."), 409
    return jsonify(message="Account created successfully.")

@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE phone=?", (str(d.get("phone","")).strip(),)).fetchone()
    if not row or not check_password_hash(row["password_hash"], str(d.get("password",""))):
        return jsonify(error="Incorrect mobile number or password."), 401
    session.clear()
    session["user_id"] = row["id"]
    return jsonify(user=user_dict(row))

@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(message="Logged out.")

@app.get("/api/me")
@login_required
def me():
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
    if not row:
        session.clear()
        return jsonify(error="Please login again."), 401
    return jsonify(user=user_dict(row))

@app.put("/api/profile")
@login_required
def update_profile():
    d = request.get_json(silent=True) or {}
    name, address = str(d.get("name","")).strip(), str(d.get("address","")).strip()
    vehicle, vtype = str(d.get("vehicle","")).strip().upper(), str(d.get("type","")).strip().title()
    password = str(d.get("password",""))
    if not all([name,address,vehicle,vtype]) or vtype not in ("Car","Bike"):
        return jsonify(error="Enter name, address, vehicle number and Car/Bike type."), 400
    if password and len(password) < 6:
        return jsonify(error="New password must contain at least 6 characters."), 400
    with db() as c:
        if password:
            c.execute("UPDATE users SET name=?,address=?,vehicle=?,vehicle_type=?,password_hash=? WHERE id=?",
                      (name,address,vehicle,vtype,generate_password_hash(password),session["user_id"]))
        else:
            c.execute("UPDATE users SET name=?,address=?,vehicle=?,vehicle_type=? WHERE id=?",
                      (name,address,vehicle,vtype,session["user_id"]))
        row = c.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
    return jsonify(user=user_dict(row))

@app.get("/api/slots")
@login_required
def slots():
    place_id = request.args.get("place", "").strip().upper()
    place = PLACE_BY_ID.get(place_id)
    if not place:
        return jsonify(error="Select a valid parking location."), 400
    now = now_iso()
    with db() as c:
        c.execute("UPDATE bookings SET status='Completed' WHERE status='Active' AND end_time<=?", (now,))
        rows = c.execute("""SELECT * FROM bookings
            WHERE place_id=? AND status='Active' AND end_time>? ORDER BY start_time""",
                         (place_id, now)).fetchall()
    return jsonify(bookings=[booking_dict(r) for r in rows],
                   floors={str(f): {kind: values for kind, values in data.items()} for f, data in FLOORS.items()},
                   place=place, total_slots=TOTAL_SLOTS_PER_PLACE,
                   car_slots=len(CAR_SLOTS), bike_slots=len(BIKE_SLOTS))

@app.get("/api/bookings")
@login_required
def bookings():
    with db() as c:
        c.execute("UPDATE bookings SET status='Completed' WHERE status='Active' AND end_time<=?", (now_iso(),))
        rows = c.execute("SELECT * FROM bookings WHERE user_id=? ORDER BY created_at DESC", (session["user_id"],)).fetchall()
    return jsonify(bookings=[booking_dict(r) for r in rows])

@app.post("/api/bookings")
@login_required
def create_booking():
    d = request.get_json(silent=True) or {}
    slot = str(d.get("slot","")).strip().upper()
    place_id = str(d.get("place","")).strip().upper()
    place = PLACE_BY_ID.get(place_id)
    requested_vehicle_type = str(d.get("vehicle_type","")).strip().title()
    vehicle = str(d.get("vehicle","")).strip().upper()
    date, time = str(d.get("date","")), str(d.get("time",""))
    try:
        duration = int(d.get("duration",0))
        start = datetime.fromisoformat(date + "T" + time).astimezone()
    except (ValueError, TypeError):
        return jsonify(error="Enter a valid date, time and duration."), 400
    if slot not in VALID_SLOTS:
        return jsonify(error="Please select a valid parking slot."), 400
    if not place:
        return jsonify(error="Please select a valid parking location."), 400
    if not re.fullmatch(r"[A-Z0-9 -]{3,20}", vehicle):
        return jsonify(error="Please enter a valid vehicle number."), 400
    if duration < 1 or duration > 1440:
        return jsonify(error="Parking duration must be between 1 minute and 24 hours."), 400
    if start <= datetime.now().astimezone():
        return jsonify(error="Please select a future date and time."), 400
    end = datetime.fromtimestamp(start.timestamp() + duration*60, start.tzinfo)
    start_iso, end_iso = start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        user = c.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not user:
            return jsonify(error="Please login again."), 401
        place_status = c.execute(
            "SELECT is_open FROM place_settings WHERE place_id=?", (place_id,)
        ).fetchone()
        if not place_status or not place_status["is_open"]:
            return jsonify(error="This location is currently closed and is not accepting bookings."), 409
        vtype = requested_vehicle_type or user["vehicle_type"].title()
        if vtype not in ("Car", "Bike"):
            return jsonify(error="Vehicle type must be Car or Bike."), 400
        if (vtype == "Car" and slot not in CAR_SLOTS) or (vtype == "Bike" and slot not in BIKE_SLOTS):
            return jsonify(error="Please select a valid slot for your vehicle type."), 400
        c.execute("UPDATE bookings SET status='Completed' WHERE status='Active' AND end_time<=?", (now_iso(),))
        if booking_overlap_exists(c, place_id, slot, start_iso, end_iso):
            return jsonify(error="Sorry! This slot is already booked for that time."), 409
        cur = c.execute("""INSERT INTO bookings(
            user_id,slot,name,phone,vehicle,date,time,duration,start_time,end_time,created_at,status,
            place_id,place_type,place_name,place_address)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,'Active',?,?,?,?)""",
            (session["user_id"],slot,user["name"],user["phone"],vehicle,date,time,duration,
             start_iso,end_iso,now_iso(),place_id,place["type"],place["name"],place["address"]))
        c.execute("UPDATE users SET vehicle=? WHERE id=?", (vehicle,session["user_id"]))
        msg = f"ParkEase: Booking confirmed! {place['name']}, Slot: {slot}, Vehicle: {vehicle}, Date: {date}, Time: {time}."
        c.execute("INSERT INTO sms_history(user_id,phone,message,type,created_at) VALUES(?,?,?,?,?)",
                  (session["user_id"],user["phone"],msg,"Booking Confirmation",now_iso()))
        row = c.execute("SELECT * FROM bookings WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify(booking=booking_dict(row)), 201

@app.post("/api/bookings/<int:booking_id>/cancel")
@login_required
def cancel_booking(booking_id):
    with db() as c:
        cur = c.execute("UPDATE bookings SET status='Cancelled' WHERE id=? AND user_id=? AND status='Active'",
                        (booking_id,session["user_id"]))
        if cur.rowcount == 0:
            return jsonify(error="Active booking not found."), 404
        row = c.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
    return jsonify(booking=booking_dict(row))

@app.get("/api/sms")
@login_required
def sms_history():
    with db() as c:
        rows = c.execute("SELECT * FROM sms_history WHERE user_id=? ORDER BY id DESC", (session["user_id"],)).fetchall()
    return jsonify(messages=[dict(r) for r in rows])

@app.delete("/api/sms")
@login_required
def clear_sms():
    with db() as c:
        c.execute("DELETE FROM sms_history WHERE user_id=?", (session["user_id"],))
    return jsonify(message="SMS history cleared.")

@app.post("/api/admin/login")
def admin_login():
    data = request.get_json(silent=True) or {}
    expected_username = os.environ.get("PARKEASE_ADMIN_USERNAME", "admin")
    expected_password = os.environ.get("PARKEASE_ADMIN_PASSWORD", "ParkEase@123")
    username, password = str(data.get("username","")).strip(), str(data.get("password",""))
    if username != expected_username or password != expected_password:
        return jsonify(error="Incorrect admin username or password."), 401
    session.clear()
    session["is_admin"] = True
    session["admin_username"] = username
    return jsonify(message="Admin login successful.", username=username)

@app.post("/api/admin/logout")
@admin_required
def admin_logout():
    session.clear()
    return jsonify(message="Admin logged out.")

@app.get("/api/admin/places")
@admin_required
def admin_places():
    with db() as c:
        settings = {
            row["place_id"]: row
            for row in c.execute("SELECT * FROM place_settings").fetchall()
        }
    return jsonify(places=[
        {
            **place,
            "is_open": bool(settings[place["id"]]["is_open"]),
            "opening_time": settings[place["id"]]["opening_time"],
            "closing_time": settings[place["id"]]["closing_time"],
        }
        for place in PLACES
    ])

@app.put("/api/admin/places/<place_id>")
@admin_required
def update_admin_place(place_id):
    place_id = place_id.strip().upper()
    if place_id not in PLACE_BY_ID:
        return jsonify(error="Select a valid parking location."), 404

    data = request.get_json(silent=True) or {}
    is_open = data.get("is_open")
    opening_time = data.get("opening_time", "")
    closing_time = data.get("closing_time", "")
    time_pattern = r"(?:[01]\d|2[0-3]):[0-5]\d"
    if not isinstance(is_open, bool):
        return jsonify(error="Choose whether this location is open or closed."), 400
    if not isinstance(opening_time, str) or not isinstance(closing_time, str):
        return jsonify(error="Enter valid opening and closing times."), 400
    opening_time = opening_time.strip() or None
    closing_time = closing_time.strip() or None
    if (opening_time is None) != (closing_time is None):
        return jsonify(error="Enter both opening and closing times, or leave both blank."), 400
    if opening_time is not None and (
        not re.fullmatch(time_pattern, opening_time)
        or not re.fullmatch(time_pattern, closing_time)
    ):
        return jsonify(error="Enter valid opening and closing times."), 400

    with db() as c:
        c.execute(
            """UPDATE place_settings
            SET is_open=?, opening_time=?, closing_time=?
            WHERE place_id=?""",
            (int(is_open), opening_time, closing_time, place_id),
        )
        row = c.execute(
            "SELECT * FROM place_settings WHERE place_id=?", (place_id,)
        ).fetchone()
    return jsonify(place={
        **PLACE_BY_ID[place_id],
        "is_open": bool(row["is_open"]),
        "opening_time": row["opening_time"],
        "closing_time": row["closing_time"],
    })


@app.get("/api/admin/schedules")
@admin_required
def get_admin_schedules():
    with db() as c:
        rows = c.execute("""
            SELECT * FROM place_schedules
            ORDER BY schedule_date, place_id
        """).fetchall()

    schedules = []
    for row in rows:
        item = dict(row)
        place = PLACE_BY_ID.get(item["place_id"], {})
        item["place_name"] = place.get("name", item["place_id"])
        item["place_type"] = place.get("type", "")
        schedules.append(item)

    return jsonify(schedules=schedules)



@app.post("/api/admin/schedules")
@admin_required
def save_admin_schedule():
    data = request.get_json(silent=True) or {}

    place_id = str(data.get("place_id", "")).strip().upper()
    schedule_date = str(data.get("date", "")).strip()
    status = str(data.get("status", "")).strip().title()
    opening_time = str(data.get("opening_time", "")).strip()
    closing_time = str(data.get("closing_time", "")).strip()

    if place_id not in PLACE_BY_ID:
        return jsonify(error="Select a valid mall or cinema."), 400

    try:
        datetime.strptime(schedule_date, "%Y-%m-%d")
    except ValueError:
        return jsonify(error="Enter a valid date."), 400

    if status not in ("Open", "Closed"):
        return jsonify(error="Status must be Open or Closed."), 400

    if status == "Open":
        try:
            opening = datetime.strptime(opening_time, "%H:%M")
            closing = datetime.strptime(closing_time, "%H:%M")
        except ValueError:
            return jsonify(error="Enter valid opening and closing times."), 400

        if closing <= opening:
            return jsonify(error="Closing time must be after opening time."), 400
    else:
        opening_time = None
        closing_time = None

    with db() as c:
        c.execute("""
            INSERT INTO place_schedules
                (place_id, schedule_date, status, opening_time, closing_time)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(place_id, schedule_date)
            DO UPDATE SET
                status=excluded.status,
                opening_time=excluded.opening_time,
                closing_time=excluded.closing_time
        """, (place_id, schedule_date, status, opening_time, closing_time))

    return jsonify(
        message="Schedule saved successfully.",
        place=PLACE_BY_ID[place_id]["name"],
        date=schedule_date,
        status=status,
        opening_time=opening_time,
        closing_time=closing_time
    )

@app.get("/api/admin/summary")
@admin_required
def admin_summary():
    current_time = now_iso()
    with db() as c:
        c.execute("UPDATE bookings SET status='Completed' WHERE status='Active' AND end_time<=?", (current_time,))
        users_count = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        active_count = c.execute("SELECT COUNT(*) FROM bookings WHERE status='Active'").fetchone()[0]
        completed_count = c.execute("SELECT COUNT(*) FROM bookings WHERE status='Completed'").fetchone()[0]
        cancelled_count = c.execute("SELECT COUNT(*) FROM bookings WHERE status='Cancelled'").fetchone()[0]
        occupied_count = c.execute("""SELECT COUNT(*) FROM (
            SELECT DISTINCT place_id, slot FROM bookings
            WHERE status='Active' AND place_id IS NOT NULL AND start_time<=? AND end_time>?)""",
            (current_time,current_time)).fetchone()[0]
        total_slots = TOTAL_SLOTS_PER_PLACE * len(PLACES)
    return jsonify(users=users_count, active_bookings=active_count, completed_bookings=completed_count,
                   cancelled_bookings=cancelled_count, occupied_slots=occupied_count,
                   available_slots=max(0,total_slots-occupied_count), total_slots=total_slots,
                   car_slots=len(CAR_SLOTS)*len(PLACES), bike_slots=len(BIKE_SLOTS)*len(PLACES))

@app.get("/api/admin/bookings")
@admin_required
def admin_bookings():
    with db() as c:
        c.execute("UPDATE bookings SET status='Completed' WHERE status='Active' AND end_time<=?", (now_iso(),))
        rows = c.execute("""SELECT b.*, u.address AS user_address FROM bookings b
            JOIN users u ON u.id=b.user_id ORDER BY b.created_at DESC LIMIT 200""").fetchall()
    return jsonify(bookings=[dict(r) for r in rows])

@app.get("/api/admin/users")
@admin_required
def admin_users():
    with db() as c:
        rows = c.execute("""SELECT u.id, u.name, u.address, u.vehicle, u.vehicle_type,
            u.phone, u.created_at, COUNT(b.id) AS booking_count
            FROM users u LEFT JOIN bookings b ON b.user_id=u.id
            GROUP BY u.id ORDER BY u.created_at DESC LIMIT 200""").fetchall()
    return jsonify(users=[dict(r) for r in rows])

@app.get("/api/admin/export/<report>")
@admin_required
def admin_export(report):
    if not report.endswith(".csv"):
        return jsonify(error="Report not found."), 404
    report = report[:-4]
    if report == "bookings":
        headers = ["id", "name", "phone", "place_name", "place_address", "slot", "vehicle",
                   "date", "time", "duration", "status", "created_at"]
        query = """SELECT id,name,phone,place_name,place_address,slot,vehicle,date,time,
            duration,status,created_at FROM bookings ORDER BY created_at DESC"""
    elif report == "users":
        headers = ["id", "name", "phone", "address", "vehicle", "vehicle_type",
                   "booking_count", "created_at"]
        query = """SELECT u.id,u.name,u.phone,u.address,u.vehicle,u.vehicle_type,
            COUNT(b.id) AS booking_count,u.created_at FROM users u
            LEFT JOIN bookings b ON b.user_id=u.id GROUP BY u.id ORDER BY u.created_at DESC"""
    else:
        return jsonify(error="Report not found."), 404

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)
    with db() as c:
        rows = c.execute(query).fetchall()
    for row in rows:
        values = []
        for value in row:
            text = "" if value is None else str(value)
            if text.startswith(("=", "+", "-", "@", "\t", "\r")):
                text = "'" + text
            values.append(text)
        writer.writerow(values)
    return Response(output.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=parkease-{report}.csv"})

if __name__ == "__main__":
    init_db()
    print("ParkEase backend running at http://localhost:5500/...")
    app.run(debug=True)
