"""Households and who-is-this. There are no passwords or PINs: the app only listens on
127.0.0.1 and is published to the tailnet with `tailscale serve`, which adds the caller's
Tailscale-User-Login / Tailscale-User-Name headers. Those headers are trusted only when the
connection really comes from loopback (server.py stamps x-peer itself), and the person is
registered on first sight. Direct local access (no header) is the user "local".

Users, households and the per-user default household live in one global auth.db; each
household's own data lives in DATA_DIR/fridgepad.db (home) or DATA_DIR/households/<id>.db.
auth_hook turns a request into a (user, household) pair, so every other module only uses
req.db / req.backend. Everyone on the tailnet who can reach the app can use every household.
"""
import pathlib, re, sqlite3, time
from contextlib import contextmanager
from .server import ApiError

HOUSEHOLD_COOKIE = "pad_household"
COOKIE_ATTRS = "SameSite=Lax; Path=/; Max-Age=31536000"
HID_RE = re.compile(r"[a-z0-9_-]{1,40}")
LOOPBACK = ("127.0.0.1", "::1")


@contextmanager
def _adb(app):
    """One auth.db connection per call, committed on success."""
    c = app.authdb()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback(); raise
    finally:
        c.close()

def _body(req):
    b = req.json or {}
    if not isinstance(b, dict): raise ApiError(400, "expected a JSON object")
    return b

def _user_dict(r):
    return {"id": r["id"], "name": r["name"], "role": "admin", "default_household": r["default_household"]}

def _household_dict(r):
    return {"id": r["id"], "name": r["name"]}

def _ids(c):
    return [r["id"] for r in c.execute("SELECT id FROM households ORDER BY id")]

def _set_cookie(req, name, value):
    req.out_headers.append(("Set-Cookie", "%s=%s; %s" % (name, value, COOKIE_ATTRS)))

def _identity(req):
    """(login, display name) from the Tailscale headers, or ("local", "local")."""
    if req.headers.get("x-peer") in LOOPBACK:
        login = (req.headers.get("tailscale-user-login") or "").strip()[:120]
        if login:
            return login, (req.headers.get("tailscale-user-name") or login).strip()[:120]
    return "local", "local"

def _user_for(c, login, display):
    row = c.execute("SELECT * FROM users WHERE name=?", (login,)).fetchone()
    if row is None:
        c.execute("INSERT INTO users(name,pass_hash,salt,role,default_household) VALUES(?,?,?,?,?)",
                  (login, display, "", "admin", "home"))
        row = c.execute("SELECT * FROM users WHERE name=?", (login,)).fetchone()
    return row

def _pick_hid(req, user):
    return (req.headers.get("x-household") or req.cookies.get(HOUSEHOLD_COOKIE)
            or (user or {}).get("default_household") or "home")


# ------------------------------------------------------------------------ hook
def auth_hook(req):
    """Identify the caller from the Tailscale headers and pick the household."""
    if req.path == "/api/health": return
    login, display = _identity(req)
    with _adb(req.app) as c:
        row = _user_for(c, login, display)
        req.user = _user_dict(row); req.user["label"] = row["pass_hash"] or login
        hid = _pick_hid(req, req.user)
        if hid not in _ids(c): raise ApiError(404, "unknown household")
        req.hid = hid


# ----------------------------------------------------------------------- state
def _state(req, hid=None):
    with _adb(req.app) as c:
        houses = [_household_dict(r) for r in c.execute("SELECT * FROM households ORDER BY id")]
        ids = [h["id"] for h in houses]
        hid = hid or _pick_hid(req, req.user)
        if hid not in ids: hid = "home" if "home" in ids else (ids[0] if ids else "home")
        return {"open": False, "user": req.user, "households": houses, "current": hid}

def state(req):
    return _state(req)

def users(req):
    with _adb(req.app) as c:
        return [dict(_user_dict(r), label=r["pass_hash"] or r["name"]) for r in c.execute("SELECT * FROM users ORDER BY id")]

def user_item(req):
    uid = int(req.params["id"])
    body = _body(req)
    with _adb(req.app) as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if row is None: raise ApiError(404, "user not found")
        if "label" in body:
            label = str(body.get("label") or "").strip()
            if not label: raise ApiError(400, "name cannot be empty")
            c.execute("UPDATE users SET pass_hash=? WHERE id=?", (label[:120], uid))
        if "default_household" in body:
            hid = str(body.get("default_household") or "").strip()
            if not c.execute("SELECT 1 FROM households WHERE id=?", (hid,)).fetchone():
                raise ApiError(400, "unknown household: " + hid)
            c.execute("UPDATE users SET default_household=? WHERE id=?", (hid, uid))
        r = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(_user_dict(r), label=r["pass_hash"] or r["name"])


# ------------------------------------------------------------------- households
def households(req):
    if req.method == "GET":
        with _adb(req.app) as c:
            rows = c.execute("SELECT * FROM households ORDER BY id").fetchall()
            return [_household_dict(r) for r in rows]
    body = _body(req)
    hid, name = str(body.get("id") or "").strip(), str(body.get("name") or "").strip()
    if not HID_RE.fullmatch(hid): raise ApiError(400, "household id must be a-z, 0-9, _ or -")
    if not name: raise ApiError(400, "missing field: name")
    with _adb(req.app) as c:
        if c.execute("SELECT 1 FROM households WHERE id=?", (hid,)).fetchone(): raise ApiError(400, "household exists")
        c.execute("INSERT INTO households(id,name) VALUES(?,?)", (hid, name))
        req.app.db(hid).close()   # give the new household its own data file
        return _household_dict(c.execute("SELECT * FROM households WHERE id=?", (hid,)).fetchone())

def _archive_household_db(app, hid):
    d = pathlib.Path(app.cfg["DATA_DIR"]) / "households"
    src = d / (hid + ".db")
    if not src.exists(): return None
    ts = int(time.time())
    while (d / ("%s.deleted-%d.db" % (hid, ts))).exists(): ts += 1
    src.rename(d / ("%s.deleted-%d.db" % (hid, ts)))
    for suffix in ("-wal", "-shm"):
        p = d / (hid + ".db" + suffix)
        if p.exists(): p.rename(d / ("%s.deleted-%d.db%s" % (hid, ts, suffix)))
    return ts

def household_item(req):
    hid = req.params["id"]
    with _adb(req.app) as c:
        if not c.execute("SELECT 1 FROM households WHERE id=?", (hid,)).fetchone(): raise ApiError(404, "household not found")
        if req.method == "DELETE":
            if hid == "home": raise ApiError(400, "cannot delete the home household")
            _archive_household_db(req.app, hid)
            c.execute("DELETE FROM households WHERE id=?", (hid,))
            out = {"ok": True}
        else:
            body, sets, args = _body(req), [], []
            if "name" in body:
                name = str(body.get("name") or "").strip()
                if not name: raise ApiError(400, "name cannot be empty")
                sets.append("name=?"); args.append(name)
            if sets: c.execute("UPDATE households SET " + ",".join(sets) + " WHERE id=?", args + [hid])
            out = _household_dict(c.execute("SELECT * FROM households WHERE id=?", (hid,)).fetchone())
    with req.app._lock: req.app._backends.pop(hid, None)   # drop the cached backend (matters after a delete)
    return out

def household_select(req):
    hid = str(_body(req).get("id") or "").strip()
    with _adb(req.app) as c:
        if not c.execute("SELECT 1 FROM households WHERE id=?", (hid,)).fetchone(): raise ApiError(404, "unknown household")
    _set_cookie(req, HOUSEHOLD_COOKIE, hid)
    return _state(req, hid)


def start(app):
    app.hooks.append(auth_hook)


ROUTES = [
    ("GET",    r"/api/auth/state",              state),
    ("GET",    r"/api/users",                   users),
    ("PUT",    r"/api/users/(?P<id>\d+)",       user_item),
    ("GET",    r"/api/households",              households),
    ("POST",   r"/api/households",              households),
    ("POST",   r"/api/households/select",       household_select),
    ("PUT",    r"/api/households/(?P<id>[a-z0-9_-]+)", household_item),
    ("DELETE", r"/api/households/(?P<id>[a-z0-9_-]+)", household_item),
]
