"""Custom fields (userfields) on products, recipes, chores, equipment and batteries. See API.md."""
import json, re, sqlite3
from datetime import date
from .server import ApiError

ENTITIES = ("product", "recipe", "chore", "equipment", "battery")
TYPES = ("text", "number", "date", "bool", "select")
NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,30}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

def _body(req):
    body = req.json if req.json is not None else {}
    if not isinstance(body, dict): raise ApiError(400, "expected a JSON object")
    return body

def _entity(value):
    if value not in ENTITIES: raise ApiError(400, "entity must be one of: " + ", ".join(ENTITIES))
    return value

def _int(value, field):
    try: return int(value)
    except (TypeError, ValueError): raise ApiError(400, field + " must be a number")

def _options(raw, ftype):
    """Options only mean something for select fields; normalize to a list of non-empty strings."""
    if ftype != "select": return []
    if raw is None: raw = []
    if not isinstance(raw, list): raise ApiError(400, "options must be a list")
    opts = [str(o) for o in raw if str(o) != ""]
    if not opts: raise ApiError(400, "select fields need at least one option")
    return opts

def _field(row):
    return {"id": row["id"], "entity": row["entity"], "name": row["name"], "label": row["label"],
            "type": row["type"], "options": json.loads(row["options"] or "[]"), "sort": row["sort"]}

def _row(req, fid):
    row = req.db.execute("SELECT * FROM userfields WHERE id=?", (fid,)).fetchone()
    if not row: raise ApiError(404, "field not found")
    return row

def _value(ftype, options, raw):
    """Validate one value by type. Returns the TEXT to store, or None when it should be cleared."""
    if raw is None: return None
    if isinstance(raw, (list, dict)): raise ApiError(400, "value must be a string, number or boolean")
    if isinstance(raw, str) and raw.strip() == "": return None   # empty string clears
    if ftype == "bool":
        if isinstance(raw, bool): return "1" if raw else "0"
        s = str(raw).strip().lower()
        if s in ("1", "true", "yes", "on"): return "1"
        if s in ("0", "false", "no", "off"): return "0"
        raise ApiError(400, "bool value must be true or false")
    s = str(raw)
    if ftype == "text":
        if len(s) > 500: raise ApiError(400, "text value is longer than 500 characters")
        return s
    if ftype == "number":
        try: f = float(s)
        except ValueError: raise ApiError(400, "not a number: " + s)
        if f != f or f in (float("inf"), float("-inf")): raise ApiError(400, "not a number: " + s)
        return s.strip()
    if ftype == "date":
        s = s.strip()
        if not DATE_RE.fullmatch(s): raise ApiError(400, "date must be YYYY-MM-DD")
        try: return date.fromisoformat(s).isoformat()
        except ValueError: raise ApiError(400, "bad date: " + s)
    if ftype == "select":
        if s not in options: raise ApiError(400, "value must be one of: " + ", ".join(options))
        return s
    raise ApiError(400, "unknown field type: " + ftype)

def list_fields(req):
    entity = req.arg("entity")
    if entity:
        entity = _entity(entity)
        rows = req.db.execute("SELECT * FROM userfields WHERE entity=? ORDER BY sort, id", (entity,)).fetchall()
    else:
        rows = req.db.execute("SELECT * FROM userfields ORDER BY entity, sort, id").fetchall()
    return [_field(r) for r in rows]

def create_field(req):
    body = _body(req)
    entity = _entity(body.get("entity"))
    name = str(body.get("name") or "").strip()
    if not NAME_RE.fullmatch(name): raise ApiError(400, "name must be a lowercase slug like 'warranty_months'")
    label = str(body.get("label") or "").strip() or name
    ftype = body.get("type") or "text"
    if ftype not in TYPES: raise ApiError(400, "type must be one of: " + ", ".join(TYPES))
    options = _options(body.get("options"), ftype)
    sort = _int(body.get("sort") or 0, "sort")
    try:
        cur = req.db.execute("INSERT INTO userfields(entity,name,label,type,options,sort) VALUES(?,?,?,?,?,?)",
                             (entity, name, label, ftype, json.dumps(options), sort))
    except sqlite3.IntegrityError:
        raise ApiError(400, "field '%s' already exists on %s" % (name, entity))
    return _field(_row(req, cur.lastrowid))

def update_field(req):
    row = _row(req, int(req.params["id"]))
    body = _body(req)
    fields = {}
    if "name" in body:
        name = str(body["name"] or "").strip()
        if not NAME_RE.fullmatch(name): raise ApiError(400, "name must be a lowercase slug like 'warranty_months'")
        fields["name"] = name
    if "label" in body: fields["label"] = str(body["label"] or "").strip() or fields.get("name", row["name"])
    ftype = body.get("type", row["type"])
    if ftype not in TYPES: raise ApiError(400, "type must be one of: " + ", ".join(TYPES))
    if "type" in body: fields["type"] = ftype
    if "options" in body or "type" in body:
        fields["options"] = json.dumps(_options(body.get("options", json.loads(row["options"] or "[]")), ftype))
    if "sort" in body: fields["sort"] = _int(body["sort"], "sort")
    if fields:
        try:
            req.db.execute("UPDATE userfields SET " + ", ".join(k + "=?" for k in fields) + " WHERE id=?",
                           (*fields.values(), row["id"]))
        except sqlite3.IntegrityError:
            raise ApiError(400, "field '%s' already exists on %s" % (fields.get("name"), row["entity"]))
    if "type" in fields or "options" in fields:
        # values that no longer fit the field are dropped rather than returned as junk
        opts = json.loads(fields.get("options", row["options"] or "[]"))
        for v in req.db.execute("SELECT entity_id, value FROM userfield_values WHERE field_id=?", (row["id"],)).fetchall():
            try: _value(ftype, opts, v["value"])
            except ApiError:
                req.db.execute("DELETE FROM userfield_values WHERE field_id=? AND entity_id=?", (row["id"], v["entity_id"]))
    return _field(_row(req, row["id"]))

def delete_field(req):
    row = _row(req, int(req.params["id"]))
    req.db.execute("DELETE FROM userfield_values WHERE field_id=?", (row["id"],))
    req.db.execute("DELETE FROM userfields WHERE id=?", (row["id"],))
    return {"ok": True}

def _values(req, entity, eid):
    rows = req.db.execute("SELECT f.name, v.value FROM userfield_values v JOIN userfields f ON f.id=v.field_id "
                          "WHERE v.entity=? AND v.entity_id=? ORDER BY f.sort, f.id", (entity, eid)).fetchall()
    return {r["name"]: r["value"] for r in rows}

def get_values(req):
    return _values(req, _entity(req.params["entity"]), int(req.params["id"]))

def bulk_values(req):
    entity = _entity(req.params["entity"])
    rows = req.db.execute("SELECT v.entity_id, f.name, v.value FROM userfield_values v JOIN userfields f ON f.id=v.field_id "
                          "WHERE v.entity=? ORDER BY v.entity_id, f.sort, f.id", (entity,)).fetchall()
    out = {}
    for r in rows: out.setdefault(str(r["entity_id"]), {})[r["name"]] = r["value"]
    return out

def put_values(req):
    entity = _entity(req.params["entity"])
    eid = int(req.params["id"])
    body = _body(req)
    known = {r["name"]: r for r in req.db.execute("SELECT * FROM userfields WHERE entity=?", (entity,)).fetchall()}
    clean = {}
    for name, raw in body.items():
        row = known.get(name)
        if row is None: raise ApiError(400, "unknown field: " + name)
        clean[row["id"]] = _value(row["type"], json.loads(row["options"] or "[]"), raw)
    for fid, val in clean.items():   # only written after every value validated
        if val is None:
            req.db.execute("DELETE FROM userfield_values WHERE entity=? AND entity_id=? AND field_id=?", (entity, eid, fid))
        else:
            req.db.execute("INSERT INTO userfield_values(entity,entity_id,field_id,value) VALUES(?,?,?,?) "
                           "ON CONFLICT(entity,entity_id,field_id) DO UPDATE SET value=excluded.value", (entity, eid, fid, val))
    return _values(req, entity, eid)

ROUTES = [
    ("GET", r"/api/userfields", list_fields),
    ("POST", r"/api/userfields", create_field),
    ("PUT", r"/api/userfields/(?P<id>\d+)", update_field),
    ("DELETE", r"/api/userfields/(?P<id>\d+)", delete_field),
    ("GET", r"/api/userfields/values/(?P<entity>[a-z]+)", bulk_values),
    ("GET", r"/api/userfields/values/(?P<entity>[a-z]+)/(?P<id>\d+)", get_values),
    ("PUT", r"/api/userfields/values/(?P<entity>[a-z]+)/(?P<id>\d+)", put_values),
]
