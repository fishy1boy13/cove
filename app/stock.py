"""Stock lane: locations, products, batches, barcode lookup, scan, expiring, history.
The data layer lives in stockcore; this module is only the HTTP surface plus small
batch helpers (open/transfer/adjust) that stockcore does not provide."""
import json, re, sqlite3
from datetime import date, timedelta
from .server import ApiError
from . import catalog
from . import stockcore as sc
from . import ingredients as ing

EXPIRING_SOON_DAYS = 5


# ---------------------------------------------------------------- small helpers
def _today(): return date.today()

def _iso_today(): return _today().isoformat()

def _num(v, field="qty"):
    try: return float(v)
    except (TypeError, ValueError): raise ApiError(400, "bad number: " + field)

def _int(v, field="id"):
    try: return int(v)
    except (TypeError, ValueError): raise ApiError(400, "bad id: " + field)

def _opt_int(v):
    return None if v in (None, "") else _int(v)

def _arg_int(req, name, default):
    v = req.arg(name)
    return default if v in (None, "") else _int(v, name)

def _digits(code): return "".join(ch for ch in str(code or "") if ch.isdigit())

def _day(iso):
    """Parse a stored YYYY-MM-DD date; None when the value is empty or odd."""
    try: return date.fromisoformat((iso or "")[:10])
    except ValueError: return None

def _product(req, pid):
    p = sc.get_product(req.db, _int(pid))
    if not p: raise ApiError(404, "product not found")
    return p

def _refresh(db, pid): return sc.get_product(db, pid)

def _location_name(db, lid):
    if lid is None: return None
    r = db.execute("SELECT name FROM locations WHERE id=?", (lid,)).fetchone()
    return r["name"] if r else None

def _check_location(db, lid):
    if lid is not None and not db.execute("SELECT 1 FROM locations WHERE id=?", (lid,)).fetchone():
        raise ApiError(400, "unknown location")
    return lid


# ------------------------------------------------------------------- locations
def _loc_dict(r):
    return {"id": r["id"], "name": r["name"], "is_freezer": bool(r["is_freezer"]), "sort": r["sort"]}

def locations(req):
    """GET the list, POST a new location {name, is_freezer?, sort?}."""
    db = req.db
    if req.method == "GET":
        return [_loc_dict(r) for r in db.execute("SELECT * FROM locations ORDER BY sort, name")]
    body = req.json or {}
    name = (body.get("name") or "").strip()
    if not name: raise ApiError(400, "missing field: name")
    sort = body.get("sort")
    if sort is None: sort = (db.execute("SELECT COALESCE(MAX(sort),-1)+1 FROM locations").fetchone()[0])
    try:
        cur = db.execute("INSERT INTO locations(name,is_freezer,sort) VALUES(?,?,?)", (name, 1 if body.get("is_freezer") else 0, _int(sort, "sort")))
    except sqlite3.IntegrityError: raise ApiError(400, "location name exists")
    return _loc_dict(db.execute("SELECT * FROM locations WHERE id=?", (cur.lastrowid,)).fetchone())

def location_item(req):
    """PUT/DELETE one location. Deleting keeps products/entries but clears their location."""
    db = req.db
    lid = _int(req.params["id"])
    row = db.execute("SELECT * FROM locations WHERE id=?", (lid,)).fetchone()
    if not row: raise ApiError(404, "location not found")
    if req.method == "DELETE":
        db.execute("UPDATE products SET location_id=NULL WHERE location_id=?", (lid,))
        db.execute("UPDATE stock SET location_id=NULL WHERE location_id=?", (lid,))
        db.execute("DELETE FROM locations WHERE id=?", (lid,))
        return {"ok": True}
    body = req.json or {}
    sets, args = [], []
    if "name" in body:
        name = (body.get("name") or "").strip()
        if not name: raise ApiError(400, "name cannot be empty")
        sets.append("name=?"); args.append(name)
    if "is_freezer" in body: sets.append("is_freezer=?"); args.append(1 if body.get("is_freezer") else 0)
    if "sort" in body: sets.append("sort=?"); args.append(_int(body.get("sort"), "sort"))
    if sets:
        try: db.execute("UPDATE locations SET " + ",".join(sets) + " WHERE id=?", args + [lid])
        except sqlite3.IntegrityError: raise ApiError(400, "location name exists")
    return _loc_dict(db.execute("SELECT * FROM locations WHERE id=?", (lid,)).fetchone())


# -------------------------------------------------------------------- products
def _entry_dict(e):
    return {"id": e["id"], "qty": e["qty"], "best_before": e["best_before"], "location_id": e["location_id"],
            "opened": bool(e["opened"]), "purchased": e["purchased"], "price": e["price"]}

def _entries(db, pid, only_unopened=False):
    sql = "SELECT * FROM stock WHERE product_id=? AND qty>0"
    if only_unopened: sql += " AND opened=0"
    return db.execute(sql + " ORDER BY best_before IS NULL, best_before, id", (pid,)).fetchall()

_THUMB_RE = re.compile(r"^(/?.*/)?([^/.]+)\.(jpe?g|webp|png)$", re.I)


def _thumb(url):
    """Local thumbnail url for a stored image ('/img/products/3.jpg' -> '/img/products/3.t.jpg')."""
    m = _THUMB_RE.match(url or "")
    return (m.group(1) or "") + m.group(2) + ".t." + m.group(3) if m else ""


def _missing(p):
    """Which details a product still lacks (for the Needs details list)."""
    out = []
    if not (p["image_url"] or "").strip(): out.append("photo")
    if not (p["brand"] or "").strip(): out.append("brand")
    if not (p["size_text"] or "").strip(): out.append("package size")
    if not (p["serving_size"] or "").strip(): out.append("serving size")
    if (p["nutrition"] or "{}") in ("", "{}"): out.append("nutrition")
    if p["aisle_id"] is None: out.append("type")
    return out


def _product_dict(db, p):
    """List shape: batches folded into qty/flags and an entry count."""
    rows = _entries(db, p["id"])
    qty = sum(e["qty"] for e in rows)
    bbs = [e["best_before"] for e in rows if e["best_before"]]
    today, soon = _iso_today(), (_today() + timedelta(days=EXPIRING_SOON_DAYS)).isoformat()
    min_stock = p["min_stock"] or 0
    aisle = db.execute("SELECT name FROM aisles WHERE id=?", (p["aisle_id"],)).fetchone() if p["aisle_id"] else None
    return {"id": p["id"], "name": p["name"], "unit": p["unit"], "location_id": p["location_id"],
            "location": _location_name(db, p["location_id"]), "qty": qty, "min_stock": min_stock,
            "low": min_stock > 0 and qty < min_stock - 1e-9,
            "next_expiry": min(bbs) if bbs else None,
            "expired": any(bb < today for bb in bbs),
            "expiring_soon": any(today <= bb <= soon for bb in bbs),
            "entries": len(rows), "barcode": p["barcode"], "aisle_id": p["aisle_id"], "image_url": p["image_url"],
            "item": p["item"] or "", "brand": p["brand"] or "", "size_text": p["size_text"] or "",
            "image_credit": p["image_credit"] or "", "thumb_url": _thumb(p["image_url"]),
            "serving_size": p["serving_size"] or "", "nutrition": _json_obj(p["nutrition"]),
            "missing": _missing(p), "details_ok": bool(p["details_ok"]),
            "type_id": p["aisle_id"], "type": aisle["name"] if aisle else None}


def _json_obj(v):
    try:
        d = json.loads(v) if isinstance(v, str) else v
        return d if isinstance(d, dict) else {}
    except ValueError: return {}


def recipes_using(db, p):
    """Recipes whose ingredients are this product (its name, item or aliases): id, title, image_url."""
    labels = [l for l in [p["name"], p["item"] or ""] + [a for a in (p["aliases"] or "").split(",")] if l and l.strip()]
    out = []
    for r in db.execute("SELECT id,title,image_url,ingredients FROM recipes ORDER BY title"):
        try: items = json.loads(r["ingredients"] or "[]")
        except ValueError: continue
        for i in items:
            nm = (i.get("name") or "") if isinstance(i, dict) else str(i)
            if nm and any(ing.names_match(l, nm) for l in labels):
                out.append({"id": r["id"], "title": r["title"], "image_url": r["image_url"] or "",
                            "thumb_url": _thumb(r["image_url"])}); break
    return out

def _serialize(db, p, with_log=False):
    """Single-product shape: the list fields with `entries` as full batch rows."""
    d = _product_dict(db, p)
    d["entries"] = [_entry_dict(e) for e in _entries(db, p["id"])]
    d["recipes"] = recipes_using(db, p)
    if with_log: d["log"] = _log_rows(db, p["id"], 30)
    return d

def _matches(p, q):
    q = q.lower().strip()
    if not q: return True
    hay = " ".join([p["name"] or "", p["aliases"] or "", p["barcode"] or ""]).lower()
    if q in hay: return True
    d = _digits(q)
    return bool(d) and d in _digits(p["barcode"] or "")

def _in_location(db, p, loc):
    if p["location_id"] == loc: return True
    return bool(db.execute("SELECT 1 FROM stock WHERE product_id=? AND location_id=? LIMIT 1", (p["id"], loc)).fetchone())

def _group_name(d, group):
    if group == "type": return d["type"] or "Other"
    if group == "item": return d["item"] or d["name"]
    if group == "brand": return d["brand"] or ""
    if group == "location": return d["location"] or ""
    return ""


def _list_key(p, d, sort, aisle_sort):
    item, brand, name = (d["item"] or "").lower(), (d["brand"] or "").lower(), (d["name"] or "").lower()
    if sort == "type": return (aisle_sort.get(p["aisle_id"], 10 ** 6), item, brand, name)
    if sort == "item": return (item, brand, name)
    if sort == "brand": return (brand, item, name)
    if sort == "expiry": return (d["next_expiry"] is None, d["next_expiry"] or "", name)
    if sort == "qty": return (d["qty"], name)
    return (name,)


def _group_rank(p, d, group, aisle_sort):
    """Sort prefix while grouping: type in aisle order, the others alphabetically."""
    if group == "type": return (aisle_sort.get(p["aisle_id"], 10 ** 6), d["type"] or "Other")
    if group == "item": return (0, (d["item"] or d["name"]).lower())
    if group == "brand": return (0, (d["brand"] or "").lower())
    if group == "location": return (0, (d["location"] or "").lower())
    return ()


def products(req):
    """GET the filtered list (sort/group params), POST a product (qty>0 also records a purchase)."""
    db = req.db
    if req.method == "GET":
        q = req.arg("q", "")
        loc = req.arg("location")
        loc = _int(loc) if loc else None
        low = req.arg("low") in ("1", "true")
        expiring = req.arg("expiring") in ("1", "true")
        incomplete = req.arg("incomplete") in ("1", "true")
        sort = (req.arg("sort") or "name").lower()
        direction = (req.arg("dir") or "asc").lower()
        group = (req.arg("group") or "none").lower()
        aisle_sort = {a["id"]: a["sort"] for a in db.execute("SELECT id, sort FROM aisles")}
        rows = []
        for p in db.execute("SELECT * FROM products ORDER BY name").fetchall():
            d = _product_dict(db, p)
            if not _matches(p, q): continue
            if loc is not None and not _in_location(db, p, loc): continue
            if low and not d["low"]: continue
            if expiring and not (d["expired"] or d["expiring_soon"]): continue
            if incomplete and (d["details_ok"] or not d["missing"]): continue
            if group != "none": d["group"] = _group_name(d, group)
            rows.append((p, d))
        rows.sort(key=lambda pd: (_group_rank(pd[0], pd[1], group, aisle_sort) if group != "none" else ())
                                  + _list_key(pd[0], pd[1], sort, aisle_sort),
                  reverse=(direction == "desc"))
        return [d for _, d in rows]
    body = req.json or {}
    name = (body.get("name") or "").strip()
    if not name: raise ApiError(400, "missing field: name")
    meta = _new_meta(db, body, name)
    aliases = body.get("aliases") or ""
    if isinstance(aliases, list): aliases = ", ".join(str(a) for a in aliases)
    loc = _check_location(db, _opt_int(body.get("location_id")))
    pid = sc.create_product(db, name, body.get("unit") or "",
                            barcode=(body.get("barcode") or None), location_id=loc,
                            min_stock=_num(body.get("min_stock") or 0, "min_stock"),
                            default_best_before_days=(_int(body["default_best_before_days"], "default_best_before_days")
                                                      if body.get("default_best_before_days") not in (None, "") else None),
                            aisle_id=meta["aisle_id"], aliases=aliases,
                            notes=body.get("notes") or "", image_url=_keep_local(body.get("image_url")))
    db.execute("UPDATE products SET item=?, brand=?, size_text=?, serving_size=?, nutrition=? WHERE id=?",
               (meta["item"], meta["brand"], meta["size_text"], (body.get("serving_size") or "").strip(),
                json.dumps(_json_obj(body.get("nutrition"))), pid))
    if (body.get("image_url") or "").startswith(("http://", "https://")):
        _store_remote_image(db, pid, body["image_url"], req.cfg["DATA_DIR"], body.get("image_credit") or "")
    qty = body.get("qty")
    if qty not in (None, "") and _num(qty) > 0:
        sc.purchase(db, pid, _num(qty), best_before=body.get("best_before"), location_id=loc, price=body.get("price"))
    auto_enrich(req, pid)
    return _serialize(db, _refresh(db, pid))


def _new_meta(db, body, name):
    """item/brand/size_text/aisle_id for a new product: explicit values win, the rest is
    derived from the name (split_name) and classified into a store section."""
    item = (body.get("item") or "").strip()
    brand = (body.get("brand") or "").strip()
    size = (body.get("size_text") or "").strip()
    if not (item and brand and size):
        sug = catalog.split_name(name, db)
        item, brand, size = item or sug.get("item") or name, brand or sug.get("brand") or "", size or sug.get("size_text") or ""
    type_raw = body.get("type_id")
    if type_raw in (None, ""): type_raw = body.get("aisle_id")
    if type_raw in (None, ""): type_raw = catalog.classify(name, item, db=db)["id"]
    return {"item": item, "brand": brand, "size_text": size, "aisle_id": _opt_int(type_raw)}


def _keep_local(url):
    """Only a local /img/ path is ever stored; a remote URL is downloaded afterwards or dropped."""
    url = (url or "").strip()
    return url if url.startswith("/img/") else ""


def _store_remote_image(db, pid, url, data_dir, credit=""):
    """Download a product photo into DATA_DIR/images/products/<id>; a failure keeps the url."""
    from . import images
    res = images.download_and_store(url, data_dir, "products", pid)
    if res:
        db.execute("UPDATE products SET image_url=?, image_credit=? WHERE id=?", (res["url"], credit, pid))
    return res

_EDITABLE = ["name", "unit", "location_id", "min_stock", "default_best_before_days", "aisle_id",
             "aliases", "barcode", "notes", "image_url", "item", "brand", "size_text", "serving_size", "nutrition", "details_ok"]

def product_item(req):
    """GET (with batches + log), PUT fields, or DELETE a product."""
    db = req.db
    p = _product(req, req.params["id"])
    if req.method == "GET":
        return _serialize(db, p, with_log=True)
    if req.method == "DELETE":
        db.execute("DELETE FROM products WHERE id=?", (p["id"],))  # stock cascades, stock_log has no FK
        return {"ok": True}
    body = dict(req.json or {})
    if body.get("type_id") not in (None, "") and body.get("aisle_id") in (None, ""):
        body["aisle_id"] = body["type_id"]  # Type is the aisles row; type_id is the friendlier name
    vals = {}
    for k in _EDITABLE:
        if k not in body: continue
        v = body[k]
        if k == "name":
            v = (v or "").strip()
            if not v: raise ApiError(400, "name cannot be empty")
        elif k == "location_id": v = _check_location(db, _opt_int(v))
        elif k == "min_stock": v = _num(v, "min_stock")
        elif k in ("default_best_before_days", "aisle_id"): v = _opt_int(v) if k == "aisle_id" else (None if v in (None, "") else _int(v, k))
        elif k == "barcode": v = v or None
        elif k == "aliases": v = ", ".join(str(a) for a in v) if isinstance(v, list) else (v or "")
        elif k == "nutrition": v = json.dumps(_json_obj(v))
        elif k == "details_ok": v = 1 if v else 0
        elif k in ("unit", "notes", "image_url", "item", "brand", "size_text", "serving_size"):
            v = (v or "").strip() if k != "notes" else (v or "")
            if k == "image_url": v = _keep_local(v)
        vals[k] = v
    if vals.get("name") and not any(k in vals for k in ("item", "brand", "size_text")):
        sug = catalog.split_name(vals["name"], db)
        for k in ("item", "brand", "size_text"):
            if not (p[k] or "").strip() and sug.get(k): vals[k] = sug[k]  # fill blanks, never a set value
    if "aisle_id" not in vals and p["aisle_id"] is None:
        vals["aisle_id"] = catalog.classify(vals.get("name") or p["name"], vals.get("item") or p["item"] or "", db=db)["id"]
    if vals:
        db.execute("UPDATE products SET " + ",".join(k + "=?" for k in vals) + " WHERE id=?", list(vals.values()) + [p["id"]])
    if (body.get("image_url") or "").startswith(("http://", "https://")):
        _store_remote_image(db, p["id"], body["image_url"], req.cfg["DATA_DIR"], body.get("image_credit") or "")
    return _serialize(db, _refresh(db, p["id"]))


# ------------------------------------------------------------ batch operations
def _take(db, pid, qty):
    """Reduce batches FIFO (same order as stockcore.consume) without logging."""
    left, taken = qty, 0.0
    rows = db.execute("SELECT * FROM stock WHERE product_id=? AND qty>0 ORDER BY best_before IS NULL, best_before, opened DESC, id", (pid,)).fetchall()
    for e in rows:
        if left <= 1e-9: break
        use = min(e["qty"], left)
        if e["qty"] - use <= 1e-9: db.execute("DELETE FROM stock WHERE id=?", (e["id"],))
        else: db.execute("UPDATE stock SET qty=? WHERE id=?", (e["qty"] - use, e["id"]))
        left -= use; taken += use
    return taken

def _open_entries(db, pid, qty=None):
    """Mark batches opened, earliest expiry first. With qty, split the batch so the
    remainder stays unopened. Default opens the whole earliest unopened batch."""
    rows = _entries(db, pid, only_unopened=True)
    if not rows: return 0.0
    left = rows[0]["qty"] if qty is None else qty
    done = 0.0
    for e in rows:
        if left <= 1e-9: break
        take = min(e["qty"], left)
        if e["qty"] - take <= 1e-9:
            db.execute("UPDATE stock SET opened=1 WHERE id=?", (e["id"],))
        else:
            db.execute("UPDATE stock SET qty=? WHERE id=?", (e["qty"] - take, e["id"]))
            db.execute("INSERT INTO stock(product_id,qty,best_before,location_id,opened,purchased,price) VALUES(?,?,?,?,1,?,?)",
                       (pid, take, e["best_before"], e["location_id"], e["purchased"], e["price"]))
        left -= take; done += take
    if done > 0: sc.log(db, pid, "open", done)
    return done

def purchase(req):
    p = _product(req, req.params["id"])
    body = req.json or {}
    qty = _num(body.get("qty"))
    if qty <= 0: raise ApiError(400, "qty must be > 0")
    loc = _check_location(req.db, _opt_int(body.get("location_id")))
    sc.purchase(req.db, p["id"], qty, best_before=body.get("best_before"), location_id=loc, price=body.get("price"))
    return _serialize(req.db, _refresh(req.db, p["id"]))

def consume(req):
    p = _product(req, req.params["id"])
    body = req.json or {}
    qty = _num(body.get("qty"))
    if qty <= 0: raise ApiError(400, "qty must be > 0")
    sc.consume(req.db, p["id"], qty, spoiled=bool(body.get("spoiled")))
    return _serialize(req.db, _refresh(req.db, p["id"]))

def open_product(req):
    p = _product(req, req.params["id"])
    qty = (req.json or {}).get("qty")
    _open_entries(req.db, p["id"], None if qty in (None, "") else _num(qty))
    return _serialize(req.db, _refresh(req.db, p["id"]))

def transfer(req):
    """Move qty to another location by splitting batches FIFO."""
    db = req.db
    p = _product(req, req.params["id"])
    body = req.json or {}
    qty = _num(body.get("qty"))
    if qty <= 0: raise ApiError(400, "qty must be > 0")
    loc = _check_location(db, _opt_int(body.get("location_id")))
    if loc is None: raise ApiError(400, "missing field: location_id")
    left, moved = qty, 0.0
    for e in _entries(db, p["id"]):
        if left <= 1e-9: break
        take = min(e["qty"], left)
        if e["qty"] - take <= 1e-9:
            db.execute("UPDATE stock SET location_id=? WHERE id=?", (loc, e["id"]))
        else:
            db.execute("UPDATE stock SET qty=? WHERE id=?", (e["qty"] - take, e["id"]))
            db.execute("INSERT INTO stock(product_id,qty,best_before,location_id,opened,purchased,price) VALUES(?,?,?,?,?,?,?)",
                       (p["id"], take, e["best_before"], loc, e["opened"], e["purchased"], e["price"]))
        left -= take; moved += take
    if moved > 0: sc.log(db, p["id"], "transfer", moved, note="to " + (_location_name(db, loc) or str(loc)))
    return _serialize(db, _refresh(db, p["id"]))

def adjust(req):
    """Set the total to qty by adding or taking the difference; one 'adjust' log row."""
    db = req.db
    p = _product(req, req.params["id"])
    target = _num((req.json or {}).get("qty"))
    if target < 0: raise ApiError(400, "qty cannot be negative")
    diff = target - sc.total_qty(db, p["id"])
    if diff > 1e-9:
        db.execute("INSERT INTO stock(product_id,qty,location_id,purchased) VALUES(?,?,?,?)", (p["id"], diff, p["location_id"], _iso_today()))
    elif diff < -1e-9:
        _take(db, p["id"], -diff)
    if abs(diff) > 1e-9:
        sc.log(db, p["id"], "adjust", diff, note="set total to %g" % target)
    return _serialize(db, _refresh(db, p["id"]))


# --------------------------------------------------------------- barcode + scan
def _find_by_barcode(db, code):
    code = str(code or "").strip()
    if not code: return None
    r = db.execute("SELECT * FROM products WHERE barcode=?", (code,)).fetchone()
    if r: return r
    d = _digits(code).lstrip("0")   # UPC-A is EAN-13 with a leading 0, and readers differ on which they report
    if not d: return None
    for r in db.execute("SELECT * FROM products WHERE barcode IS NOT NULL AND barcode<>''"):
        if _digits(r["barcode"]).lstrip("0") == d: return r
    return None

def off_lookup(code):
    """Open Food Facts -> draft fields (name, item, brand, size_text, unit, image_url) or None.
    Any failure is a plain miss; catalog.off_product does the fetching."""
    info = catalog.off_product(code)
    if not info: return None
    d = catalog.draft(info)
    return d if d.get("name") else None

def _fill_type(db, draft):
    """Add type_id/type to a draft (using the OFF categories when present, only for the answer)."""
    if draft.get("type_id"): return draft
    cats = draft.pop("categories", None) or ()
    row = catalog.classify(draft.get("name") or draft.get("item") or "", draft.get("item") or "", cats, db=db)
    draft["type_id"], draft["type"] = row["id"], row["name"]
    return draft

def by_barcode(req):
    code = _digits(req.params["code"])
    if not (8 <= len(code) <= 14): return {"found": False}
    p = _find_by_barcode(req.db, code)
    if p: return {"found": True, "source": "local", "product": _serialize(req.db, p)}
    draft = off_lookup(code)
    if draft:
        draft = _fill_type(req.db, dict(draft))
        return {"found": True, "source": "off", "draft": dict(draft, barcode=code)}
    return {"found": False}

def _tick_shop(req, product):
    """Close the first open shop-list task that names this product."""
    for t in req.backend.list_tasks("shop"):
        if ing.names_match(ing.parse_ingredient(t["content"])["name"], product["name"]):
            req.backend.close_task("shop", t["id"])
            return t
    return None

def scan(req):
    """One call per scanned barcode: in | out | open | lookup."""
    db = req.db
    body = req.json or {}
    code = str(body.get("code") or "").strip()
    mode = body.get("mode") or "lookup"
    if mode not in ("in", "out", "open", "lookup"): raise ApiError(400, "bad mode")
    if not code: raise ApiError(400, "missing field: code")
    p = _find_by_barcode(db, code)
    if not p:
        draft = {"barcode": code}
        if 8 <= len(_digits(code)) <= 14:
            off = off_lookup(_digits(code))
            if off:
                draft.update(off)
                _fill_type(db, draft)
        return {"result": "unknown", "draft": draft}
    qty = body.get("qty")
    if mode == "in":
        sc.purchase(db, p["id"], _num(1 if qty in (None, "") else qty),
                    best_before=body.get("best_before"), location_id=_check_location(db, _opt_int(body.get("location_id"))))
        db.commit()  # the task backend writes through its own connection; don't hold the write lock while ticking
        out = {"result": "done", "action": "in", "product": _serialize(db, _refresh(db, p["id"]))}
        if _tick_shop(req, p): out["ticked"] = True
        return out
    if mode == "out":
        if sc.total_qty(db, p["id"]) <= 1e-9: return {"result": "empty", "product": _serialize(db, p)}
        sc.consume(db, p["id"], _num(1 if qty in (None, "") else qty))
        return {"result": "done", "action": "out", "product": _serialize(db, _refresh(db, p["id"]))}
    if mode == "open":
        _open_entries(db, p["id"], None if qty in (None, "") else _num(qty))
        return {"result": "done", "action": "open", "product": _serialize(db, _refresh(db, p["id"]))}
    return {"result": "done", "action": "lookup", "product": _serialize(db, p)}


# ------------------------------------------------------------- quick-add, expiry
def quick_add(req):
    body = req.json or {}
    text = (body.get("text") or "").strip()
    if not text: raise ApiError(400, "missing field: text")
    r = sc.quick_add(req.db, text, best_before=body.get("best_before"),
                     location_id=_check_location(req.db, _opt_int(body.get("location_id"))))
    auto_enrich(req, r.get("product_id"))
    return r

def start(app):
    """Background sweep: every product that can get details (photo, brand, sizes, nutrition) gets them."""
    if app.cfg.get("NO_AUTO_ENRICH"): return
    import threading, time
    def loop():
        time.sleep(30)
        while True:
            try: catalog.sweep(app)
            except Exception: pass
            time.sleep(900)
    threading.Thread(target=loop, daemon=True, name="catalog-sweep").start()


def auto_enrich(req, pid):
    """A product without a photo or nutrition gets looked up in the background (best effort)."""
    if req.cfg.get("NO_AUTO_ENRICH"): return
    try:
        p = sc.get_product(req.db, pid) if pid else None
        if p is not None and catalog.needs_enrich(p):
            req.db.commit()
            catalog.start_enrich([pid], lambda: req.app.db(req.hid), req.cfg["DATA_DIR"], False)
    except Exception: pass

def expiring(req):
    """Batches expiring within days (default 7), already expired included, soonest first."""
    db = req.db
    cutoff = (_today() + timedelta(days=_arg_int(req, "days", 7))).isoformat()
    rows = db.execute("""SELECT s.product_id, s.qty, s.best_before, p.name, p.unit,
                                l.name AS location, pl.name AS product_location
                         FROM stock s JOIN products p ON p.id=s.product_id
                         LEFT JOIN locations l ON l.id=s.location_id
                         LEFT JOIN locations pl ON pl.id=p.location_id
                         WHERE s.best_before IS NOT NULL AND s.best_before <= ? AND s.qty > 0
                         ORDER BY s.best_before, p.name""", (cutoff,)).fetchall()
    out = []
    for r in rows:
        d = _day(r["best_before"])
        out.append({"product_id": r["product_id"], "name": r["name"], "qty": r["qty"], "unit": r["unit"],
                    "best_before": r["best_before"], "days_left": (d - _today()).days if d else None,
                    "location": r["location"] or r["product_location"]})
    return out

def _log_rows(db, product_id=None, limit=100):
    sql = "SELECT g.*, p.name FROM stock_log g LEFT JOIN products p ON p.id=g.product_id"
    args = []
    if product_id is not None: sql += " WHERE g.product_id=?"; args.append(product_id)
    sql += " ORDER BY g.id DESC LIMIT ?"; args.append(limit)
    return [{"id": r["id"], "product_id": r["product_id"], "name": r["name"] or "", "action": r["action"],
             "qty": r["qty"], "ts": r["ts"], "note": r["note"]} for r in db.execute(sql, args)]

def stock_log(req):
    pid = req.arg("product_id")
    limit = min(max(_arg_int(req, "limit", 100), 1), 500)
    return _log_rows(req.db, _int(pid) if pid else None, limit)


# ------------------------------------------------------- catalog: tree, suggest, photos
def products_tree(req):
    """Type > Item > Brand view of the pantry (same filters as the flat list)."""
    db = req.db
    q = req.arg("q", "")
    loc = req.arg("location")
    loc = _int(loc) if loc else None
    low = req.arg("low") in ("1", "true")
    expiring = req.arg("expiring") in ("1", "true")
    incomplete = req.arg("incomplete") in ("1", "true")
    rows = []
    for p in db.execute("SELECT * FROM products ORDER BY name").fetchall():
        d = _product_dict(db, p)
        if not _matches(p, q): continue
        if loc is not None and not _in_location(db, p, loc): continue
        if low and not d["low"]: continue
        if expiring and not (d["expired"] or d["expiring_soon"]): continue
        if incomplete and (d["details_ok"] or not d["missing"]): continue
        rows.append(d)
    aisles = [{"id": a["id"], "name": a["name"], "sort": a["sort"]} for a in db.execute("SELECT * FROM aisles ORDER BY sort, name")]
    return {"types": catalog.tree(rows, aisles)}


def catalog_suggest(req):
    return catalog.suggest(req.db, req.arg("q", ""))


def product_photo(req):
    """POST a photo ({data_base64} or {url}) or DELETE it for one product."""
    db = req.db
    p = _product(req, req.params["id"])
    if req.method == "DELETE":
        catalog.clear_photo(db, p["id"], req.cfg["DATA_DIR"])
        return _serialize(db, _refresh(db, p["id"]))
    body = req.json or {}
    from .images import ImageError
    try:
        catalog.set_photo(db, p["id"], req.cfg["DATA_DIR"], data_base64=body.get("data_base64"),
                          url=body.get("url"), credit=body.get("credit") or "")
    except (ValueError, ImageError) as e:
        raise ApiError(400, str(e))
    return _serialize(db, _refresh(db, p["id"]))


def product_photo_candidates(req):
    return catalog.photo_candidates(req.db, _product(req, req.params["id"]))


def catalog_enrich(req):
    """Start filling missing photo/brand/type/item for products in the background."""
    db, body = req.db, req.json or {}
    limit = min(max(_int(body.get("limit") or 50, "limit"), 1), 500)
    overwrite = bool(body.get("overwrite"))
    ids = []
    for r in db.execute("SELECT * FROM products ORDER BY id"):
        if overwrite or catalog.needs_enrich(r):
            ids.append(r["id"])
        if len(ids) >= limit: break
    return {"job_id": catalog.start_enrich(ids, lambda: req.app.db(req.hid), req.cfg["DATA_DIR"], overwrite)}


def product_enrich(req):
    """Look this one product up (barcode, else name) and fill what is missing: photo, brand, size, serving, nutrition."""
    p = _product(req, req.params["id"])
    req.db.commit()
    return {"job_id": catalog.start_enrich([p["id"]], lambda: req.app.db(req.hid), req.cfg["DATA_DIR"], False)}


def catalog_job(req):
    j = catalog.job(req.params["id"])
    if not j: raise ApiError(404, "job not found")
    return j


ROUTES = [
    ("GET", r"/api/locations", locations),
    ("POST", r"/api/locations", locations),
    ("PUT", r"/api/locations/(?P<id>\d+)", location_item),
    ("DELETE", r"/api/locations/(?P<id>\d+)", location_item),
    ("GET", r"/api/products", products),
    ("POST", r"/api/products", products),
    ("GET", r"/api/products/tree", products_tree),
    ("GET", r"/api/products/by-barcode/(?P<code>[^/]+)", by_barcode),
    ("GET", r"/api/products/(?P<id>\d+)/photo-candidates", product_photo_candidates),
    ("POST", r"/api/products/(?P<id>\d+)/photo", product_photo),
    ("DELETE", r"/api/products/(?P<id>\d+)/photo", product_photo),
    ("GET", r"/api/products/(?P<id>\d+)", product_item),
    ("PUT", r"/api/products/(?P<id>\d+)", product_item),
    ("DELETE", r"/api/products/(?P<id>\d+)", product_item),
    ("POST", r"/api/products/(?P<id>\d+)/purchase", purchase),
    ("POST", r"/api/products/(?P<id>\d+)/consume", consume),
    ("POST", r"/api/products/(?P<id>\d+)/open", open_product),
    ("POST", r"/api/products/(?P<id>\d+)/transfer", transfer),
    ("POST", r"/api/products/(?P<id>\d+)/adjust", adjust),
    ("POST", r"/api/stock/scan", scan),
    ("POST", r"/api/stock/quick-add", quick_add),
    ("GET", r"/api/stock/expiring", expiring),
    ("GET", r"/api/stock/log", stock_log),
    ("GET", r"/api/catalog/suggest", catalog_suggest),
    ("POST", r"/api/catalog/enrich", catalog_enrich),
    ("POST", r"/api/products/(?P<id>\d+)/enrich", product_enrich),
    ("GET", r"/api/catalog/jobs/(?P<id>[A-Za-z0-9_-]+)", catalog_job),
]
