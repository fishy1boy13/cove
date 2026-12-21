"""Recipes lane: CRUD, URL/text import, stock check, shop, cook, rate/favorite, tags, export/bulk import.

Routes match API.md "Recipes". The data layer for stock is stockcore; shopping list writes go through
shopping.add_missing (another lane owns app/shopping.py, so it is imported inside the function).
"""
import hashlib, json, re, sqlite3, threading, time, urllib.parse, uuid

from . import ingredients as ing, mediawiki, pinterest, scraper, stockcore
from .server import ApiError

# ---------------------------------------------------------------- storage

_JSON = ("steps", "ingredients", "tags", "categories", "nutrition", "diet")
_FIELDS = ("title", "description", "servings", "prep_min", "cook_min", "total_min", "source_url", "image_url",
           "steps", "ingredients", "tags", "categories", "rating", "favorite", "notes", "nutrition",
           "author", "cuisine", "yield_text", "diet", "source_name", "image_credit")

def _load(raw, default):
    if not raw: return default
    try:
        v = json.loads(raw)
        return default if v is None else v
    except ValueError: return default

def _one(row):
    if row is None: return None
    r = dict(row)
    for k in _JSON:
        r[k] = _load(r.get(k), {} if k == "nutrition" else [])
    r["favorite"] = bool(r.get("favorite"))
    return r

def get(db, rid):
    """One recipe as a dict (JSON columns decoded), or None."""
    return _one(db.execute("SELECT * FROM recipes WHERE id=?", (int(rid),)).fetchone())

def _need(db, rid):
    r = get(db, rid)
    if not r: raise ApiError(404, "recipe not found")
    return r

def _id(req):
    return int(req.params["id"])

# ---------------------------------------------------------------- input values

def _num(v, default=None):
    if v in (None, ""): return default
    try: return float(v)
    except (TypeError, ValueError): return default

def _int(v):
    n = _num(v)
    return int(n) if n is not None else None

def _clamp_rating(v):
    n = _num(v, 0) or 0
    return max(0.0, min(5.0, n))

def _str_list(v, split_commas=True):
    if v is None: return []
    parts = v if isinstance(v, (list, tuple)) else [v]
    out = []
    for x in parts:
        for p in (re.split(r"[,\n]", str(x)) if split_commas else str(x).splitlines()):
            p = p.strip()
            if p and p not in out: out.append(p)
    return out

def _ingredients(v):
    out = []
    for x in (v if isinstance(v, list) else [v]):
        if isinstance(x, str):
            p = ing.parse_ingredient(x)
            out.append({"qty": p["qty"], "unit": p["unit"], "name": p["name"], "note": p["note"], "raw": p["raw"], "group": ""})
        elif isinstance(x, dict):
            name = str(x.get("name") or "").strip()
            if not name: continue
            qty = _num(x.get("qty"))
            unit = str(x.get("unit") or "").strip()
            cu = ing.canon_unit(unit)
            out.append({"qty": qty, "unit": cu if cu is not None else unit, "name": name, "note": str(x.get("note") or ""),
                        "raw": str(x.get("raw") or ing.fmt_qty(qty, unit, name)), "group": str(x.get("group") or "")})
    return out

def _nutrition(v):
    if isinstance(v, dict): return {str(k): x for k, x in v.items()}
    if isinstance(v, str): return _load(v, {})
    return {}

def _value(field, v):
    if field == "title": return str(v or "").strip()
    if field in ("description", "source_url", "image_url", "notes"): return str(v or "")
    if field in ("author", "cuisine", "yield_text", "source_name", "image_credit"): return str(v or "").strip()
    if field == "servings": return _num(v, 4)
    if field in ("prep_min", "cook_min", "total_min"): return _int(v)
    if field == "rating": return _clamp_rating(v)
    if field == "favorite": return 1 if v else 0
    if field == "steps": return _str_list(v, split_commas=False)
    if field == "ingredients": return _ingredients(v)
    if field in ("tags", "categories", "diet"): return _str_list(v)
    if field == "nutrition": return _nutrition(v)
    return v

def _db_val(field, v):
    if field in _JSON: return json.dumps(v)
    return v

def _derive_total(data):
    if "total_min" not in data and (data.get("prep_min") is not None or data.get("cook_min") is not None):
        data["total_min"] = (data.get("prep_min") or 0) + (data.get("cook_min") or 0)

def _insert(db, data):
    data = dict(data)
    data.setdefault("title", "Untitled")
    _derive_total(data)
    cols = [f for f in _FIELDS if f in data]
    cur = db.execute("INSERT INTO recipes(%s) VALUES(%s)" % (",".join(cols), ",".join(["?"] * len(cols))),
                     [_db_val(f, data[f]) for f in cols])
    return cur.lastrowid

# ---------------------------------------------------------------- stock coverage for list summaries

def _stock_index(db):
    """Products and stock totals loaded once, so the list endpoint does not query per ingredient."""
    products = [dict(r) for r in db.execute("SELECT id,name,unit,aliases FROM products").fetchall()]
    totals = {r[0]: r[1] for r in db.execute("SELECT product_id, COALESCE(SUM(qty),0) FROM stock GROUP BY product_id").fetchall()}
    return products, totals

def _find_product(products, name):
    n = ing.norm_name(name)
    if not n: return None
    for p in products:  # same order as stockcore.find_product: exact name/alias, then fuzzy
        if ing.norm_name(p["name"]) == n or any(ing.norm_name(a) == n for a in (p["aliases"] or "").split(",") if a.strip()): return p
    for p in products:
        if ing.names_match(p["name"], name) or any(ing.names_match(a, name) for a in (p["aliases"] or "").split(",") if a.strip()): return p
    return None

def _covered(products, totals, i, factor=1.0):
    p = _find_product(products, i.get("name") or "")
    if not p: return False
    q = totals.get(p["id"], 0.0)
    need = None if i.get("qty") is None else i["qty"] * factor
    if need is None: return q > 0
    pu, ru = ing.canon_unit(p["unit"]) or "", ing.canon_unit(i.get("unit")) or ""
    if pu == ru: return q + 1e-9 >= need
    base, fam = ing.to_base(q, pu)
    have = ing.from_base(base, fam, ru)
    return have is not None and have + 1e-9 >= need

def _coverage(products, totals, items, factor=1.0):
    return sum(1 for i in items if _covered(products, totals, i, factor)), len(items)

# ---------------------------------------------------------------- check / shop / cook

def _factor(recipe, servings):
    """(factor, servings) for a servings override; factor 1 when nothing was given."""
    if servings in (None, ""): return 1.0, (recipe["servings"] or 4)
    s = _num(servings)
    if s is None or s <= 0: raise ApiError(400, "bad servings")
    return s / (recipe["servings"] or s), s

def cook(db, rid, servings=None, ref=""):
    """Consume a recipe's ingredients from stock. -> {used:[names], short:[names], unknown:[names]}"""
    r = get(db, rid)
    out = {"used": [], "short": [], "unknown": []}
    if not r: return out
    factor, _ = _factor(r, servings)
    for i in r["ingredients"]:
        res = stockcore.consume_ingredient(db, i, factor, ref=ref)
        if res["status"] == "used": out["used"].append(res["name"])
        elif res["status"] == "unknown_unit": out["unknown"].append(res["name"])
        else: out["short"].append(res["name"])
    for k in out: out[k] = list(dict.fromkeys(out[k]))
    return out

# ---------------------------------------------------------------- routes

def list_recipes(req):
    q = (req.arg("q") or "").strip().lower()
    tag = (req.arg("tag") or "").strip().lower()
    category = (req.arg("category") or "").strip().lower()
    favorite = req.arg("favorite") in ("1", "true", "yes")
    can_make = req.arg("can_make") in ("1", "true", "yes")
    sort = req.arg("sort") or "title"
    rows = [_one(r) for r in req.db.execute("SELECT * FROM recipes").fetchall()]
    rows.sort(key=_sort_key(sort), reverse=(sort == "recent"))
    products, totals = _stock_index(req.db)
    out = []
    for r in rows:
        if q and not _matches(r, q): continue
        if tag and tag not in [t.lower() for t in r["tags"]]: continue
        if category and category not in [c.lower() for c in r["categories"]]: continue
        if favorite and not r["favorite"]: continue
        have, total = _coverage(products, totals, r["ingredients"])
        if can_make and have != total: continue
        out.append({"id": r["id"], "title": r["title"], "image_url": r["image_url"], "tags": r["tags"],
                    "categories": r["categories"], "rating": r["rating"], "favorite": r["favorite"],
                    "total_min": r["total_min"], "servings": r["servings"], "have": have, "total": total})
    return out

def _matches(r, q):
    hay = [r["title"], r["description"]] + r["tags"] + r["categories"] + [i.get("name") or "" for i in r["ingredients"]]
    return any(q in (h or "").lower() for h in hay)

def _sort_key(sort):
    if sort == "rating": return lambda r: (-(r["rating"] or 0), (r["title"] or "").lower())
    if sort == "time": return lambda r: (r["total_min"] is None, r["total_min"] or 0, (r["title"] or "").lower())
    if sort == "recent": return lambda r: ((r["created"] or ""), r["id"])
    return lambda r: (r["title"] or "").lower()

def _local_image(req, rid, url):
    """An image_url is only ever stored as a local /img/ path or empty: a remote URL is downloaded into DATA_DIR/images (or dropped when that fails)."""
    url = str(url or "").strip()
    if not url or url.startswith("/img/"): return url if url.startswith("/img/") else ""
    if not url.lower().startswith(("http://", "https://")): return ""
    from . import images
    res = images.download_and_store(url, req.cfg["DATA_DIR"], "recipes", str(rid))
    return res["url"] if res else ""

def create_recipe(req):
    body = req.json or {}
    title = str(body.get("title") or "").strip()
    if not title: raise ApiError(400, "missing field: title")
    data = {f: _value(f, body[f]) for f in _FIELDS if f in body}
    data["title"] = title
    if "image_url" in data: data["image_url"] = ""   # set below, after the id exists, from a local copy only
    rid = _insert(req.db, data)
    if body.get("image_url"):
        req.db.execute("UPDATE recipes SET image_url=? WHERE id=?", (_local_image(req, rid, body["image_url"]), rid))
    return get(req.db, rid)

def get_recipe(req):
    return _need(req.db, _id(req))

def update_recipe(req):
    rid = _id(req)
    r = _need(req.db, rid)
    body = req.json or {}
    if "title" in body and not str(body["title"] or "").strip():
        raise ApiError(400, "title cannot be empty")
    sets, vals = [], []
    for f in _FIELDS:
        if f in body:
            v = _local_image(req, rid, body[f]) if f == "image_url" else _value(f, body[f])
            sets.append(f + "=?"); vals.append(_db_val(f, v))
    if not sets: return r
    if "total_min" not in body and ("prep_min" in body or "cook_min" in body):
        prep, cook = body.get("prep_min", r["prep_min"]), body.get("cook_min", r["cook_min"])
        if prep is not None or cook is not None:
            total = (_int(prep) or 0) + (_int(cook) or 0)
        else:
            total = None
        sets.append("total_min=?"); vals.append(total)
    vals.append(rid)
    req.db.execute("UPDATE recipes SET %s, updated=CURRENT_TIMESTAMP WHERE id=?" % ", ".join(sets), vals)
    return get(req.db, rid)

def delete_recipe(req):
    rid = _id(req)
    _need(req.db, rid)
    req.db.execute("DELETE FROM recipes WHERE id=?", (rid,))
    return {"ok": True}

def check_recipe(req):
    r = _need(req.db, _id(req))
    factor, servings = _factor(r, req.arg("servings"))
    items, have = [], 0
    for i in r["ingredients"]:
        res = stockcore.check_ingredient(req.db, i, factor)
        res["raw"] = i.get("raw", "")
        if res["status"] == "have": have += 1
        items.append(res)
    return {"servings": servings, "factor": factor, "have": have, "total": len(items), "ingredients": items}

def shop_recipe(req):
    r = _need(req.db, _id(req))
    body = req.json or {}
    factor, _ = _factor(r, body.get("servings"))
    from . import shopping  # another lane owns it; imported here so this module loads without it
    return shopping.add_missing(req.db, req.backend, [(r["ingredients"], factor)],
                                only_missing=body.get("only_missing", True), source=r["title"])

def cook_recipe(req):
    r = _need(req.db, _id(req))
    body = req.json or {}
    res = cook(req.db, r["id"], body.get("servings"), ref="recipe:%d" % r["id"])
    mid = body.get("meal_plan_id")
    if mid not in (None, ""):
        try: mid = int(mid)
        except (TypeError, ValueError): raise ApiError(400, "bad meal_plan_id")
        req.db.execute("UPDATE meal_plan SET done=1 WHERE id=?", (mid,))
    return res

def rate_recipe(req):
    rid = _id(req)
    _need(req.db, rid)
    body = req.json or {}
    if "rating" not in body: raise ApiError(400, "missing field: rating")
    req.db.execute("UPDATE recipes SET rating=?, updated=CURRENT_TIMESTAMP WHERE id=?", (_clamp_rating(body["rating"]), rid))
    return get(req.db, rid)

def favorite_recipe(req):
    rid = _id(req)
    _need(req.db, rid)
    body = req.json or {}
    if "favorite" not in body: raise ApiError(400, "missing field: favorite")
    req.db.execute("UPDATE recipes SET favorite=?, updated=CURRENT_TIMESTAMP WHERE id=?", (1 if body["favorite"] else 0, rid))
    return get(req.db, rid)

def tags(req):
    tc, cc = {}, {}
    for row in req.db.execute("SELECT tags, categories FROM recipes"):
        for t in _load(row["tags"], []): tc[t] = tc.get(t, 0) + 1
        for c in _load(row["categories"], []): cc[c] = cc.get(c, 0) + 1
    def pack(d): return [{"name": k, "count": v} for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0].lower()))]
    return {"tags": pack(tc), "categories": pack(cc)}

def export(req):
    return {"recipes": [get(req.db, r["id"]) for r in req.db.execute("SELECT id FROM recipes ORDER BY id").fetchall()]}

def bulk_import(req):
    items = (req.json or {}).get("recipes")
    if not isinstance(items, list): raise ApiError(400, "missing field: recipes")
    added = skipped = 0
    for item in items:
        if not isinstance(item, dict): skipped += 1; continue
        title = str(item.get("title") or "").strip()
        src = str(item.get("source_url") or "").strip()
        if req.db.execute("SELECT 1 FROM recipes WHERE title=? AND source_url=?", (title, src)).fetchone():
            skipped += 1; continue
        data = {f: _value(f, item[f]) for f in _FIELDS if f in item}
        data["title"] = title or "Untitled"
        _insert(req.db, data)
        added += 1
    return {"added": added, "skipped": skipped}

def _fetch_recipe(url, cfg):
    """Fetch and parse an import URL: Pinterest pins resolve to their source page, MediaWiki pages go through
    mediawiki.py, everything else through the scraper."""
    if pinterest.is_pinterest(url):
        kind = pinterest.classify(url)
        if not kind or kind[0] != "pin":
            raise ApiError(400, "that Pinterest link is not a single pin (boards: use Import many)")
        pin = pinterest.pin_info(kind[1])
        if not pin: raise ApiError(502, "could not read that pin")
        link = pin.get("link") or ""
        draft = None
        if link and not pinterest.is_pinterest(link):
            try: draft = _fetch_recipe(link, cfg)
            except ApiError: draft = None
            if draft and not draft.get("title"): draft = None
        if draft is None:
            draft = pinterest.fallback_draft(pin)
            if draft is None: raise ApiError(400, "that pin has no readable recipe")
        draft.setdefault("source_url", link or url)
        draft["tags"] = sorted(set(list(draft.get("tags") or []) + ["pinterest"]))
        return draft
    if mediawiki.is_wiki_url(url):
        try:
            api, title = mediawiki.detect(url)
        except Exception:  # a broken wiki host must not stop the generic path
            api, title = None, None
        if api:
            try:
                return mediawiki.recipe(url, api, title)
            except (ValueError, OSError, KeyError, TypeError) as e:
                raise ApiError(502, "could not read that wiki page: %s" % e)
    try:
        html = scraper.fetch_url(url)
    except ValueError as e:
        raise ApiError(400, str(e))
    except OSError:
        raise ApiError(502, "could not fetch that page")
    return scraper.parse_html(html, url, cfg)


def import_recipe(req):
    body = req.json or {}
    url = str(body.get("url") or "").strip()
    if not url: raise ApiError(400, "missing field: url")
    draft = _fetch_recipe(url, req.cfg)
    if not draft.get("title"): raise ApiError(400, "could not read a recipe from that page")
    return _save_or_draft(req, draft, body.get("save"), photo=True)

def import_text(req):
    body = req.json or {}
    text = str(body.get("text") or "")
    if not text.strip(): raise ApiError(400, "missing field: text")
    draft = scraper.parse_text(text)
    draft["method"] = "text"
    if not draft.get("title"): raise ApiError(400, "could not read a recipe from that text")
    return _save_or_draft(req, draft, body.get("save"))

def _save_or_draft(req, draft, save, photo=False):
    """Save the draft (when asked) or return it. With photo, the lead image is downloaded into DATA_DIR/images."""
    data_dir = req.cfg["DATA_DIR"]
    if save:
        data = {f: _value(f, draft[f]) for f in _FIELDS if f in draft}
        if photo: data.pop("image_url", None); data.pop("image_credit", None)  # a hotlink never reaches the db
        rid = _insert(req.db, data)
        if photo and scraper.save_photo(draft, data_dir, str(rid)):
            req.db.execute("UPDATE recipes SET image_url=?, image_credit=? WHERE id=?",
                           (draft["image_url"], draft["image_credit"], rid))
        return get(req.db, rid)
    if photo:
        key = "draft-" + hashlib.md5((draft.get("source_url") or draft.get("title") or "").encode()).hexdigest()[:10]
        scraper.save_photo(draft, data_dir, key)
    return {k: v for k, v in draft.items() if not k.startswith("_")}  # internal photo candidates stay server side

# ---------------------------------------------------------------- bulk import jobs

_JOBS, _JOBS_LOCK = {}, threading.Lock()
_HOST_LAST, _HOST_LOCK = {}, threading.Lock()
HOST_DELAY = 1.5   # seconds between two requests to the same host (be polite to recipe sites)

def _rate_limit(url):
    """Wait so that two requests to one host are at least HOST_DELAY apart. The lock is held while sleeping
    because jobs are rare and serializing them is simpler than one lock per host."""
    host = urllib.parse.urlsplit(url).netloc.lower()
    with _HOST_LOCK:
        now = time.monotonic()
        last = _HOST_LAST.get(host)
        if last is not None and now - last < HOST_DELAY:
            time.sleep(HOST_DELAY - (now - last))
            now = time.monotonic()
        _HOST_LAST[host] = now

def _new_job(urls):
    job_id = uuid.uuid4().hex[:12]
    with _JOBS_LOCK:
        _JOBS[job_id] = {"state": "running", "done": 0, "total": len(urls), "saved": [], "errors": []}
    return job_id

def _import_url(db, cfg, url, need_ingredients=False):
    """Import one URL inside a job, deduped on source_url. -> the new recipe id, or None when skipped."""
    if db.execute("SELECT 1 FROM recipes WHERE source_url=?", (url,)).fetchone():
        return None
    draft = _fetch_recipe(url, cfg)
    if not draft.get("title"):
        return None
    if need_ingredients and not draft.get("ingredients"):
        return None
    if draft.get("source_url") and draft["source_url"] != url and db.execute("SELECT 1 FROM recipes WHERE source_url=?", (draft["source_url"],)).fetchone():
        return None   # a pin whose source page is already saved
    data = {f: _value(f, draft[f]) for f in _FIELDS if f in draft}
    data.pop("image_url", None); data.pop("image_credit", None)   # only the locally stored photo is ever written
    rid = _insert(db, data)
    if scraper.save_photo(draft, cfg["DATA_DIR"], str(rid)):
        db.execute("UPDATE recipes SET image_url=?, image_credit=? WHERE id=?", (draft["image_url"], draft["image_credit"], rid))
    db.commit()
    return rid

def _run_job(job_id, urls, cfg, dbpath):
    """Worker thread: one fresh db connection, one url at a time, per-host delay, errors kept per url."""
    from . import db as dbmod
    job = _JOBS[job_id]
    try:
        db = dbmod.connect(dbpath)
    except Exception as e:
        job["state"], job["errors"] = "error", [{"url": "", "error": str(e)}]
        return
    try:
        for url in urls:
            try:
                _rate_limit(url)
                rid = _import_url(db, cfg, url)
                if rid: job["saved"].append(rid)
            except Exception as e:
                job["errors"].append({"url": url, "error": str(e)})
            finally:
                job["done"] += 1
        job["state"] = "done"
    finally:
        db.close()

def _start_job(req, urls):
    job_id = _new_job(urls)
    threading.Thread(target=_run_job, args=(job_id, urls, dict(req.cfg), req.app.dbpath_for(req.hid)), daemon=True).start()
    return {"job_id": job_id}

def import_category(req):
    body = req.json or {}
    url = str(body.get("url") or "").strip()
    if not url: raise ApiError(400, "missing field: url")
    try: limit = max(1, min(int(body.get("limit") or 25), 100))
    except (TypeError, ValueError): raise ApiError(400, "bad limit")
    api, title = mediawiki.detect(url)
    if not api: raise ApiError(400, "not a MediaWiki site: %s" % url)
    if not title.lower().startswith("category:"): raise ApiError(400, "not a category page: %s" % title)
    try:
        titles = mediawiki.category_titles(api, title, limit)
    except Exception as e:
        raise ApiError(502, "could not read the category: %s" % e)
    return _start_job(req, [mediawiki.page_url(api, t) for t in titles])

def import_pinterest_board(req):
    """List a public board's pins so the user can pick which to import."""
    url = str((req.json or {}).get("url") or "").strip()
    kind = pinterest.classify(url)
    if not kind or kind[0] != "board": raise ApiError(400, "paste a Pinterest board link (pinterest.com/user/board)")
    pins = pinterest.board_pins(kind[1], kind[2])
    if not pins: raise ApiError(502, "could not read that board (is it public?)")
    saved = {r["source_url"] for r in req.db.execute("SELECT source_url FROM recipes WHERE source_url<>''")}
    for p in pins: p["saved"] = p["url"] in saved
    return {"board": kind[2], "pins": pins}

# ------------------------------------------------------------ followed Pinterest boards
BOARD_DAILY_HOURS = 23
_SYNC_LOCK = threading.Lock()


def _now(): return time.strftime("%Y-%m-%d %H:%M:%S")


def _board_dict(r):
    return {"id": r["id"], "url": r["url"], "user": r["user"], "board": r["board"], "name": r["name"] or r["board"],
            "last_sync": r["last_sync"], "last_new": r["last_new"], "last_error": r["last_error"], "total": r["total_imported"]}


def sync_board(db, cfg, row):
    """Import the board's pins that are not saved yet (recipe pins only: no ingredients, no import). -> count of new recipes."""
    pins = pinterest.board_pins(row["user"], row["board"])
    if not pins:
        db.execute("UPDATE pinboards SET last_error=?, last_sync=? WHERE id=?", ("could not read the board (is it public?)", _now(), row["id"]))
        db.commit(); return 0
    saved = {r["source_url"] for r in db.execute("SELECT source_url FROM recipes WHERE source_url<>''")}
    new = 0
    for p in pins:
        if p["url"] in saved or p["link"] in saved: continue
        try:
            _rate_limit(p["url"])
            rid = _import_url(db, cfg, p["url"], need_ingredients=True)
            if rid: new += 1
        except Exception: continue
    db.execute("UPDATE pinboards SET last_sync=?, last_new=?, last_error='', total_imported=total_imported+? WHERE id=?",
               (_now(), new, new, row["id"]))
    db.commit()
    return new


def sync_boards(app, hid="home", only=None, older_min=0):
    """Sync the followed boards of one household (all, or one id, skipping ones synced within older_min minutes)."""
    with _SYNC_LOCK:
        db = app.db(hid)
        try:
            total = 0
            for row in db.execute("SELECT * FROM pinboards ORDER BY id").fetchall():
                if only and row["id"] != only: continue
                if older_min and row["last_sync"]:
                    try:
                        age = time.time() - time.mktime(time.strptime(row["last_sync"], "%Y-%m-%d %H:%M:%S"))
                        if age < older_min * 60: continue
                    except ValueError: pass
                total += sync_board(db, dict(app.cfg), row)
            return total
        finally:
            db.close()


def start(app):
    """Daily: followed boards pick up new pins on their own."""
    if app.cfg.get("NO_AUTO_ENRICH"): return
    def loop():
        time.sleep(90)
        while True:
            for hid in app.household_ids():
                try:
                    db = app.db(hid)
                    due = db.execute("SELECT 1 FROM pinboards WHERE last_sync='' OR last_sync < datetime('now','localtime',?)",
                                     ("-%d hours" % BOARD_DAILY_HOURS,)).fetchone()
                    db.close()
                    if due: sync_boards(app, hid, older_min=BOARD_DAILY_HOURS * 60)
                except Exception: pass
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="pinboard-sync").start()


def boards(req):
    if req.method == "GET":
        return [_board_dict(r) for r in req.db.execute("SELECT * FROM pinboards ORDER BY id")]
    url = str((req.json or {}).get("url") or "").strip()
    kind = pinterest.classify(url)
    if not kind or kind[0] != "board": raise ApiError(400, "paste a Pinterest board link (pinterest.com/user/board)")
    pins = pinterest.board_pins(kind[1], kind[2], limit=1)
    if not pins: raise ApiError(502, "could not read that board (it has to be public)")
    try:
        cur = req.db.execute("INSERT INTO pinboards(url,user,board,name) VALUES(?,?,?,?)", (url, kind[1], kind[2], kind[2].replace("-", " ")))
    except sqlite3.IntegrityError:
        raise ApiError(400, "already following that board")
    req.db.commit()
    app, hid, bid = req.app, req.hid, cur.lastrowid
    threading.Thread(target=lambda: sync_boards(app, hid, only=bid), daemon=True).start()
    return _board_dict(req.db.execute("SELECT * FROM pinboards WHERE id=?", (bid,)).fetchone())


def board_item(req):
    bid = int(req.params["id"])
    if not req.db.execute("SELECT 1 FROM pinboards WHERE id=?", (bid,)).fetchone(): raise ApiError(404, "board not found")
    req.db.execute("DELETE FROM pinboards WHERE id=?", (bid,)); req.db.commit()
    return {"ok": True}


def boards_sync(req):
    """Refresh now (the Recipes tab calls this on open, throttled with if_older_min). Runs in the background."""
    body = req.json or {}
    try: older = max(0, int(body.get("if_older_min") or 0))
    except (TypeError, ValueError): older = 0
    only = body.get("id")
    if not req.db.execute("SELECT 1 FROM pinboards").fetchone(): return {"started": False}
    app, hid = req.app, req.hid
    threading.Thread(target=lambda: sync_boards(app, hid, only=int(only) if only else None, older_min=older), daemon=True).start()
    return {"started": True}


def import_urls(req):
    urls = (req.json or {}).get("urls")
    if not isinstance(urls, list): raise ApiError(400, "missing field: urls")
    clean = []
    for u in urls:
        u = str(u or "").strip()
        if u and u not in clean: clean.append(u)
    if not clean: raise ApiError(400, "no urls given")
    return _start_job(req, clean[:100])

def import_job(req):
    with _JOBS_LOCK:
        job = _JOBS.get(req.params["id"])
    if not job: raise ApiError(404, "import job not found")
    return job

# ---------------------------------------------------------------- photos and reimport

def recipe_photo(req):
    rid = _id(req)
    _need(req.db, rid)
    body = req.json or {}
    from . import images
    if body.get("data_base64"):
        try: res = images.from_upload(body["data_base64"], req.cfg["DATA_DIR"], "recipes", str(rid))
        except images.ImageError as e: raise ApiError(400, str(e))
    elif body.get("url"):
        res = images.download_and_store(str(body["url"]), req.cfg["DATA_DIR"], "recipes", str(rid))
        if not res: raise ApiError(400, "could not load that image")
    else:
        raise ApiError(400, "missing field: data_base64 or url")
    req.db.execute("UPDATE recipes SET image_url=?, image_credit=?, updated=CURRENT_TIMESTAMP WHERE id=?",
                   (res["url"], str(body.get("credit") or ""), rid))
    return get(req.db, rid)

def photo_candidates(req):
    r = _need(req.db, _id(req))
    out = []
    if r["source_url"]:
        try: html = scraper.fetch_url(r["source_url"])
        except (ValueError, OSError): html = ""
        if html:
            for source, url, credit in scraper.image_candidates(html, r["source_url"]):
                out.append({"source": source, "url": url, "thumb": url, "credit": credit})
    from . import images
    found = images.commons_image(r["title"])
    if found:
        out.append({"source": "commons", "url": found["url"], "thumb": found["thumb_url"], "credit": found["credit"]})
    return out

def reimport_recipe(req):
    """Refetch source_url and fill only EMPTY fields (photo, categories, author, times, nutrition): user edits win."""
    rid = _id(req)
    r = _need(req.db, rid)
    url = (r["source_url"] or "").strip()
    if not url: raise ApiError(400, "recipe has no source url")
    draft = _fetch_recipe(url, req.cfg)
    if not draft.get("title"): raise ApiError(400, "could not read a recipe from that page")
    sets, vals = [], []
    for field in ("author", "categories", "prep_min", "cook_min", "total_min", "nutrition"):
        if r[field] not in (None, "", [], {}): continue   # never overwrite what the user has
        new = draft.get(field)
        if new in (None, "", [], {}): continue
        sets.append(field + "=?"); vals.append(_db_val(field, _value(field, new)))
    if not r["image_url"] and scraper.save_photo(draft, req.cfg["DATA_DIR"], str(rid)):
        sets += ["image_url=?", "image_credit=?"]; vals += [draft["image_url"], draft["image_credit"]]
    if sets:
        vals.append(rid)
        req.db.execute("UPDATE recipes SET %s, updated=CURRENT_TIMESTAMP WHERE id=?" % ", ".join(sets), vals)
    return get(req.db, rid)

ROUTES = [
    ("GET", r"/api/recipes", list_recipes),
    ("POST", r"/api/recipes", create_recipe),
    ("GET", r"/api/recipes/tags", tags),
    ("GET", r"/api/recipes/export", export),
    ("POST", r"/api/recipes/bulk-import", bulk_import),
    ("POST", r"/api/recipes/import", import_recipe),
    ("POST", r"/api/recipes/import-text", import_text),
    ("POST", r"/api/recipes/import-category", import_category),
    ("POST", r"/api/recipes/import-urls", import_urls),
    ("POST", r"/api/recipes/pinterest-board", import_pinterest_board),
    ("GET", r"/api/recipes/boards", boards),
    ("POST", r"/api/recipes/boards", boards),
    ("POST", r"/api/recipes/boards/sync", boards_sync),
    ("DELETE", r"/api/recipes/boards/(?P<id>\d+)", board_item),
    ("GET", r"/api/recipes/import-jobs/(?P<id>[A-Za-z0-9_-]+)", import_job),
    ("GET", r"/api/recipes/(?P<id>\d+)", get_recipe),
    ("PUT", r"/api/recipes/(?P<id>\d+)", update_recipe),
    ("DELETE", r"/api/recipes/(?P<id>\d+)", delete_recipe),
    ("GET", r"/api/recipes/(?P<id>\d+)/check", check_recipe),
    ("POST", r"/api/recipes/(?P<id>\d+)/shop", shop_recipe),
    ("POST", r"/api/recipes/(?P<id>\d+)/cook", cook_recipe),
    ("POST", r"/api/recipes/(?P<id>\d+)/rate", rate_recipe),
    ("POST", r"/api/recipes/(?P<id>\d+)/favorite", favorite_recipe),
    ("POST", r"/api/recipes/(?P<id>\d+)/photo", recipe_photo),
    ("GET", r"/api/recipes/(?P<id>\d+)/photo-candidates", photo_candidates),
    ("POST", r"/api/recipes/(?P<id>\d+)/reimport", reimport_recipe),
]
