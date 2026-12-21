"""Stock data layer shared by stock, shopping, recipes and planner. All functions take an sqlite3 connection `db`.
Quantities on stock entries are stored in the product's own `unit` (canonical, see ingredients.canon_unit)."""
from datetime import date, timedelta
from . import ingredients as ing

def _today(): return date.today().isoformat()

def get_product(db, pid): return db.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()

def find_product(db, name):
    """Best product for a free-text name (exact normalized name or alias first, then names_match). None if no match."""
    n = ing.norm_name(name)
    if not n: return None
    rows = db.execute("SELECT * FROM products").fetchall()
    for r in rows:
        if ing.norm_name(r["name"]) == n or ing.norm_name(r["item"] or "") == n or any(ing.norm_name(a) == n for a in (r["aliases"] or "").split(",") if a.strip()): return r
    for r in rows:
        if ing.names_match(r["name"], name) or any(ing.names_match(a, name) for a in (r["aliases"] or "").split(",") if a.strip()): return r
    return None

def find_products(db, name):
    """ALL products that count as `name`: same generic item across brands (Horizon milk + Store milk both satisfy 'milk').
    Matches name, item and aliases via names_match / equal normalized text. Best match first (exact normalized before fuzzy)."""
    n = ing.norm_name(name)
    if not n: return []
    exact, fuzzy = [], []
    for r in db.execute("SELECT * FROM products").fetchall():
        labels = [r["name"], r["item"] or ""] + [a for a in (r["aliases"] or "").split(",") if a.strip()]
        labels = [l for l in labels if l.strip()]
        if any(ing.norm_name(l) == n for l in labels): exact.append(r)
        elif any(ing.names_match(l, name) for l in labels): fuzzy.append(r)
    return exact + fuzzy

def total_qty(db, pid):
    return db.execute("SELECT COALESCE(SUM(qty),0) FROM stock WHERE product_id=?", (pid,)).fetchone()[0]

def item_qty_in_unit(db, products, unit):
    """Sum stock of several products (brands/sizes of one item) in `unit`. Returns (qty or None if nothing convertible, any_stock:bool)."""
    total, any_stock, any_conv = 0.0, False, False
    for p in products:
        if total_qty(db, p["id"]) > 0: any_stock = True
        q = qty_in_unit(db, p["id"], unit)
        if q is not None and total_qty(db, p["id"]) > 0: total += q; any_conv = True
    return (total if (any_conv or not any_stock) else None), any_stock

def qty_in_unit(db, pid, unit):
    """Stock total of product expressed in `unit` (ingredient unit). None if the unit family differs from the product's."""
    p = get_product(db, pid); tot = total_qty(db, pid)
    pu, ru = ing.canon_unit(p["unit"]) or "", ing.canon_unit(unit) or ""
    if pu == ru: return tot
    base, fam = ing.to_base(tot, pu)
    return ing.from_base(base, fam, ru)

def convert(qty, from_unit, to_unit):
    """Convert qty between units; None when families differ."""
    base, fam = ing.to_base(qty, from_unit or "")
    return ing.from_base(base, fam, to_unit or "")

def log(db, pid, action, qty, note="", ref=""):
    db.execute("INSERT INTO stock_log(product_id,action,qty,note,ref) VALUES(?,?,?,?,?)", (pid, action, qty, note, ref))

def create_product(db, name, unit="", **kw):
    cols = {"barcode": None, "location_id": None, "min_stock": 0, "default_best_before_days": None, "aisle_id": None, "aliases": "", "notes": "", "image_url": ""}
    cols.update({k: v for k, v in kw.items() if k in cols})
    if cols["aisle_id"] is None:   # every product gets a Type (store section); Other only when nothing matches
        try:
            from . import catalog
            cols["aisle_id"] = catalog.classify(name, db=db)["id"]
        except Exception: pass
    cur = db.execute("INSERT INTO products(name,unit,barcode,location_id,min_stock,default_best_before_days,aisle_id,aliases,notes,image_url) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (name, ing.canon_unit(unit) or "", cols["barcode"], cols["location_id"], cols["min_stock"], cols["default_best_before_days"], cols["aisle_id"], cols["aliases"], cols["notes"], cols["image_url"]))
    return cur.lastrowid

def purchase(db, pid, qty, best_before=None, location_id=None, price=None, note=""):
    p = get_product(db, pid)
    if best_before is None and p["default_best_before_days"]:
        best_before = (date.today() + timedelta(days=int(p["default_best_before_days"]))).isoformat()
    loc = location_id or p["location_id"]
    cur = db.execute("INSERT INTO stock(product_id,qty,best_before,location_id,purchased,price) VALUES(?,?,?,?,?,?)", (pid, qty, best_before, loc, _today(), price))
    log(db, pid, "purchase", qty, note); return cur.lastrowid

def consume(db, pid, qty, spoiled=False, note="", ref=""):
    """Take qty (in the product's unit) from stock, earliest best-before first (opened first on ties). Returns amount consumed."""
    left, taken = float(qty), 0.0
    for e in db.execute("SELECT * FROM stock WHERE product_id=? AND qty>0 ORDER BY best_before IS NULL, best_before, opened DESC, id", (pid,)).fetchall():
        if left <= 1e-9: break
        use = min(e["qty"], left)
        if e["qty"] - use <= 1e-9: db.execute("DELETE FROM stock WHERE id=?", (e["id"],))
        else: db.execute("UPDATE stock SET qty=? WHERE id=?", (e["qty"] - use, e["id"]))
        left -= use; taken += use
    if taken > 0: log(db, pid, "spoil" if spoiled else "consume", taken, note, ref)
    return taken

def quick_add(db, text, best_before=None, location_id=None, task_id=None):
    """'2 cup flour' / 'milk' -> find or create product, add stock. Returns {product_id, name, qty, unit, created}."""
    p = ing.parse_ingredient(text); qty = p["qty"] if p["qty"] is not None else 1.0
    prod = find_product(db, p["name"]); created = False
    if not prod:
        pid = create_product(db, p["name"], p["unit"]); created = True; prod = get_product(db, pid)
    q = convert(qty, p["unit"], prod["unit"])
    if q is None: q = qty  # unit family mismatch: store the number as given
    entry = purchase(db, prod["id"], q, best_before=best_before, location_id=location_id)
    if task_id is not None: db.execute("UPDATE stock SET task_id=? WHERE id=?", (task_id, entry))
    return {"product_id": prod["id"], "name": prod["name"], "qty": q, "unit": prod["unit"], "created": created}

def undo_task_stock(db, task_id):
    """Take back what ticking a shopping item put in the pantry. Only what is left of that batch goes;
    anything already used stays used. -> {product_id, name, qty, unit} or None"""
    out = None
    for e in db.execute("SELECT * FROM stock WHERE task_id=?", (task_id,)).fetchall():
        p = get_product(db, e["product_id"])
        db.execute("DELETE FROM stock WHERE id=?", (e["id"],))
        log(db, p["id"], "consume", e["qty"], "shopping tick undone")
        out = {"product_id": p["id"], "name": p["name"], "qty": e["qty"], "unit": p["unit"]}
    return out

def check_ingredient(db, i, factor=1.0):
    """Compare one parsed ingredient dict {qty,unit,name} with stock, adding up every brand/size of the same item.
    -> {status: have|partial|missing|unknown_unit, need, unit, stock_qty, missing_qty, product_id (best match)}"""
    need = None if i.get("qty") is None else i["qty"] * factor
    prods = find_products(db, i["name"])
    out = {"name": i["name"], "unit": i.get("unit", ""), "need": need, "product_id": prods[0]["id"] if prods else None, "stock_qty": 0.0, "missing_qty": need}
    if not prods: out["status"] = "missing"; return out
    if need is None:
        out["status"] = "have" if any(total_qty(db, p["id"]) > 0 for p in prods) else "missing"; out["missing_qty"] = None; return out
    have, any_stock = item_qty_in_unit(db, prods, i.get("unit", ""))
    if have is None:
        out["status"] = "unknown_unit"; out["stock_qty"] = sum(total_qty(db, p["id"]) for p in prods); return out
    out["stock_qty"] = have
    if have + 1e-9 >= need: out["status"] = "have"; out["missing_qty"] = 0.0
    elif have > 1e-9: out["status"] = "partial"; out["missing_qty"] = need - have
    else: out["status"] = "missing"
    return out

def consume_ingredient(db, i, factor=1.0, ref=""):
    """Use an ingredient up from stock, earliest-expiring product of the item first (any brand). -> {name, used, status: used|short|none|unknown_unit}"""
    prods = find_products(db, i["name"])
    if not prods: return {"name": i["name"], "used": 0.0, "status": "none"}
    if i.get("qty") is None: return {"name": prods[0]["name"], "used": 0.0, "status": "none"}
    need = i["qty"] * factor; used_total, unknown = 0.0, False
    def soonest(p):  # earliest best-before among the product's entries, undated last
        r = db.execute("SELECT MIN(best_before) FROM stock WHERE product_id=? AND qty>0", (p["id"],)).fetchone()[0]
        return (r is None, r or "")
    for p in sorted(prods, key=soonest):
        if need <= 1e-9: break
        have_in_ing = qty_in_unit(db, p["id"], i.get("unit", ""))
        if have_in_ing is None: unknown = unknown or total_qty(db, p["id"]) > 0; continue
        take_ing = min(need, have_in_ing)
        if take_ing <= 1e-9: continue
        q = convert(take_ing, i.get("unit", ""), p["unit"])
        taken = consume(db, p["id"], q, note="cooked", ref=ref)
        got_ing = convert(taken, p["unit"], i.get("unit", "")) or 0.0
        used_total += got_ing; need -= got_ing
    status = "used" if need <= 1e-9 else ("unknown_unit" if unknown and used_total <= 1e-9 else "short")
    return {"name": prods[0]["item"] or prods[0]["name"], "used": used_total, "status": status}

def low_products(db):
    """Products at or below min_stock (min_stock>0). -> [{id,name,unit,qty,min_stock,need}] where need = min_stock*2-qty rounded up to min_stock top-up."""
    out = []
    for p in db.execute("SELECT * FROM products WHERE min_stock>0").fetchall():
        q = total_qty(db, p["id"])
        if q < p["min_stock"] - 1e-9: out.append({"id": p["id"], "name": p["name"], "unit": p["unit"], "qty": q, "min_stock": p["min_stock"], "need": p["min_stock"] - q})
    return out
