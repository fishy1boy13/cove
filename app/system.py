"""System endpoints: health, config, settings, export/import, backups, search. See API.md "System"."""
import json, pathlib, sqlite3, threading, time, traceback
from datetime import date, datetime
from .server import ApiError
from . import db as dbmod

VERSION = "0.1.0"

# Every table in db.SCHEMA, parents before children so an import can insert rows with foreign keys on.
TABLES = ["locations", "aisles", "products", "stock", "stock_log", "recipes", "meal_plan", "chores", "chore_log", "tasks", "settings"]

def health(req):
    return {"ok": True, "backend": req.backend.name, "modules": list(req.app.loaded), "version": VERSION}

def config(req):
    return {"backend": req.backend.name, "features": {
        "barcode": True, "scan": True, "recipes": True,
        "meal_plan": True, "chores": True, "stock": True, "backup": True, "search": True, "offline": True}}

def get_settings(req):
    return {r["key"]: r["value"] for r in req.db.execute("SELECT key,value FROM settings ORDER BY key")}

def put_settings(req):
    body = req.json or {}
    if not isinstance(body, dict): raise ApiError(400, "expected a JSON object")
    for k, v in body.items():
        if v is None: req.db.execute("DELETE FROM settings WHERE key=?", (str(k),))
        else: req.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (str(k), str(v)))
    return get_settings(req)

def export_all(req):
    return {t: [dict(r) for r in req.db.execute("SELECT * FROM " + t + " ORDER BY rowid")] for t in TABLES}

def _columns(db, table):
    return {r["name"] for r in db.execute("PRAGMA table_info(%s)" % table)}

def import_all(req):
    body = req.json or {}
    if not isinstance(body, dict): raise ApiError(400, "expected a JSON object")
    dump = body.get("dump")
    if not isinstance(dump, dict): raise ApiError(400, "missing field: dump")
    if body.get("replace") is not True: raise ApiError(400, "replace: true is required")
    db, counts = req.db, {}
    try:
        for t in reversed(TABLES): db.execute("DELETE FROM " + t)
        for t in TABLES:
            rows = dump.get(t) or []
            if not isinstance(rows, list): raise ApiError(400, "dump for %s must be a list" % t)
            cols = _columns(db, t)
            for row in rows:
                if not isinstance(row, dict): raise ApiError(400, "rows in %s must be objects" % t)
                use = {k: v for k, v in row.items() if k in cols}
                if not use: continue
                db.execute("INSERT INTO %s(%s) VALUES(%s)" % (t, ",".join(use), ",".join("?" * len(use))), list(use.values()))
            counts[t] = len(rows)
    except ApiError:
        db.rollback(); raise
    except sqlite3.Error as e:
        db.rollback(); raise ApiError(400, "bad dump: %s" % e)
    return {"ok": True, "imported": counts}

def _prefix(hid): return "fridgepad" if hid in (None, "home") else "fridgepad-" + hid   # home keeps the original file names

def _backup_files(backup_dir, prefix="fridgepad"):
    return sorted(pathlib.Path(backup_dir).glob(prefix + "_*.db"), key=lambda p: p.name)

def make_backup(src, backup_dir, keep=30, prefix="fridgepad"):
    """Copy the open sqlite connection `src` into BACKUP_DIR as <prefix>_DATE_HHMM.db and keep the newest `keep` files of that prefix."""
    d = pathlib.Path(backup_dir); d.mkdir(parents=True, exist_ok=True)
    target = d / ("%s_%s.db" % (prefix, datetime.now().strftime("%Y-%m-%d_%H%M")))
    dst = sqlite3.connect(str(target))
    try: src.backup(dst)
    finally: dst.close()
    files = _backup_files(d, prefix)
    if len(files) > keep:
        for f in files[:-keep]: f.unlink()
    return str(target)

def backup_all(app, hids=None):
    """Back up the given households (default all) plus the accounts database (users and PIN hashes: treat the backup folder as private)."""
    out = []
    for hid in (app.household_ids() if hids is None else hids):
        conn = app.db(hid)
        try: out.append(make_backup(conn, app.cfg["BACKUP_DIR"], prefix=_prefix(hid)))
        finally: conn.close()
    conn = app.authdb()
    try: out.append(make_backup(conn, app.cfg["BACKUP_DIR"], prefix="auth"))
    finally: conn.close()
    return out

def backup(req):
    paths = backup_all(req.app, [req.hid])
    return {"path": paths[0], "paths": paths}

def _has_today(backup_dir, prefix="fridgepad"):
    stamp = "%s_%s_" % (prefix, date.today().isoformat())
    return any(p.name.startswith(stamp) for p in pathlib.Path(backup_dir).glob(prefix + "_*.db"))

def _backup_loop(app):
    while True:
        try:
            todo = [h for h in app.household_ids() if not _has_today(app.cfg["BACKUP_DIR"], _prefix(h))]
            if todo or not _has_today(app.cfg["BACKUP_DIR"], "auth"):
                time.sleep(60)  # don't race the first requests; retry hourly if this fails
                backup_all(app, todo)   # only the households missing today's copy (+ auth)
        except Exception:
            traceback.print_exc()
        time.sleep(3600)

def start(app):
    threading.Thread(target=_backup_loop, args=(app,), name="cove-backup", daemon=True).start()

def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

def _json(value, default):
    try: return json.loads(value) if value else default
    except ValueError: return default

def search(req):
    q = (req.arg("q") or "").strip()
    if not q: return {"recipes": [], "products": [], "tasks": []}
    pat = _like(q)
    recipes = []
    for r in req.db.execute("SELECT id,title,image_url,total_min,servings,tags FROM recipes WHERE title LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' ORDER BY title LIMIT 8", (pat, pat)):
        d = dict(r); d["tags"] = _json(r["tags"], []); recipes.append(d)
    products = [dict(r) for r in req.db.execute(
        "SELECT id,name,unit,barcode,image_url,location_id FROM products WHERE name LIKE ? ESCAPE '\\' OR aliases LIKE ? ESCAPE '\\' OR barcode LIKE ? ESCAPE '\\' ORDER BY name LIMIT 8",
        (pat, pat, pat))]
    tasks = []
    for which in ("shop", "todo", "mine"):
        try: items = req.backend.list_tasks(("todo:%d" % req.user["id"]) if which == "mine" and req.user else which)
        except Exception: continue  # one broken list should not break search
        for t in items:
            if q.lower() in (t.get("content") or "").lower():
                tasks.append({"id": t["id"], "content": t["content"], "due": t.get("due"), "list": which})
    return {"recipes": recipes, "products": products, "tasks": tasks[:8]}

ROUTES = [
    ("GET", r"/api/health", health),
    ("GET", r"/api/config", config),
    ("GET", r"/api/settings", get_settings),
    ("PUT", r"/api/settings", put_settings),
    ("GET", r"/api/export", export_all),
    ("POST", r"/api/import", import_all),
    ("POST", r"/api/backup", backup),
    ("GET", r"/api/search", search),
]
