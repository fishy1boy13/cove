"""Catalog data layer: store sections (types), name splitting, Open Food Facts lookups,
suggestions, the Type > Item > Brand tree and the background enrich job.

The HTTP surface lives in stock.py (the same split as stockcore/stock). OFF is always
best-effort: failures return None/[] and text searches are limited to one per 6 seconds,
so a caller never waits unless it asks to (wait=True)."""
import json, re, secrets, threading, time, urllib.parse, urllib.request

from . import db as dbmod
from . import ingredients as ing
from . import stockcore as sc

UA = "cove/1.0"
OFF_PRODUCT_URL = "https://world.openfoodfacts.org/api/v2/product/%s.json"
OFF_SEARCH_URL = "https://world.openfoodfacts.org/cgi/search.pl"
OFF_FIELDS = "code,product_name,generic_name,brands,quantity,categories_tags,image_front_url,image_front_small_url,serving_size,nutriments,nutriscore_grade"
SEARCH_INTERVAL = 6.0

_search_lock = threading.Lock()
_last_search = [0.0]
_jobs, _jobs_lock = {}, threading.Lock()

# OFF category tag (after the language prefix) -> our type name (an aisle). The first
# mapped tag in reverse order wins, because OFF lists categories generic -> specific.
OFF_TYPES = {
    # dairy, eggs and their alternatives
    "dairies": "Dairy & eggs", "dairy-products": "Dairy & eggs", "milks": "Dairy & eggs",
    "plant-based-milks": "Dairy & eggs", "yogurts": "Dairy & eggs", "cheeses": "Dairy & eggs",
    "eggs": "Dairy & eggs", "creamers": "Dairy & eggs", "butters": "Dairy & eggs",
    "fermented-milk-products": "Dairy & eggs",
    # drinks
    "beverages": "Drinks", "drinks": "Drinks", "waters": "Drinks", "sodas": "Drinks",
    "fruit-juices": "Drinks", "juices": "Drinks", "coffees": "Drinks", "teas": "Drinks",
    "beers": "Drinks", "wines": "Drinks", "plant-based-beverages": "Drinks",
    # canned and jarred
    "canned-foods": "Canned & jarred", "preserves": "Canned & jarred", "jams": "Canned & jarred",
    "soups": "Canned & jarred", "broths": "Canned & jarred", "pickles": "Canned & jarred",
    "olives": "Canned & jarred", "nut-butters": "Canned & jarred",
    # snacks
    "snacks": "Snacks", "salty-snacks": "Snacks", "sweet-snacks": "Snacks",
    "biscuits-and-cakes": "Snacks", "candies": "Snacks", "chocolates": "Snacks",
    "crisps": "Snacks", "nuts": "Snacks",
    # frozen
    "frozen-foods": "Frozen", "ice-creams": "Frozen", "frozen-desserts": "Frozen",
    # bakery
    "breads": "Bakery", "bakery-products": "Bakery", "viennoiseries": "Bakery", "cakes": "Bakery",
    # meat and seafood
    "meats": "Meat & seafood", "seafood": "Meat & seafood", "fishes": "Meat & seafood",
    "poultry": "Meat & seafood", "prepared-meats": "Meat & seafood",
    # produce
    "fruits-and-vegetables": "Produce", "fruits": "Produce", "vegetables": "Produce",
    "legumes": "Produce", "fresh-vegetables": "Produce", "fresh-fruits": "Produce",
    # condiments and oils
    "condiments": "Oils & condiments", "sauces": "Oils & condiments",
    "oils-and-fats": "Oils & condiments", "vinegars": "Oils & condiments",
    # baking and spices
    "spices": "Baking & spices", "sweeteners": "Baking & spices", "baking-aids": "Baking & spices",
    "flours": "Baking & spices",
    # grains
    "cereals-and-potatoes": "Pasta, rice & grains", "cereal-grains": "Pasta, rice & grains",
    "pastas": "Pasta, rice & grains", "rices": "Pasta, rice & grains",
    "cereals-and-their-products": "Pasta, rice & grains",
    # household and personal care
    "cleaning-products": "Household", "household-products": "Household", "laundry-detergents": "Household",
    "cosmetics": "Personal care", "hygiene": "Personal care", "body-care": "Personal care",
    "toothpastes": "Personal care", "shampoos": "Personal care",
}


# ------------------------------------------------------------------ store sections
def _aisles(db=None):
    """Aisle rows (id, name, sort, keywords); the built-in defaults when there is no db."""
    if db is not None:
        return db.execute("SELECT * FROM aisles ORDER BY sort, name").fetchall()
    return [{"id": i + 1, "name": n, "sort": i, "keywords": k} for i, (n, k) in enumerate(dbmod.DEFAULT_AISLES)]


def _tag(category):
    return re.sub(r"^[a-z]{2}:", "", str(category or "").strip().lower())


def _word_match(keyword, text):
    kw = ing.norm_name(keyword)
    return bool(kw) and re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", text) is not None


def _existing_type(db, name, item):
    """Aisle of an older product with the same normalized name or item (product match first)."""
    labels = [ing.norm_name(name), ing.norm_name(item or "")]
    labels = [l for l in labels if l]
    if not labels:
        return None
    for r in db.execute("SELECT name, item, aisle_id FROM products WHERE aisle_id IS NOT NULL ORDER BY id"):
        own = [ing.norm_name(r["name"]), ing.norm_name(r["item"] or "")]
        if any(l in own for l in labels):
            return r["aisle_id"]
    return None


def classify(name, item="", categories=(), db=None):
    """The store section (an aisles row) for a product: existing product match, then OFF
    category tags, then the aisle keyword lists, else Other."""
    aisles = _aisles(db)
    by_name = {a["name"]: a for a in aisles}
    other = by_name.get("Other") or aisles[-1]
    if db is not None:
        aid = _existing_type(db, name, item)
        if aid is not None:
            for a in aisles:
                if a["id"] == aid:
                    return a
    for cat in reversed(list(categories or ())):
        wanted = OFF_TYPES.get(_tag(cat))
        if wanted and wanted in by_name:
            return by_name[wanted]
    text = ing.norm_name(" ".join(x for x in (item, name) if x))
    best = None
    for a in aisles:
        for kw in (a["keywords"] or "").split(","):
            if not kw.strip() or not _word_match(kw, text):
                continue
            # the head noun usually ends the name ("olive oil" is an oil), then the longest keyword wins
            score = (text.endswith(ing.norm_name(kw)), len(kw))
            if best is None or score > best[0]:
                best = (score, a)
    return best[1] if best else other


# -------------------------------------------------------------------- name splitting
_SIZE_UNITS = (r"fl\.?\s*oz|fluid\s+ounces?|gallons?|gal|quarts?|qt|pints?|pt|pounds?|lbs?|ounces?|oz|"
               r"kilograms?|kgs?|grams?|gr|g|liters?|litres?|milliliters?|millilitres?|ml|l|"
               r"count|ct|packs?|pk|packets?|pieces?|pcs?")
_SIZE_RE = re.compile(r"(?<![\w/.])(\d+(?:\.\d+)?(?:\s*/\s*\d+)?|\d+/\d+)\s*(" + _SIZE_UNITS + r")(?!\w)\.?", re.I)


def _known_brands(db=None):
    brands = set()
    if db is not None:
        for r in db.execute("SELECT brand FROM products WHERE brand IS NOT NULL AND brand<>''"):
            brands.add(r["brand"].strip())
        row = db.execute("SELECT value FROM settings WHERE key='brands'").fetchone()
        if row and row["value"]:
            try:
                val = json.loads(row["value"])
            except ValueError:
                val = str(row["value"]).split(",")
            if isinstance(val, str):
                val = [val]
            brands.update(str(x).strip() for x in val if str(x).strip())
    return sorted((b for b in brands if b), key=len, reverse=True)


def split_name(name, db=None):
    """'Horizon Organic 2% Milk 1 gal' -> {brand?, item, size_text}. The known brand is
    taken first (local products + settings.brands), then a unit size, the rest is the item.
    Only a suggestion: the add-product form always lets the user edit it."""
    text = " ".join((name or "").split())
    out = {"item": text, "size_text": ""}
    if not text:
        return out
    m = _SIZE_RE.search(text)
    if m:
        out["size_text"] = " ".join(m.group(0).rstrip(".").split())
        text = (text[:m.start()] + " " + text[m.end():]).strip()
    for brand in _known_brands(db):
        if re.search(r"(?<!\w)" + re.escape(brand) + r"(?!\w)", text, re.I):
            out["brand"] = brand
            text = re.sub(r"(?<!\w)" + re.escape(brand) + r"(?!\w)", " ", text, count=1, flags=re.I).strip()
            break
    item = re.sub(r"^\d+(?:\.\d+)?%\s*", "", text).strip(" -,")
    out["item"] = item or out["item"]
    return out


# ------------------------------------------------------------------ Open Food Facts
def _get_json(url, timeout=6):
    rq = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


_NUTRI = (("calories", "energy-kcal", 1), ("fat", "fat", 1), ("saturated_fat", "saturated-fat", 1), ("carbs", "carbohydrates", 1),
          ("sugars", "sugars", 1), ("fiber", "fiber", 1), ("protein", "proteins", 1), ("sodium_mg", "sodium", 1000), ("cholesterol_mg", "cholesterol", 1000))


def _nutrition(nutriments, grade=""):
    """OFF nutriments -> {"per_100g": {...}, "per_serving": {...}, "grade": "b"}; {} when OFF has none.
    Grams except calories (kcal) and the *_mg keys."""
    n = nutriments or {}
    out = {}
    for label, suffix in (("per_100g", "_100g"), ("per_serving", "_serving")):
        vals = {}
        for key, off, mult in _NUTRI:
            v = n.get(off + suffix)
            if v is None and off == "energy-kcal" and n.get("energy" + suffix) is not None:
                try: v = float(n["energy" + suffix]) / 4.184      # kJ only
                except (TypeError, ValueError): v = None
            try: v = None if v is None else round(float(v) * mult, 1)
            except (TypeError, ValueError): v = None
            if v is not None: vals[key] = v
        if vals: out[label] = vals
    if out and grade and str(grade).lower() in "abcde" and len(str(grade)) == 1: out["grade"] = str(grade).lower()
    return out


def _off_record(p):
    """One OFF product JSON -> the few fields the catalog uses ('' when absent)."""
    cats = p.get("categories_tags") or []
    return {"code": str(p.get("code") or ""),
            "name": (p.get("product_name") or "").strip(),
            "generic_name": (p.get("generic_name") or "").strip(),
            "brands": (p.get("brands") or "").strip(),
            "quantity": (p.get("quantity") or "").strip(),
            "categories": [str(c) for c in cats if c],
            "image_url": p.get("image_front_url") or "",
            "image_small": p.get("image_front_small_url") or "",
            "serving_size": (p.get("serving_size") or "").strip(),
            "nutrition": _nutrition(p.get("nutriments"), p.get("nutriscore_grade") or "")}


def off_product(code):
    """OFF product by barcode -> record or None. Any failure is a plain miss."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if not code:
        return None
    try:
        data = _get_json(OFF_PRODUCT_URL % urllib.parse.quote(code) + "?fields=" + OFF_FIELDS)
    except Exception:
        return None
    prod = (data or {}).get("product") or {}
    if not prod:
        return None
    rec = _off_record(prod)
    rec["code"] = rec["code"] or code
    return rec if (rec["name"] or rec["generic_name"]) else None


def off_search(q, wait=False, limit=10):
    """OFF text search -> [records]. At most one search per 6 s: returns [] when throttled,
    or sleeps until the slot is free when wait=True. Failures return []."""
    q = (q or "").strip()
    if not q:
        return []
    with _search_lock:
        gap = SEARCH_INTERVAL - (time.monotonic() - _last_search[0])
        if gap > 0:
            if not wait:
                return []
            time.sleep(gap)
        _last_search[0] = time.monotonic()
    params = {"search_terms": q, "search_simple": "1", "action": "process", "json": "1",
              "page_size": str(limit), "fields": OFF_FIELDS}
    try:
        data = _get_json(OFF_SEARCH_URL + "?" + urllib.parse.urlencode(params))
    except Exception:
        return []
    out = []
    for p in (data or {}).get("products") or []:
        rec = _off_record(p)
        if rec["name"] or rec["generic_name"]:
            out.append(rec)
    return out


def draft(info):
    """Draft product fields from an OFF record: name, item, brand, size_text, unit,
    image_url, thumb_url (categories stay on the dict for the caller to classify with)."""
    name = info.get("name") or info.get("generic_name") or ""
    out = {"name": name}
    item = (info.get("generic_name") or "").strip()
    if item and ing.norm_name(item) != ing.norm_name(name):
        out["item"] = item
    brands = [b.strip() for b in (info.get("brands") or "").split(",") if b.strip()]
    if brands:
        out["brand"] = brands[0]
    size = (info.get("quantity") or "").strip()
    if size:
        out["size_text"] = split_name(size)["size_text"] or size
        unit = ing.parse_ingredient(size)["unit"]
        if unit:
            out["unit"] = unit
    if info.get("serving_size"):
        out["serving_size"] = info["serving_size"]
    if info.get("nutrition"):
        out["nutrition"] = info["nutrition"]
    if info.get("image_url"):
        out["image_url"] = info["image_url"]
    if info.get("image_small"):
        out["thumb_url"] = info["image_small"]
    if info.get("categories"):
        out["categories"] = list(info["categories"])
    return out


# --------------------------------------------------------------------- suggestions
def _aisle_name(db, aid):
    if aid is None:
        return None
    r = db.execute("SELECT name FROM aisles WHERE id=?", (aid,)).fetchone()
    return r["name"] if r else None


def suggest(db, q):
    """Autocomplete for the add-product form: local products and brands first, then OFF."""
    q = (q or "").strip()
    ql, qn = q.lower(), ing.norm_name(q)
    out, seen = [], set()

    def add(entry):
        key = (ing.norm_name(entry.get("item") or ""), ing.norm_name(entry.get("brand") or ""))
        if key in seen:
            return
        seen.add(key)
        out.append(entry)

    for p in db.execute("SELECT * FROM products ORDER BY name"):
        item = p["item"] or split_name(p["name"], db)["item"]
        brand = p["brand"] or ""
        if q and not (ql in (p["name"] or "").lower() or ql in item.lower() or ql in brand.lower()):
            continue
        add({"item": item, "brand": brand, "type": _aisle_name(db, p["aisle_id"]),
             "type_id": p["aisle_id"], "size_text": p["size_text"] or "",
             "barcode": p["barcode"] or "", "image_url": p["image_url"] or "", "source": "local"})
    if qn:
        for rec in off_search(q):
            item = rec["generic_name"] or rec["name"]
            brand = (rec["brands"].split(",")[0].strip() if rec["brands"] else "")
            aisle = classify(rec["name"], item, rec["categories"], db=db)
            add({"item": item, "brand": brand, "type": aisle["name"], "type_id": aisle["id"],
                 "size_text": rec["quantity"], "barcode": rec["code"],
                 "image_url": rec["image_small"] or rec["image_url"], "source": "off"})
    return out


# ---------------------------------------------------------------------- tree view
def _item_entries(item, prods):
    """One item entry per convertible unit family: qty adds the brands whose units convert."""
    left = sorted(prods, key=lambda p: ((p.get("brand") or "").lower(), (p.get("name") or "").lower()))
    out = []
    while left:
        unit = left[0].get("unit") or ""
        same = [p for p in left if sc.convert(1, p.get("unit") or "", unit) is not None]
        qty = sum(sc.convert(p.get("qty") or 0, p.get("unit") or "", unit) or 0 for p in same)
        out.append({"item": item, "qty": round(qty, 3), "unit": unit,
                    "low": any(p.get("low") for p in same),
                    "next_expiry": min([p["next_expiry"] for p in same if p.get("next_expiry")], default=None),
                    "products": same})
        left = [p for p in left if p not in same]
    return out


def tree(rows, aisles=()):
    """Product rows -> [{type_id,type,count,items:[{item,qty,unit,low,next_expiry,products}]}]."""
    order = {a["id"]: a["sort"] for a in aisles}
    names = {a["id"]: a["name"] for a in aisles}
    other_id = next((a["id"] for a in aisles if a["name"] == "Other"), None)
    types = {}
    for r in rows:
        key = r.get("type_id") if r.get("type_id") is not None else other_id
        t = types.setdefault(key, {"type_id": key, "type": names.get(key) or r.get("type") or "Other",
                                   "count": 0, "items": {}})
        t["count"] += 1
        item = (r.get("item") or r.get("name") or "").strip()
        t["items"].setdefault(item, []).append(r)
    out = []
    for t in types.values():
        items = []
        for item, prods in t["items"].items():
            items.extend(_item_entries(item, prods))
        items.sort(key=lambda e: (e["item"].lower(), e["unit"]))
        out.append({"type_id": t["type_id"], "type": t["type"], "count": t["count"], "items": items})
    out.sort(key=lambda t: (order.get(t["type_id"], 10 ** 6), t["type"]))
    return out


# ---------------------------------------------------------------------- product photos
def photo_candidates(db, p):
    """[{source:'off'|'commons',url,thumb,credit}] for a product: barcode image, OFF search, Commons."""
    out, seen = [], set()

    def add(source, url, thumb, credit):
        if not url or url in seen:
            return
        seen.add(url)
        out.append({"source": source, "url": url, "thumb": thumb or url, "credit": credit})

    if (p["barcode"] or "").strip():
        rec = off_product(p["barcode"])
        if rec:
            add("off", rec["image_url"], rec["image_small"], "Open Food Facts")
    item = p["item"] or split_name(p["name"], db)["item"]
    brand = p["brand"] or ""
    for rec in off_search(" ".join(x for x in (brand, item) if x))[:3]:
        add("off", rec["image_url"], rec["image_small"], "Open Food Facts")
    from . import images
    found = images.commons_image(item)
    if found:
        add("commons", found.get("url"), found.get("thumb_url"), found.get("credit") or "")
    return out


def set_photo(db, pid, data_dir, data_base64=None, url=None, credit=""):
    """Store an uploaded or downloaded photo for a product. Raises ValueError/ImageError."""
    from . import images
    if data_base64:
        res = images.from_upload(data_base64, data_dir, "products", pid)
    elif url:
        if url.startswith("/img/"):
            res = {"url": url}
        else:
            res = images.download_and_store(url, data_dir, "products", pid)
            if not res:
                raise ValueError("could not fetch the image")
    else:
        raise ValueError("missing field: data_base64 or url")
    db.execute("UPDATE products SET image_url=?, image_credit=? WHERE id=?", (res["url"], credit or "", pid))
    return res


def clear_photo(db, pid, data_dir):
    """Forget the photo and remove the stored files (both possible extensions)."""
    import pathlib
    p = sc.get_product(db, pid)
    old = (p["image_url"] or "") if p else ""
    db.execute("UPDATE products SET image_url='', image_credit='' WHERE id=?", (pid,))
    if old.startswith("/img/"):
        for ext in ("jpg", "webp"):
            for name in ("%s.%s" % (pid, ext), "%s.t.%s" % (pid, ext)):
                f = pathlib.Path(data_dir) / "images" / "products" / name
                try:
                    f.unlink()
                except OSError:
                    pass


# ------------------------------------------------------------------------- enrich job
def needs_enrich(p):
    if p["details_ok"]: return False
    return ((p["nutrition"] or "{}") in ("", "{}") or not (p["image_url"] or "").strip() or not (p["brand"] or "").strip()
            or p["aisle_id"] is None or not (p["item"] or "").strip())


def _fill_product(db, p, info, data_dir, overwrite, filled):
    """Fill missing photo/brand/type/item from one OFF record; never overwrites a user value."""
    sets = {}
    if overwrite or not (p["brand"] or "").strip():
        brands = [b.strip() for b in (info.get("brands") or "").split(",") if b.strip()]
        if brands:
            sets["brand"] = brands[0]
            filled["brand"] += 1
    if overwrite or not (p["item"] or "").strip():
        item = info.get("generic_name") or split_name(info.get("name") or p["name"])["item"]
        if item:
            sets["item"] = item
            filled["item"] += 1
    if overwrite or p["aisle_id"] is None:
        row = classify(p["name"], sets.get("item") or p["item"] or "", info.get("categories") or (), db=db)
        if row:
            sets["aisle_id"] = row["id"]
            filled["type"] += 1
    if (overwrite or not (p["serving_size"] or "").strip()) and info.get("serving_size"):
        sets["serving_size"] = info["serving_size"]
    if (overwrite or (p["nutrition"] or "{}") in ("", "{}")) and info.get("nutrition"):
        sets["nutrition"] = json.dumps(info["nutrition"])
    if (overwrite or not (p["size_text"] or "").strip()) and info.get("quantity"):
        sets["size_text"] = split_name(info["quantity"])["size_text"] or info["quantity"]
    if overwrite or not (p["image_url"] or "").strip():
        if info.get("image_url"):
            from . import images
            res = images.download_and_store(info["image_url"], data_dir, "products", p["id"])
            if res:
                sets["image_url"] = res["url"]
                filled["photo"] += 1
    if sets:
        db.execute("UPDATE products SET " + ",".join(k + "=?" for k in sets) + " WHERE id=?",
                   list(sets.values()) + [p["id"]])


def _run_enrich(job, ids, make_db, data_dir, overwrite):
    db = None
    try:
        db = make_db()
        for pid in ids:
            p = sc.get_product(db, pid)
            if p is not None:
                info = off_product(p["barcode"]) if (p["barcode"] or "").strip() else None
                photo_only = False
                if not info:
                    found = off_search(p["name"], wait=True)
                    want = set(ing.norm_name(p["name"]).split())
                    for rec in found:   # a name-only product only adopts a record that actually names it (brand included)
                        have = set(ing.norm_name(" ".join([rec["name"], rec["brands"]])).split())
                        if want and want <= have:
                            info = rec
                            break
                    if not info and not (p["image_url"] or "").strip():
                        from . import images
                        cm = images.commons_image(p["item"] or split_name(p["name"], db)["item"] or p["name"])
                        if cm and cm.get("url"):
                            res = images.download_and_store(cm["url"], data_dir, "products", p["id"])
                            if res:
                                db.execute("UPDATE products SET image_url=?, image_credit=? WHERE id=?",
                                           (res["url"], cm.get("credit") or "Wikimedia Commons", p["id"]))
                                job["filled"]["photo"] += 1
                                db.commit()
                if info:
                    _fill_product(db, p, info, data_dir, overwrite, job["filled"])
                db.execute("UPDATE products SET enriched_at=? WHERE id=?", (time.strftime("%Y-%m-%d"), pid))
                db.commit()
            job["done"] += 1
        job["state"] = "done"
    except Exception as e:   # the job is best-effort; the next runs the rest
        job["state"] = "error"
        job["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        if db is not None:
            db.close()


RETRY_DAYS = 7


def sweep(app, limit=20):
    """Look up every product that still lacks details and was not tried in the last RETRY_DAYS days,
    in every household. Runs inline (the OFF search is throttled), meant for the background loop."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - RETRY_DAYS * 86400))
    for hid in app.household_ids():
        db = app.db(hid)
        try:
            ids = [r["id"] for r in db.execute("SELECT * FROM products ORDER BY id")
                   if needs_enrich(r) and (not r["enriched_at"] or r["enriched_at"] <= cutoff)][:limit]
        finally:
            db.close()
        if ids:
            job = {"state": "running", "done": 0, "total": len(ids), "filled": {"photo": 0, "brand": 0, "type": 0, "item": 0}}
            _run_enrich(job, ids, lambda h=hid: app.db(h), app.cfg["DATA_DIR"], False)


def start_enrich(ids, make_db, data_dir, overwrite=False):
    """Run the enrich job on a background daemon thread; returns the job id."""
    job = {"state": "running", "done": 0, "total": len(ids),
           "filled": {"photo": 0, "brand": 0, "type": 0, "item": 0}}
    job_id = secrets.token_hex(6)
    with _jobs_lock:
        _jobs[job_id] = job
    threading.Thread(target=_run_enrich, args=(job, list(ids), make_db, data_dir, overwrite), daemon=True).start()
    return job_id


def job(job_id):
    with _jobs_lock:
        j = _jobs.get(job_id)
        return dict(j, filled=dict(j["filled"])) if j else None
