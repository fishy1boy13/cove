"""Lists routes: shop/todo tasks on the backend, aisle assignment, and the HTTP side of the shopping helper."""
from datetime import datetime, timedelta, timezone
from .server import ApiError
from . import ingredients as ing, shopping, sheettodo, stockcore

WHICH = ("shop", "todo", "mine")   # mine = the caller's own to-do, stored as list "todo:<user id>"


def _which(req):
    w = req.params["which"]
    if w not in WHICH:
        raise ApiError(404, "unknown list: " + w)
    return w


def _store(req, which):
    """The backend list name behind a URL list name."""
    if which == "mine":
        return "todo:%d" % ((req.user or {}).get("id") or 0)
    return which


def _aisles(db):
    return db.execute("SELECT * FROM aisles ORDER BY sort, id").fetchall()


def _other_aisle(db):
    row = db.execute("SELECT * FROM aisles WHERE lower(name)='other'").fetchone()
    if row is None:
        cur = db.execute("INSERT INTO aisles(name,sort,keywords) VALUES('Other',(SELECT COALESCE(MAX(sort),0)+1 FROM aisles),'')")
        row = db.execute("SELECT * FROM aisles WHERE id=?", (cur.lastrowid,)).fetchone()
    return row


def aisle_for(db, text, rows=None):
    """Aisle for one shop item: the matched product's own aisle wins, then the first
    aisle (by sort) with a keyword that is a word or word-prefix of the item name."""
    rows = _aisles(db) if rows is None else rows
    name = ing.parse_ingredient(text)["name"] or text
    prod = stockcore.find_product(db, name)
    if prod is not None and prod["aisle_id"]:
        for r in rows:
            if r["id"] == prod["aisle_id"]:
                return r
    words = ing.norm_name(name).split()
    for r in rows:
        for kw in (r["keywords"] or "").split(","):
            parts = kw.lower().split()
            if parts and all(any(w == p or w.startswith(p) for w in words) for p in parts):
                return r
    return _other_aisle(db)


def _item(db, task, rows=None):
    item = {"id": task["id"], "content": task["content"], "due": task.get("due")}
    if rows is not None:  # only the shop list is grouped by aisle
        a = aisle_for(db, task["content"], rows)
        item["aisle"], item["aisle_sort"] = a["name"], a["sort"]
    return item


def get_list(req):
    which = _which(req)
    if which == "mine" and sheettodo.applies(req.cfg, req.user):
        try:
            items, note = sheettodo.list_open(req.cfg)
        except Exception as e:
            raise ApiError(502, "Your to-do sheet isn't answering: %s" % e)
        return {"backend": "sheet", "note": note, "items": items}
    tasks = req.backend.list_tasks(_store(req, which))
    if which in ("todo", "mine"):
        tasks.sort(key=lambda t: (t["due"] is None, t["due"] or "", t["content"].lower()))
        return {"backend": req.backend.name, "items": [_item(req.db, t) for t in tasks]}
    rows = _aisles(req.db)
    items = [_item(req.db, t, rows) for t in tasks]
    items.sort(key=lambda i: (i["aisle_sort"], i["content"].lower()))
    return {"backend": req.backend.name, "items": items}


def add(req):
    which = _which(req)
    body = req.json or {}
    names = body.get("names")
    if names is None and body.get("content") is not None:
        names = [body["content"]]
    if isinstance(names, str):
        names = names.split(",")
    if names is None:
        raise ApiError(400, "missing field: names")
    due = body.get("due")
    if which == "mine" and sheettodo.applies(req.cfg, req.user):
        try:
            return {"added": [sheettodo.add(req.cfg, (n or "").strip()) for n in names if (n or "").strip()]}
        except Exception as e:
            raise ApiError(502, "Couldn't reach your to-do sheet: %s" % e)
    rows = _aisles(req.db) if which == "shop" else None
    added = []
    for n in names:
        n = (n or "").strip()
        if n:
            added.append(_item(req.db, req.backend.add_task(_store(req, which), n, due), rows))
    return {"added": added}


def get_done(req):
    """Finished items of any list, newest first."""
    which = _which(req)
    return {"items": req.backend.list_done(_store(req, which))}


def _done_at(req):
    """When the item was ticked. The browser sends `at` so an offline tick keeps its real time;
    anything missing, unreadable or in the future becomes None (= the server's clock)."""
    body = req.json if isinstance(req.json, dict) else {}
    try:
        t = datetime.fromisoformat(body["at"].replace("Z", "+00:00")).astimezone(timezone.utc)
        if t > datetime.now(timezone.utc) + timedelta(minutes=2):
            return None
    except (KeyError, AttributeError, ValueError, OverflowError):
        return None
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def close(req):
    which = _which(req)
    tid = req.params["id"]
    if which == "mine" and sheettodo.applies(req.cfg, req.user):
        try:
            item = next((i for i in sheettodo.list_open(req.cfg)[0] if i["id"] == tid), None)
            sheettodo.close(req.cfg, tid)
        except Exception as e:
            raise ApiError(502, "Couldn't tick that in your to-do sheet: %s" % e)
        if item:  # the sheet only lists open items, so the done list is kept here
            req.backend.record_done(_store(req, which), item["content"], _done_at(req))
        return {"ok": True}
    stocked = None
    if which == "shop" and (req.json or {}).get("stock"):
        task = next((t for t in req.backend.list_tasks("shop") if str(t["id"]) == tid), None)
        if task and (task["content"] or "").strip():
            r = stockcore.quick_add(req.db, task["content"], task_id=int(tid))
            stocked = {k: r[k] for k in ("product_id", "name", "qty", "unit")}
            from . import stock as _stock
            _stock.auto_enrich(req, r.get("product_id"))
            req.db.commit()  # release the write lock: the local backend closes the task on its own connection
    req.backend.close_task(_store(req, which), tid, _done_at(req))
    return {"ok": True, "stocked": stocked} if stocked is not None else {"ok": True}


def reopen(req):
    """Undo a finish mark: the item goes back on its list, and what the tick put in the pantry comes out again."""
    which = _which(req)
    store, tid = _store(req, which), req.params["id"]
    item = next((t for t in req.backend.list_done(store) if t["id"] == tid), None)
    if item is None:
        raise ApiError(404, "that item isn't on the done list any more")
    if which == "mine" and sheettodo.applies(req.cfg, req.user):
        try:
            sheettodo.add(req.cfg, item["content"])
        except Exception as e:
            raise ApiError(502, "Couldn't reach your to-do sheet: %s" % e)
        req.backend.forget_done(store, tid)
        return {"ok": True}
    unstocked = None
    if which == "shop":
        unstocked = stockcore.undo_task_stock(req.db, int(tid))
        req.db.commit()  # release the write lock: the local backend writes on its own connection
    req.backend.reopen_task(store, tid)
    return {"ok": True, "unstocked": unstocked}


def get_aisles(req):
    return [{"id": r["id"], "name": r["name"], "sort": r["sort"], "keywords": r["keywords"]} for r in _aisles(req.db)]


def put_aisles(req):
    body = req.json or []
    if isinstance(body, dict):
        body = body.get("aisles") or []
    if not isinstance(body, list):
        raise ApiError(400, "expected a list of aisles")
    db = req.db
    rows = _aisles(db)
    by_id = {r["id"]: r for r in rows}
    by_name = {r["name"].lower(): r["id"] for r in rows}
    # The fallback aisle always stays; products of deleted aisles move into it.
    if "other" in by_name:
        other = by_id[by_name["other"]]
    else:
        oid = db.execute("INSERT INTO aisles(name,sort,keywords) VALUES('Other',(SELECT COALESCE(MAX(sort),0)+1 FROM aisles),'')").lastrowid
        other = db.execute("SELECT * FROM aisles WHERE id=?", (oid,)).fetchone()
    desired, seen, used = [], set(), set()
    for i, it in enumerate(body):
        name = (it.get("name") or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        aid = it.get("id")
        if aid not in by_id:
            aid = by_name.get(name.lower())
        if aid not in by_id or aid in used or (aid == other["id"] and name.lower() != "other"):
            aid = None  # keep the fallback named Other and never repeat a row
        if aid:
            used.add(aid)
        desired.append((aid, name, it.get("sort", i), it.get("keywords") or ""))
    if "other" not in seen:
        desired.append((other["id"], "Other", other["sort"], other["keywords"]))
    keep = {d[0] for d in desired if d[0]}
    for aid, _r in by_id.items():
        if aid in keep:
            continue
        if db.execute("SELECT 1 FROM products WHERE aisle_id=? LIMIT 1", (aid,)).fetchone():
            db.execute("UPDATE products SET aisle_id=? WHERE aisle_id=?", (other["id"], aid))
        db.execute("DELETE FROM aisles WHERE id=?", (aid,))
    for aid in keep:  # move names aside first so renames cannot hit the UNIQUE constraint
        db.execute("UPDATE aisles SET name=? WHERE id=?", ("\x00tmp%d" % aid, aid))
    for aid, name, sort, kw in desired:
        if aid:
            db.execute("UPDATE aisles SET name=?,sort=?,keywords=? WHERE id=?", (name, sort, kw, aid))
        else:
            db.execute("INSERT INTO aisles(name,sort,keywords) VALUES(?,?,?)", (name, sort, kw))
    return get_aisles(req)


def shopping_low(req):
    existing = [ing.parse_ingredient(t["content"])["name"] for t in req.backend.list_tasks("shop")]
    added, skipped = [], []
    for p in stockcore.low_products(req.db):
        if any(e and ing.names_match(e, p["name"]) for e in existing):
            skipped.append(p["name"])
            continue
        content = ing.fmt_qty(p["need"], p["unit"], p["name"])
        task = req.backend.add_task("shop", content)
        added.append({"content": content, "id": task["id"], "name": p["name"]})
        existing.append(p["name"])
    return {"added": added, "skipped": skipped}


def shopping_add(req):
    body = req.json or {}
    groups = []
    for g in body.get("groups") or []:
        if isinstance(g, (list, tuple)):
            groups.append((g, 1.0))
        else:
            groups.append((g.get("ingredients") or [], g.get("factor") or 1.0))
    return shopping.add_missing(req.db, req.backend, groups,
                                only_missing=bool(body.get("only_missing", True)), source=body.get("source", ""))


ROUTES = [
    ("GET", r"/api/lists/(?P<which>[a-z]+)", get_list),
    ("GET", r"/api/lists/(?P<which>[a-z]+)/done", get_done),
    ("POST", r"/api/lists/(?P<which>[a-z]+)", add),
    ("POST", r"/api/lists/(?P<which>[a-z]+)/(?P<id>[^/]+)/close", close),
    ("POST", r"/api/lists/(?P<which>[a-z]+)/(?P<id>[^/]+)/reopen", reopen),
    ("GET", r"/api/aisles", get_aisles),
    ("PUT", r"/api/aisles", put_aisles),
    ("POST", r"/api/shopping/low", shopping_low),
    ("POST", r"/api/shopping/add", shopping_add),
]
