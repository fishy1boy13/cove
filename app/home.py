"""Home lane: rechargeable batteries and household equipment. See API.md "Home"."""
import base64, binascii, os, re
from datetime import date, timedelta
from .server import ApiError

WARRANTY_SOON_DAYS = 60   # warranty ending within two months counts as an alert
EXPIRING_SOON_DAYS = 5    # same window the stock lane uses
MAX_FILE = 10 * 1024 * 1024
FILE_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt"}
HID_RE = re.compile(r"[a-z0-9_-]{1,40}")   # same rule as App.dbpath_for


# ------------------------------------------------------------------- helpers
def _today(): return date.today()

def _date(value, field):
    """Validate an ISO date (or empty -> None); stored as YYYY-MM-DD."""
    if value in (None, ""): return None
    try: return date.fromisoformat(str(value)).isoformat()
    except ValueError: raise ApiError(400, "bad date for %s: %s" % (field, value))

def _days_until(iso):
    """Days from today to a stored date; None when empty or unparsable."""
    if not iso: return None
    try: return (date.fromisoformat(iso) - _today()).days
    except ValueError: return None

def _days_since(iso):
    """Days from a stored date to today (negative when in the future); None when empty."""
    if not iso: return None
    try: return (_today() - date.fromisoformat(iso)).days
    except ValueError: return None

def _body(req):
    body = req.json or {}
    if not isinstance(body, dict): raise ApiError(400, "expected a JSON object")
    return body

def _hid(req):
    """Household id used in file paths; validated like server.App.dbpath_for."""
    hid = req.hid or "home"
    if not HID_RE.fullmatch(hid): raise ApiError(400, "bad household id")
    return hid


# ----------------------------------------------------------------- batteries
def _interval(value):
    if value in (None, ""): return None
    try: n = int(value)
    except (TypeError, ValueError): raise ApiError(400, "interval_days must be a number")
    if n < 1: raise ApiError(400, "interval_days must be at least 1")
    return n

def _cycles(value):
    try: n = int(value)
    except (TypeError, ValueError): raise ApiError(400, "charge_cycles must be a number")
    if n < 0: raise ApiError(400, "charge_cycles cannot be negative")
    return n

def _battery(row):
    days = _days_since(row["last_charged"])
    interval = row["interval_days"]
    return {"id": row["id"], "name": row["name"], "kind": row["kind"], "location": row["location"],
            "last_charged": row["last_charged"], "charge_cycles": row["charge_cycles"] or 0,
            "interval_days": interval, "notes": row["notes"], "days_since": days,
            "due": interval is not None and (days is None or days >= interval)}

def _battery_row(req, bid):
    row = req.db.execute("SELECT * FROM batteries WHERE id=?", (bid,)).fetchone()
    if not row: raise ApiError(404, "battery not found")
    return row

def batteries(req):
    """GET the list, POST a battery {name, kind?, location?, interval_days?, ...}."""
    if req.method == "GET":
        return [_battery(r) for r in req.db.execute("SELECT * FROM batteries ORDER BY name COLLATE NOCASE, id")]
    body = _body(req)
    name = str(body.get("name") or "").strip()
    if not name: raise ApiError(400, "missing field: name")
    cur = req.db.execute(
        "INSERT INTO batteries(name,kind,location,last_charged,charge_cycles,interval_days,notes) VALUES(?,?,?,?,?,?,?)",
        (name, str(body.get("kind") or ""), str(body.get("location") or ""),
         _date(body.get("last_charged"), "last_charged"), _cycles(body.get("charge_cycles") or 0),
         _interval(body.get("interval_days")), str(body.get("notes") or "")))
    return _battery(_battery_row(req, cur.lastrowid))

def battery_item(req):
    """PUT/DELETE one battery. Delete drops its log rows too (no FK cascade)."""
    row = _battery_row(req, int(req.params["id"]))
    if req.method == "DELETE":
        req.db.execute("DELETE FROM battery_log WHERE battery_id=?", (row["id"],))
        req.db.execute("DELETE FROM batteries WHERE id=?", (row["id"],))
        return {"ok": True}
    body = _body(req)
    fields = {}
    if "name" in body:
        name = str(body["name"] or "").strip()
        if not name: raise ApiError(400, "name cannot be empty")
        fields["name"] = name
    if "kind" in body: fields["kind"] = str(body["kind"] or "")
    if "location" in body: fields["location"] = str(body["location"] or "")
    if "last_charged" in body: fields["last_charged"] = _date(body["last_charged"], "last_charged")
    if "charge_cycles" in body: fields["charge_cycles"] = _cycles(body["charge_cycles"])
    if "interval_days" in body: fields["interval_days"] = _interval(body["interval_days"])
    if "notes" in body: fields["notes"] = str(body["notes"] or "")
    if fields:
        req.db.execute("UPDATE batteries SET " + ", ".join(k + "=?" for k in fields) + " WHERE id=?",
                       (*fields.values(), row["id"]))
    return _battery(_battery_row(req, row["id"]))

def charge_battery(req):
    """A charge today: last_charged=today, one more cycle, one log row."""
    row = _battery_row(req, int(req.params["id"]))
    note = str(_body(req).get("note") or "")
    req.db.execute("UPDATE batteries SET last_charged=?, charge_cycles=COALESCE(charge_cycles,0)+1 WHERE id=?",
                   (_today().isoformat(), row["id"]))
    req.db.execute("INSERT INTO battery_log(battery_id,note) VALUES(?,?)", (row["id"], note))
    return _battery(_battery_row(req, row["id"]))

def battery_log(req):
    row = _battery_row(req, int(req.params["id"]))
    rows = req.db.execute("SELECT * FROM battery_log WHERE battery_id=? ORDER BY id DESC", (row["id"],))
    return [dict(r) for r in rows]


# ----------------------------------------------------------------- equipment
def _equipment(row):
    days = _days_until(row["warranty_until"])
    return {"id": row["id"], "name": row["name"], "location": row["location"], "model": row["model"],
            "serial": row["serial"], "purchased": row["purchased"], "warranty_until": row["warranty_until"],
            "warranty_days_left": days, "warranty_soon": days is not None and 0 <= days <= WARRANTY_SOON_DAYS,
            "notes": row["notes"], "manual_url": row["manual_url"], "file": row["file"]}

def _equipment_row(req, eid):
    row = req.db.execute("SELECT * FROM equipment WHERE id=?", (eid,)).fetchone()
    if not row: raise ApiError(404, "equipment not found")
    return row

def equipment(req):
    """GET the list, POST equipment {name, location?, model?, serial?, purchased?, warranty_until?, ...}."""
    if req.method == "GET":
        return [_equipment(r) for r in req.db.execute("SELECT * FROM equipment ORDER BY name COLLATE NOCASE, id")]
    body = _body(req)
    name = str(body.get("name") or "").strip()
    if not name: raise ApiError(400, "missing field: name")
    cur = req.db.execute(
        "INSERT INTO equipment(name,location,model,serial,purchased,warranty_until,notes,manual_url) VALUES(?,?,?,?,?,?,?,?)",
        (name, str(body.get("location") or ""), str(body.get("model") or ""), str(body.get("serial") or ""),
         _date(body.get("purchased"), "purchased"), _date(body.get("warranty_until"), "warranty_until"),
         str(body.get("notes") or ""), str(body.get("manual_url") or "")))
    return _equipment(_equipment_row(req, cur.lastrowid))

def _remove_file(req, url):
    """Delete a stored /files/... path, but only inside DATA_DIR/files (never trust the DB value)."""
    if not url or not url.startswith("/files/"): return
    root = os.path.realpath(os.path.join(req.cfg["DATA_DIR"], "files"))
    path = os.path.realpath(os.path.join(root, url[len("/files/"):]))
    if path == root or not path.startswith(root + os.sep): return
    try: os.remove(path)
    except OSError: pass

def equipment_item(req):
    """PUT/DELETE one equipment row; deleting also removes its uploaded file."""
    row = _equipment_row(req, int(req.params["id"]))
    if req.method == "DELETE":
        req.db.execute("DELETE FROM equipment WHERE id=?", (row["id"],))
        _remove_file(req, row["file"])
        return {"ok": True}
    body = _body(req)
    fields = {}
    if "name" in body:
        name = str(body["name"] or "").strip()
        if not name: raise ApiError(400, "name cannot be empty")
        fields["name"] = name
    for key in ("location", "model", "serial", "notes", "manual_url"):
        if key in body: fields[key] = str(body[key] or "")
    for key in ("purchased", "warranty_until"):
        if key in body: fields[key] = _date(body[key], key)
    if fields:
        req.db.execute("UPDATE equipment SET " + ", ".join(k + "=?" for k in fields) + " WHERE id=?",
                       (*fields.values(), row["id"]))
    return _equipment(_equipment_row(req, row["id"]))

def equipment_file(req):
    """Upload a manual/photo as base64: DATA_DIR/files/<hid>/equipment/<id>-<safe name>."""
    row = _equipment_row(req, int(req.params["id"]))
    body = _body(req)
    filename = str(body.get("filename") or "").strip()
    if not filename: raise ApiError(400, "missing field: filename")
    data = body.get("data_base64")
    if not isinstance(data, str) or not data: raise ApiError(400, "missing field: data_base64")
    name = "%d-%s" % (row["id"], re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:80])
    if os.path.splitext(name)[1].lower() not in FILE_EXTS:
        raise ApiError(400, "file type not allowed (pdf, png, jpg, jpeg, webp, txt)")
    if len(data) > MAX_FILE * 4 // 3 + 4: raise ApiError(413, "file too large (10 MB max)")
    try: raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError): raise ApiError(400, "bad base64 data")
    if len(raw) > MAX_FILE: raise ApiError(413, "file too large (10 MB max)")
    hid = _hid(req)
    folder = os.path.join(req.cfg["DATA_DIR"], "files", hid, "equipment")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(folder):  # belt and braces
        raise ApiError(400, "bad filename")
    with open(path, "wb") as f: f.write(raw)
    url = "/files/%s/equipment/%s" % (hid, name)
    req.db.execute("UPDATE equipment SET file=? WHERE id=?", (url, row["id"]))
    if row["file"] and row["file"] != url: _remove_file(req, row["file"])
    return _equipment(_equipment_row(req, row["id"]))


# -------------------------------------------------------------------- alerts
def alerts(req):
    """Header badge: due batteries, soon-expiring warranties and cheap SQL counts."""
    today, soon = _today(), (_today() + timedelta(days=EXPIRING_SOON_DAYS))
    counts = req.db.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM chores WHERE next_due IS NOT NULL AND next_due <= ?) AS chores_due,"
        " (SELECT COUNT(DISTINCT p.id) FROM products p JOIN stock s ON s.product_id=p.id"
        "   WHERE s.qty>0 AND s.best_before IS NOT NULL AND s.best_before <= ?) AS expiring_products,"
        " (SELECT COUNT(*) FROM products p WHERE p.min_stock>0"
        "   AND (SELECT COALESCE(SUM(qty),0) FROM stock s WHERE s.product_id=p.id) < p.min_stock) AS low_products",
        (today.isoformat(), soon.isoformat())).fetchone()
    batteries_due = [_battery(r) for r in req.db.execute(
        "SELECT * FROM batteries WHERE interval_days IS NOT NULL ORDER BY name COLLATE NOCASE, id")]
    batteries_due = [b for b in batteries_due if b["due"]]
    warranty_end = (_today() + timedelta(days=WARRANTY_SOON_DAYS)).isoformat()
    warranties = [_equipment(r) for r in req.db.execute(
        "SELECT * FROM equipment WHERE warranty_until IS NOT NULL AND warranty_until >= ? AND warranty_until <= ?"
        " ORDER BY warranty_until", (today.isoformat(), warranty_end))]
    total = len(batteries_due) + len(warranties) + counts["chores_due"] + counts["expiring_products"] + counts["low_products"]
    return {"batteries_due": batteries_due, "warranties": warranties, "chores_due": counts["chores_due"],
            "expiring_products": counts["expiring_products"], "low_products": counts["low_products"], "total": total}


ROUTES = [
    ("GET", r"/api/batteries", batteries),
    ("POST", r"/api/batteries", batteries),
    ("PUT", r"/api/batteries/(?P<id>\d+)", battery_item),
    ("DELETE", r"/api/batteries/(?P<id>\d+)", battery_item),
    ("POST", r"/api/batteries/(?P<id>\d+)/charge", charge_battery),
    ("GET", r"/api/batteries/(?P<id>\d+)/log", battery_log),
    ("GET", r"/api/equipment", equipment),
    ("POST", r"/api/equipment", equipment),
    ("PUT", r"/api/equipment/(?P<id>\d+)", equipment_item),
    ("DELETE", r"/api/equipment/(?P<id>\d+)", equipment_item),
    ("POST", r"/api/equipment/(?P<id>\d+)/file", equipment_file),
    ("GET", r"/api/home/alerts", alerts),
]
