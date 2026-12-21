"""Chores: repeating household jobs with a who-did-it log. See API.md "Chores"."""
from datetime import date, timedelta
from .server import ApiError

def _today(): return date.today()

def _iso(d): return d.isoformat()

def _date(value, field):
    """Validate an ISO date string (or empty -> None)."""
    if value in (None, ""): return None
    try: return date.fromisoformat(str(value)).isoformat()
    except ValueError: raise ApiError(400, "bad date for %s: %s" % (field, value))

def _interval(value):
    try: n = int(value)
    except (TypeError, ValueError): raise ApiError(400, "interval_days must be a number")
    if n < 1: raise ApiError(400, "interval_days must be at least 1")
    return n

def _days_until(next_due):
    if not next_due: return None
    return (date.fromisoformat(next_due) - _today()).days

def _chore(row):
    du = _days_until(row["next_due"])
    return {"id": row["id"], "name": row["name"], "interval_days": row["interval_days"], "assignee": row["assignee"],
            "last_done": row["last_done"], "next_due": row["next_due"], "notes": row["notes"],
            "overdue": du is not None and du < 0, "days_until": du}

def _body(req):
    body = req.json or {}
    if not isinstance(body, dict): raise ApiError(400, "expected a JSON object")
    return body

def _get(req):
    row = req.db.execute("SELECT * FROM chores WHERE id=?", (int(req.params["id"]),)).fetchone()
    if not row: raise ApiError(404, "chore not found")
    return row

def _row(req, cid):
    return req.db.execute("SELECT * FROM chores WHERE id=?", (cid,)).fetchone()

def list_chores(req):
    rows = req.db.execute("SELECT * FROM chores ORDER BY next_due IS NULL, next_due, name").fetchall()
    out = [_chore(r) for r in rows]
    if req.arg("due") in ("1", "true", "yes"):
        limit = _iso(_today() + timedelta(days=1))
        out = [c for c in out if c["next_due"] and c["next_due"] <= limit]
    return out

def add_chore(req):
    body = _body(req)
    name = str(req.need("name")).strip()
    interval = _interval(body.get("interval_days", 7))
    next_due = _date(body.get("next_due"), "next_due") or _iso(_today() + timedelta(days=interval))
    cur = req.db.execute("INSERT INTO chores(name,interval_days,assignee,next_due,notes) VALUES(?,?,?,?,?)",
                         (name, interval, str(body.get("assignee") or ""), next_due, str(body.get("notes") or "")))
    return _chore(_row(req, cur.lastrowid))

def update_chore(req):
    chore = _get(req)
    body = _body(req)
    fields = {}
    if "name" in body:
        name = str(body["name"] or "").strip()
        if not name: raise ApiError(400, "name cannot be empty")
        fields["name"] = name
    if "interval_days" in body: fields["interval_days"] = _interval(body["interval_days"])
    if "next_due" in body: fields["next_due"] = _date(body["next_due"], "next_due")
    if "last_done" in body: fields["last_done"] = _date(body["last_done"], "last_done")
    if "assignee" in body: fields["assignee"] = str(body["assignee"] or "")
    if "notes" in body: fields["notes"] = str(body["notes"] or "")
    if fields:
        req.db.execute("UPDATE chores SET " + ", ".join(k + "=?" for k in fields) + " WHERE id=?",
                       (*fields.values(), chore["id"]))
    return _chore(_row(req, chore["id"]))

def delete_chore(req):
    chore = _get(req)
    req.db.execute("DELETE FROM chore_log WHERE chore_id=?", (chore["id"],))
    req.db.execute("DELETE FROM chores WHERE id=?", (chore["id"],))
    return {"ok": True}

def done_chore(req):
    chore = _get(req)
    body = _body(req)
    by = str(body.get("by") or chore["assignee"] or "")
    today = _today()
    req.db.execute("UPDATE chores SET last_done=?, next_due=? WHERE id=?",
                   (_iso(today), _iso(today + timedelta(days=chore["interval_days"])), chore["id"]))
    req.db.execute("INSERT INTO chore_log(chore_id,by) VALUES(?,?)", (chore["id"], by))
    return _chore(_row(req, chore["id"]))

def chore_log(req):
    _get(req)
    rows = req.db.execute("SELECT * FROM chore_log WHERE chore_id=? ORDER BY id DESC", (int(req.params["id"]),)).fetchall()
    return [dict(r) for r in rows]

ROUTES = [
    ("GET", r"/api/chores", list_chores),
    ("POST", r"/api/chores", add_chore),
    ("PUT", r"/api/chores/(?P<id>\d+)", update_chore),
    ("DELETE", r"/api/chores/(?P<id>\d+)", delete_chore),
    ("POST", r"/api/chores/(?P<id>\d+)/done", done_chore),
    ("GET", r"/api/chores/(?P<id>\d+)/log", chore_log),
]
