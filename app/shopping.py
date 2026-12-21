"""Shopping helper: merge recipe ingredients, subtract what stock covers, write the rest to the shop list.
Used by the lists routes and, in Python, by recipes/planner. No HTTP here."""
from . import ingredients as ing, stockcore


def _merge(groups):
    """Sum ingredients across groups per (matched name, unit family), in base units.

    A group is (ingredients, factor) and an ingredient is a parsed dict or a string.
    Returns [{name, unit, family, base, has_qty}] with the first-seen unit, the
    summed base quantity and has_qty False for 'to taste' style items.
    """
    merged = []
    for items, factor in groups:
        factor = float(factor or 1.0)
        for raw in items or []:
            i = ing.parse_ingredient(raw) if isinstance(raw, str) else raw
            name = (i.get("name") or "").strip()
            if not name:
                continue
            unit, qty = i.get("unit") or "", i.get("qty")
            base, family = ing.to_base((qty or 0.0) * factor, unit)
            m = next((m for m in merged if m["family"] == family and ing.names_match(m["name"], name)), None)
            if m is None:
                m = {"name": name, "unit": unit, "family": family, "base": 0.0, "has_qty": False}
                merged.append(m)
            if qty is None:
                continue
            m["base"] += base
            m["has_qty"] = True
    return merged


def add_missing(db, backend, groups, only_missing=True, source=""):
    """Add what the groups need but stock does not cover to the shop list.

    -> {added:[{content,id,name}], covered:[name], skipped:[name], unknown:[name]}.
    skipped = already open on the shop list; unknown = stock exists in another unit
    family (still added, it cannot be subtracted). `source` labels the caller.
    """
    out = {"added": [], "covered": [], "skipped": [], "unknown": []}
    existing = [ing.parse_ingredient(t["content"])["name"] for t in backend.list_tasks("shop")]
    for m in _merge(groups):
        need = ing.from_base(m["base"], m["family"], m["unit"]) if m["has_qty"] else None
        chk = stockcore.check_ingredient(db, {"qty": need, "unit": m["unit"], "name": m["name"]})
        status = chk["status"]
        if only_missing and status == "have":
            out["covered"].append(m["name"])
            continue
        # partial: buy the shortfall; missing/unknown_unit: buy the whole need
        qty = chk["missing_qty"] if only_missing and status == "partial" else need
        if any(e and ing.names_match(e, m["name"]) for e in existing):
            out["skipped"].append(m["name"])
            continue
        content = ing.fmt_qty(qty, m["unit"], m["name"])
        task = backend.add_task("shop", content)
        out["added"].append({"content": content, "id": task["id"], "name": m["name"]})
        if status == "unknown_unit":
            out["unknown"].append(m["name"])
        existing.append(m["name"])
    return out
