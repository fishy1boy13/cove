"""Ingredient parsing, units, name matching. Pure functions, no I/O.
parse_ingredient(text)->{qty,unit,name,note,raw}; canon_unit(u); to_base(qty,unit)->(base,family); from_base(base,family,unit)
norm_name(s); names_match(a,b); fmt_qty(qty,unit,name)."""
import re
from fractions import Fraction

# canonical unit -> (family, factor to family base). volume base ml, mass base g, other families are their own unit.
_UNITS = {
 "tsp": ("vol", 4.92892), "tbsp": ("vol", 14.7868), "cup": ("vol", 236.588), "ml": ("vol", 1.0), "l": ("vol", 1000.0), "floz": ("vol", 29.5735),
 "pint": ("vol", 473.176), "quart": ("vol", 946.353), "gallon": ("vol", 3785.41),
 "g": ("mass", 1.0), "kg": ("mass", 1000.0), "oz": ("mass", 28.3495), "lb": ("mass", 453.592),
 "clove": ("clove", 1.0), "can": ("can", 1.0), "pinch": ("pinch", 1.0), "slice": ("slice", 1.0), "piece": ("piece", 1.0),
 "bunch": ("bunch", 1.0), "package": ("package", 1.0), "stick": ("stick", 1.0), "head": ("head", 1.0), "dash": ("dash", 1.0),
 "": ("count", 1.0),
}
_ALIASES = {
 "teaspoon": "tsp", "teaspoons": "tsp", "tsps": "tsp", "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsps": "tbsp", "tbs": "tbsp", "tbl": "tbsp",
 "cups": "cup", "c": "cup", "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "mls": "ml", "liter": "l", "liters": "l", "litre": "l", "litres": "l",
 "fl oz": "floz", "fluid ounce": "floz", "fluid ounces": "floz", "pints": "pint", "pt": "pint", "quarts": "quart", "qt": "quart", "gallons": "gallon", "gal": "gallon",
 "gram": "g", "grams": "g", "gr": "g", "kilogram": "kg", "kilograms": "kg", "kgs": "kg", "ounce": "oz", "ounces": "oz", "ozs": "oz", "pound": "lb", "pounds": "lb", "lbs": "lb",
 "cloves": "clove", "cans": "can", "tin": "can", "tins": "can", "pinches": "pinch", "slices": "slice", "pieces": "piece", "pcs": "piece", "pc": "piece",
 "bunches": "bunch", "packages": "package", "pkg": "package", "packet": "package", "packets": "package", "sticks": "stick", "heads": "head", "dashes": "dash",
 "each": "", "ea": "", "x": "",
}
_VULGAR = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}
_DESC = {"fresh", "freshly", "chopped", "diced", "minced", "sliced", "large", "small", "medium", "finely", "roughly", "ripe", "whole", "optional", "of", "a", "an", "the",
         "grated", "shredded", "peeled", "crushed", "ground", "boneless", "skinless", "extra", "virgin", "organic", "to", "taste", "cooked", "raw", "dried", "packed"}
_NUM = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d*\.\d+|\d+)"

def canon_unit(u):
    u = (u or "").strip().lower().rstrip(".")
    u = _ALIASES.get(u, u)
    return u if u in _UNITS else None

def _num(s):
    s = s.strip()
    if " " in s:
        a, b = s.split(None, 1); return float(a) + float(Fraction(b))
    return float(Fraction(s)) if "/" in s else float(s)

def parse_ingredient(text):
    raw = (text or "").strip()
    t = raw
    for k, v in _VULGAR.items(): t = re.sub(r"(\d)\s*" + k, r"\1 " + v, t).replace(k, v)
    note = ""
    m = re.search(r"\(([^)]*)\)", t)
    if m: note = m.group(1).strip(); t = (t[:m.start()] + " " + t[m.end():])
    if "," in t:
        t, tail = t.split(",", 1); note = (note + "; " + tail.strip()).strip("; ")
    t = re.sub(r"\s+", " ", t).strip()
    qty, unit = None, ""
    m = re.match(r"^(" + _NUM + r")(?:\s*(?:-|–|to)\s*(" + _NUM + r"))?\s*(.*)$", t)
    if m:
        qty = _num(m.group(1)); t = m.group(3)
        m2 = re.match(r"^(fl\.? oz|fluid ounces?|[A-Za-z]+)\.?\s+(.*)$", t) or re.match(r"^([A-Za-z]+)\.?$", t)
        if m2:
            cu = canon_unit(m2.group(1).replace(".", ""))
            if cu is not None and m2.group(1).lower() not in ("x",) or (m2.group(1).lower() == "x"):
                unit = cu or ""; t = m2.group(2) if m2.lastindex and m2.lastindex >= 2 else ""
        t = re.sub(r"^of\s+", "", t)
    return {"qty": qty, "unit": unit, "name": t.strip() or raw, "note": note, "raw": raw}

def norm_name(s):
    s = re.sub(r"\([^)]*\)", " ", (s or "").lower())
    s = s.split(",")[0]
    words = []
    for w in re.findall(r"[a-z]+", s):
        if w in _DESC: continue
        if len(w) > 3 and w.endswith("ies"): w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("oes"): w = w[:-2]
        elif len(w) > 3 and w.endswith(("ches", "shes", "xes", "sses")): w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"): w = w[:-1]
        words.append(w)
    return " ".join(words)

def names_match(a, b):
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb: return False
    if na == nb: return True
    wa, wb = set(na.split()), set(nb.split())
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return len(short) >= 2 and short <= long_

def to_base(qty, unit):
    fam, f = _UNITS[canon_unit(unit) if canon_unit(unit) is not None else ""]
    return qty * f, fam

def from_base(base, family, unit):
    cu = canon_unit(unit)
    fam, f = _UNITS[cu if cu is not None else ""]
    return base / f if fam == family else None

def fmt_qty(qty, unit, name):
    if qty is None: return name
    q = round(qty, 2)
    s = ("%d" % q) if abs(q - round(q)) < 1e-9 else ("%g" % q)
    return " ".join(p for p in (s, unit or "", name) if p)
