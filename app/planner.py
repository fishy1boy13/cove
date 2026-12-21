"""Meal plan: 7-day view, week copy, suggestions, shopping and cooking. The meal_plan table is the only source of truth.
One dinner per date: adding a second dinner replaces the first (other slots allow several meals).
"""
import json
from datetime import date, timedelta
from . import ingredients as ing, stockcore
from .server import ApiError

SLOTS = ["breakfast", "lunch", "dinner", "snack"]

def _today(): return date.today().isoformat()

def _check_date(s):
    try: date.fromisoformat(str(s))
    except (TypeError, ValueError): raise ApiError(400, "bad date: %s" % s)
    return str(s)

def _check_slot(s):
    if s not in SLOTS: raise ApiError(400, "bad slot: %s" % s)

# --- rows and serialization -------------------------------------------------

def _recipe_brief(db, rid):
    r = db.execute("SELECT id,title,image_url,total_min FROM recipes WHERE id=?", (rid,)).fetchone()
    return dict(r) if r else None

def _recipe_row(db, rid):
    return db.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone()

def _meal_dict(db, r):
    m = {"id": r["id"], "date": r["date"], "slot": r["slot"], "recipe_id": r["recipe_id"],
         "title": r["title"], "servings": r["servings"], "note": r["note"], "done": bool(r["done"])}
    if r["recipe_id"]:
        rec = _recipe_brief(db, r["recipe_id"])
        if rec:
            m["recipe"] = rec
            m["title"] = m["title"] or rec["title"]
    return m

def _meal(db, mid):
    r = db.execute("SELECT * FROM meal_plan WHERE id=?", (mid,)).fetchone()
    return _meal_dict(db, r) if r else None

def _insert(db, date_, slot, recipe_id, title, servings, note, done=0):
    cur = db.execute("INSERT INTO meal_plan(date,slot,recipe_id,title,servings,note,done) VALUES(?,?,?,?,?,?,?)",
                     (date_, slot, recipe_id, title, servings, note, done))
    return cur.lastrowid

def _drop_dinner(db, date_):
    """A date holds one dinner: delete the existing one before a new dinner goes in."""
    db.execute("DELETE FROM meal_plan WHERE date=? AND slot='dinner'", (date_,))

# --- plan CRUD --------------------------------------------------------------

def get_plan(req):
    start = _check_date(req.arg("start") or _today())
    try: days = int(req.arg("days", 7))
    except (TypeError, ValueError): raise ApiError(400, "bad days")
    days = max(1, min(days, 366))
    d0 = date.fromisoformat(start)
    dates = [(d0 + timedelta(days=i)).isoformat() for i in range(days)]
    rows = req.db.execute("SELECT * FROM meal_plan WHERE date>=? AND date<? ORDER BY date,id",
                          (dates[0], (d0 + timedelta(days=days)).isoformat())).fetchall()
    by_date = {d: [] for d in dates}
    for r in rows: by_date.setdefault(r["date"], []).append(r)
    out = []
    for d in dates:
        meals = [_meal_dict(req.db, r) for r in by_date.get(d, [])]
        meals.sort(key=lambda m: (SLOTS.index(m["slot"]) if m["slot"] in SLOTS else len(SLOTS), m["id"]))
        out.append({"date": d, "meals": meals})
    return {"start": dates[0], "days": out}

def create(req):
    b = req.json or {}
    if not b.get("date"): raise ApiError(400, "missing field: date")
    date_ = _check_date(b["date"])
    slot = b.get("slot") or "dinner"
    _check_slot(slot)
    rid = b.get("recipe_id")
    title = (b.get("title") or "").strip()
    if rid:
        rec = _recipe_brief(req.db, int(rid))
        if not rec: raise ApiError(404, "recipe not found")
        rid, title = rec["id"], title or rec["title"]
    if not title: raise ApiError(400, "missing field: title")
    if slot == "dinner": _drop_dinner(req.db, date_)
    mid = _insert(req.db, date_, slot, rid, title, b.get("servings"), b.get("note") or "")
    return _meal(req.db, mid)

def update(req):
    mid = int(req.params["id"])
    r = req.db.execute("SELECT * FROM meal_plan WHERE id=?", (mid,)).fetchone()
    if not r: raise ApiError(404, "meal not found")
    b = req.json or {}
    date_ = _check_date(b.get("date", r["date"]))
    slot = b.get("slot", r["slot"])
    _check_slot(slot)
    rid = r["recipe_id"]
    if "recipe_id" in b:
        rid = int(b["recipe_id"]) if b.get("recipe_id") else None
        if rid and not _recipe_brief(req.db, rid): raise ApiError(404, "recipe not found")
    title = (b.get("title", r["title"]) or "").strip()
    if rid and not title: title = _recipe_brief(req.db, rid)["title"]
    if not title: raise ApiError(400, "missing field: title")
    servings = b.get("servings", r["servings"])
    note = b.get("note", r["note"])
    req.db.execute("UPDATE meal_plan SET date=?,slot=?,recipe_id=?,title=?,servings=?,note=? WHERE id=?",
                   (date_, slot, rid, title, servings, note, mid))
    return _meal(req.db, mid)

def delete(req):
    mid = int(req.params["id"])
    r = req.db.execute("SELECT * FROM meal_plan WHERE id=?", (mid,)).fetchone()
    if not r: raise ApiError(404, "meal not found")
    req.db.execute("DELETE FROM meal_plan WHERE id=?", (mid,))
    return {"ok": True}

def done(req):
    mid = int(req.params["id"])
    r = req.db.execute("SELECT * FROM meal_plan WHERE id=?", (mid,)).fetchone()
    if not r: raise ApiError(404, "meal not found")
    result = {}
    if r["recipe_id"]:
        from . import recipes  # other lane; imported here so a missing module never breaks the plan routes
        result = recipes.cook(req.db, r["recipe_id"], r["servings"], ref="plan:%d" % mid) or {}
    req.db.execute("UPDATE meal_plan SET done=1 WHERE id=?", (mid,))
    return result

# --- shopping ---------------------------------------------------------------

def _ingredient_list(raw):
    try: items = json.loads(raw or "[]")
    except ValueError: return []
    out = []
    for it in items:
        if isinstance(it, str): it = ing.parse_ingredient(it)
        if isinstance(it, dict) and it.get("name"): out.append(it)
    return out

def shop(req):
    b = req.json or {}
    if not b.get("start"): raise ApiError(400, "missing field: start")
    start = _check_date(b["start"])
    try: days = int(b.get("days") or 7)
    except (TypeError, ValueError): raise ApiError(400, "bad days")
    end = (date.fromisoformat(start) + timedelta(days=max(1, days))).isoformat()
    groups = []
    for m in req.db.execute("SELECT * FROM meal_plan WHERE date>=? AND date<? AND recipe_id IS NOT NULL ORDER BY date,id", (start, end)).fetchall():
        r = _recipe_row(req.db, m["recipe_id"])
        if not r: continue
        factor = (m["servings"] / r["servings"]) if m["servings"] and r["servings"] else 1
        ings = _ingredient_list(r["ingredients"])
        if ings: groups.append((ings, factor))
    from . import shopping  # other lane; imported here so a missing module never breaks the plan routes
    return shopping.add_missing(req.db, req.backend, groups, only_missing=b.get("only_missing", True), source="plan")

# --- week copy --------------------------------------------------------------

def copy_week(req):
    b = req.json or {}
    if not b.get("from") or not b.get("to"): raise ApiError(400, "missing field: from/to")
    src = date.fromisoformat(_check_date(b["from"]))
    dst = date.fromisoformat(_check_date(b["to"]))
    if src == dst: return {"copied": 0}
    rows = req.db.execute("SELECT * FROM meal_plan WHERE date>=? AND date<? ORDER BY date,id",
                          (src.isoformat(), (src + timedelta(days=7)).isoformat())).fetchall()
    copied = 0
    for r in rows:
        d = (dst + timedelta(days=(date.fromisoformat(r["date"]) - src).days)).isoformat()
        if r["slot"] == "dinner": _drop_dinner(req.db, d)
        _insert(req.db, d, r["slot"], r["recipe_id"], r["title"], r["servings"], r["note"])
        copied += 1
    return {"copied": copied}

# --- suggestions ------------------------------------------------------------

def _expiring_days(db, name, today, horizon):
    """Days until the first best-before date of stock for `name` within `horizon`, else None."""
    p = stockcore.find_product(db, name)
    if not p: return None
    days = None
    for e in db.execute("SELECT best_before FROM stock WHERE product_id=? AND qty>0 AND best_before IS NOT NULL AND best_before != ''", (p["id"],)):
        try: d = date.fromisoformat(e["best_before"])
        except ValueError: continue
        if d > horizon: continue
        n = (d - today).days
        if days is None or n < days: days = n
    return days

def _recent_recipe_ids(db, cutoff):
    ids = set()
    for r in db.execute("SELECT ref FROM stock_log WHERE action='consume' AND ref LIKE 'recipe:%' AND ts >= ?", (cutoff,)):
        try: ids.add(int(r["ref"].split(":", 1)[1]))
        except (ValueError, IndexError): pass
    for r in db.execute("SELECT DISTINCT recipe_id FROM meal_plan WHERE done=1 AND recipe_id IS NOT NULL AND date >= ?", (cutoff,)):
        ids.add(r["recipe_id"])
    return ids

def _summary(r, have, total):
    def j(v):
        try: return json.loads(v or "[]")
        except ValueError: return []
    return {"id": r["id"], "title": r["title"], "image_url": r["image_url"], "tags": j(r["tags"]),
            "categories": j(r["categories"]), "rating": r["rating"], "favorite": bool(r["favorite"]),
            "total_min": r["total_min"], "servings": r["servings"], "have": have, "total": total}

def suggest(req):
    try: limit = max(1, int(req.arg("limit", 5)))
    except (TypeError, ValueError): raise ApiError(400, "bad limit")
    today = date.today()
    horizon = today + timedelta(days=5)
    recent = _recent_recipe_ids(req.db, (today - timedelta(days=7)).isoformat())
    out = []
    for r in req.db.execute("SELECT * FROM recipes").fetchall():
        ings = _ingredient_list(r["ingredients"])
        have, missing, expiring, missing_names = 0, 0, [], []
        for i in ings:
            c = stockcore.check_ingredient(req.db, i, 1.0)
            if c["status"] == "have":
                have += 1
                d = _expiring_days(req.db, i["name"], today, horizon)
                if d is not None: expiring.append((d, i["name"]))
            else:
                missing += 1; missing_names.append(i["name"])
        if missing > 1: continue
        expiring.sort()
        score = have + 3 * len(expiring) - (5 if r["id"] in recent else 0)
        parts = []
        if expiring:
            d, name = expiring[0]
            when = "expired" if d < 0 else ("expires today" if d == 0 else "expires in %d day%s" % (d, "" if d == 1 else "s"))
            parts.append("uses %s (%s)" % (name, when))
        elif have: parts.append("can make now")
        if missing_names: parts.append("missing %s" % missing_names[0])
        if r["id"] in recent: parts.append("cooked recently")
        out.append({"recipe": _summary(r, have, have + missing), "score": score, "reason": "; ".join(parts) or "ready to cook"})
    out.sort(key=lambda x: (-x["score"], x["recipe"]["title"].lower()))
    return out[:limit]

ROUTES = [
    ("GET", r"/api/plan", get_plan),
    ("POST", r"/api/plan", create),
    ("POST", r"/api/plan/shop", shop),
    ("POST", r"/api/plan/copy-week", copy_week),
    ("GET", r"/api/plan/suggest", suggest),
    ("POST", r"/api/plan/(?P<id>\d+)/done", done),
    ("PUT", r"/api/plan/(?P<id>\d+)", update),
    ("DELETE", r"/api/plan/(?P<id>\d+)", delete),
]
