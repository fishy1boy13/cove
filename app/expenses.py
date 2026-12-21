"""Money lane: shared expenses with splits, balances with simplified debts, settlements,
monthly summary and CSV export. See API.md "Money".

Every money calculation runs in integer cents; amounts only become floats when they are
stored in SQLite or written to JSON. `owed` is not a column: it is recomputed from the
stored split + shares, so a row always explains itself.
"""
import csv, io, json, re, sqlite3
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from .server import ApiError

SPLITS = ("equal", "percent", "exact", "shares")
CENT = Decimal("0.01")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


# --------------------------------------------------------------------- values
def _dec(value, field="amount"):
    """Parse a number exactly (via str, so a float 0.1 stays 0.1, not 0.10000000000000001)."""
    if isinstance(value, bool) or value is None:
        raise ApiError(400, "%s must be a number" % field)
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ApiError(400, "bad number for %s: %s" % (field, value))
    if not d.is_finite():
        raise ApiError(400, "bad number for %s: %s" % (field, value))
    return d


def _cents(value, field="amount"):
    """Money to integer cents; rejects anything finer than a cent."""
    d = _dec(value, field)
    if d != d.quantize(CENT):
        raise ApiError(400, "%s must have at most 2 decimals" % field)
    return int((d * 100).to_integral_value())


def _stored_cents(value):
    """Cents from a value already in the database; odd old data must not break a read."""
    try:
        d = Decimal(str(0 if value is None else value))
        if not d.is_finite():
            return 0
        return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return 0


def _money(cents):
    return cents / 100


def _date(value, field, default=None):
    if value in (None, ""):
        return default
    text = str(value).strip()
    if not _ISO_DATE.match(text):
        raise ApiError(400, "bad date for %s: %s (want YYYY-MM-DD)" % (field, value))
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ApiError(400, "bad date for %s: %s (want YYYY-MM-DD)" % (field, value))


def _name(value, field):
    text = str(value or "").strip()
    if not text:
        raise ApiError(400, "%s cannot be empty" % field)
    return text


def _body(req):
    body = req.json or {}
    if not isinstance(body, dict):
        raise ApiError(400, "expected a JSON object")
    return body


def _json(value, default):
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# --------------------------------------------------------------------- people
def people(req):
    """settings.people (editable on the Money tab), else names already used. Free-form: they are the
    people you split with, not Tailscale logins."""
    row = req.db.execute("SELECT value FROM settings WHERE key='people'").fetchone()
    if row and row["value"]:
        out = []
        for part in str(row["value"]).split(","):
            name = part.strip()
            if name and name not in out:
                out.append(name)
        if out:
            return out
    out = []
    for row in req.db.execute("SELECT paid_by FROM expenses ORDER BY id"):
        if row["paid_by"] and row["paid_by"] not in out:
            out.append(row["paid_by"])
    for row in req.db.execute("SELECT from_name, to_name FROM settlements ORDER BY id"):
        for name in (row["from_name"], row["to_name"]):
            if name and name not in out:
                out.append(name)
    return out


def _person(value, names):
    """Match a name against the known people (exact, then case-insensitive) and return its spelling."""
    name = _name(value, "paid_by")
    if not names:
        return name
    for known in names:
        if known == name:
            return known
    for known in names:
        if known.lower() == name.lower():
            return known
    raise ApiError(400, "unknown person: %s (known: %s)" % (name, ", ".join(names)))


def _payer(req, body, old, names, candidates):
    """paid_by: explicit > unchanged > the logged-in user > a participant > the first person."""
    if "paid_by" in body and body["paid_by"] not in (None, ""):
        return _person(body["paid_by"], names)
    if old.get("paid_by"):
        return old["paid_by"]
    u = getattr(req, "user", None) or {}
    mine = [str(u.get(k) or "").strip() for k in ("name", "label")]
    mine += [m.split("@")[0] for m in mine if "@" in m] + [m.split()[0] for m in mine if m and "@" not in m]
    for name in [m for m in mine if m] + list(candidates):
        if not name:
            continue
        if not names:
            return name.strip()
        match = next((known for known in names if known.lower() == name.strip().lower()), None)
        if match:
            return match
    if names:
        return names[0]
    raise ApiError(400, "missing field: paid_by")


# --------------------------------------------------------------------- splits
def _shares_map(value, field="shares"):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ApiError(400, "%s must be an object {name: value}" % field)
    out = {}
    for key, val in value.items():
        name = str(key or "").strip()
        if not name:
            raise ApiError(400, "%s has an empty name" % field)
        if name in out:
            raise ApiError(400, "%s has a duplicate name: %s" % (field, name))
        out[name] = val
    return out


def _participants(value):
    if value is None:
        return None
    if not isinstance(value, list):
        raise ApiError(400, "participants must be a list of names")
    out = []
    for part in value:
        name = str(part or "").strip()
        if name and name not in out:
            out.append(name)
    if not out:
        raise ApiError(400, "participants cannot be empty")
    return out


def _distribute(raw, total):
    """Largest remainder: floor every share, then hand the leftover cents to the biggest fractions."""
    cents = {name: int(value // 1) for name, value in raw.items()}
    order = sorted(raw, key=lambda name: raw[name] - cents[name], reverse=True)
    left = total - sum(cents.values())
    i = 0
    while left > 0:
        cents[order[i % len(order)]] += 1
        left -= 1
        i += 1
    return cents


def _owed_cents(total, split, shares, participants=None):
    """What each person owes, in cents, always summing to `total`."""
    if split == "equal":
        names = list(participants or shares)
        if not names:
            raise ApiError(400, "no participants to split between")
        base, rest = divmod(total, len(names))
        return {name: base + (1 if i < rest else 0) for i, name in enumerate(names)}
    if not shares:
        raise ApiError(400, "shares are required for %s split" % split)
    if split == "percent":
        values = {name: _dec(v, "share for " + name) for name, v in shares.items()}
        if any(v < 0 for v in values.values()):
            raise ApiError(400, "percent shares cannot be negative")
        total_pct = sum(values.values())
        if abs(total_pct - 100) > Decimal("0.01"):
            raise ApiError(400, "percent shares must sum to 100 (got %s)" % total_pct)
        return _distribute({name: Decimal(total) * v / 100 for name, v in values.items()}, total)
    if split == "exact":
        cents = {name: _cents(v, "share for " + name) for name, v in shares.items()}
        if any(c < 0 for c in cents.values()):
            raise ApiError(400, "exact shares cannot be negative")
        diff = total - sum(cents.values())
        if abs(diff) > 1:
            raise ApiError(400, "exact shares must sum to the amount (%s), got %s"
                           % (_money(total), _money(sum(cents.values()))))
        if diff:
            cents[max(cents, key=lambda name: cents[name])] += diff  # keep everyone non-negative
        return cents
    if split == "shares":
        values = {name: _dec(v, "share for " + name) for name, v in shares.items()}
        if any(v < 0 for v in values.values()):
            raise ApiError(400, "share weights cannot be negative")
        weight = sum(values.values())
        if weight <= 0:
            raise ApiError(400, "share weights must add up to more than zero")
        return _distribute({name: Decimal(total) * v / weight for name, v in values.items()}, total)
    raise ApiError(400, "bad split: %s (want equal, percent, exact or shares)" % split)


# --------------------------------------------------------------------- reading
def _stored_shares(row):
    value = _json(row["shares"], {})
    if not isinstance(value, dict):
        return {}
    out = {}
    for name, val in value.items():
        name = str(name).strip()
        if name:
            out[name] = val
    return out


def _expense_cents(req, row):
    """(amount, owed) in cents for a stored row; a broken old row falls back to an equal split."""
    total = _stored_cents(row["amount"])
    split = row["split"] or "equal"
    shares = _stored_shares(row)
    try:
        if split == "equal" and not shares:
            return total, _owed_cents(total, "equal", {}, people(req))
        return total, _owed_cents(total, split, shares, list(shares))
    except ApiError:
        names = list(shares) or people(req)
        return total, (_owed_cents(total, "equal", {}, names) if names else {})


def _read(req, row):
    total, owed = _expense_cents(req, row)
    return {"id": row["id"], "date": row["date"], "description": row["description"], "amount": _money(total),
            "paid_by": row["paid_by"], "category": row["category"] or "", "split": row["split"] or "equal",
            "shares": _stored_shares(row), "owed": {name: _money(c) for name, c in owed.items()},
            "created": row["created"]}


def _get(req, eid):
    row = req.db.execute("SELECT * FROM expenses WHERE id=?", (int(eid),)).fetchone()
    if not row:
        raise ApiError(404, "expense not found")
    return row


# --------------------------------------------------------------------- writing
def _prepare(req, body, cur=None):
    """Validate a create/update body and return the columns to write."""
    names = people(req)
    old = dict(cur) if cur is not None else {}

    def pick(key, default=None):
        return body[key] if key in body else old.get(key, default)

    description = str(pick("description", "") or "").strip()
    if not description:
        raise ApiError(400, "description cannot be empty")
    if "amount" not in body and "amount" not in old:
        raise ApiError(400, "missing field: amount")
    amount = _cents(pick("amount"), "amount")
    if amount <= 0:
        raise ApiError(400, "amount must be more than zero")
    day = _date(pick("date"), "date", default=date.today().isoformat())
    category = str(pick("category", "") or "").strip()
    split = str(pick("split", "equal") or "equal").strip().lower()
    if split not in SPLITS:
        raise ApiError(400, "bad split: %s (want equal, percent, exact or shares)" % split)

    if "shares" in body and body["shares"] is not None:
        shares = _shares_map(body["shares"])
    elif cur is not None and old.get("split") == split:
        shares = _stored_shares(cur)
    else:
        shares = {}

    if split == "equal":
        participants = _participants(body["participants"]) if "participants" in body else None
        if participants is None:
            participants = list(shares) or names
        if not participants:  # open mode, nobody configured: the payer is the only participant
            solo = str(body.get("paid_by") or ((getattr(req, "user", None) or {}).get("name") or "")).strip()
            participants = [solo] if solo else []
        if not participants:
            raise ApiError(400, "no participants to split between")
        stored = {name: 1 for name in participants}
        _owed_cents(amount, split, stored, participants)  # raises on bad input
        candidates = participants
    else:
        if not shares:
            raise ApiError(400, "shares are required for %s split" % split)
        stored = {name: (_money(_cents(v, "share for " + name)) if split == "exact"
                         else float(_dec(v, "share for " + name))) for name, v in shares.items()}
        _owed_cents(amount, split, stored, list(stored))  # raises on bad input
        candidates = list(stored)

    return {"date": day, "description": description, "amount": _money(amount),
            "paid_by": _payer(req, body, old, names, candidates), "category": category,
            "split": split, "shares": json.dumps(stored)}


def add_expense(req):
    fields = _prepare(req, _body(req))
    cur = req.db.execute("INSERT INTO expenses(date,description,amount,paid_by,category,split,shares) VALUES(?,?,?,?,?,?,?)",
                         (fields["date"], fields["description"], fields["amount"], fields["paid_by"],
                          fields["category"], fields["split"], fields["shares"]))
    return _read(req, _get(req, cur.lastrowid))


def update_expense(req):
    row = _get(req, req.params["id"])
    fields = _prepare(req, _body(req), row)
    req.db.execute("UPDATE expenses SET date=?,description=?,amount=?,paid_by=?,category=?,split=?,shares=? WHERE id=?",
                   (fields["date"], fields["description"], fields["amount"], fields["paid_by"],
                    fields["category"], fields["split"], fields["shares"], row["id"]))
    return _read(req, _get(req, row["id"]))


def delete_expense(req):
    row = _get(req, req.params["id"])
    req.db.execute("DELETE FROM expenses WHERE id=?", (row["id"],))
    return {"ok": True}


# --------------------------------------------------------------------- routes
def people_route(req):
    """GET the people list, PUT {names:[...]} to store settings.people."""
    if req.method == "GET":
        return people(req)
    body = _body(req)
    value = body.get("names")
    if not isinstance(value, list):
        raise ApiError(400, "names must be a list")
    names = []
    for part in value:
        name = str(part or "").strip()
        if name and name not in names:
            names.append(name)
    req.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('people',?)", (",".join(names),))
    return names


def list_expenses(req):
    where, args = [], []
    frm, to = _date(req.arg("from"), "from"), _date(req.arg("to"), "to")
    if frm:
        where.append("date >= ?"); args.append(frm)
    if to:
        where.append("date <= ?"); args.append(to)
    category = req.arg("category")
    if category not in (None, ""):
        where.append("category = ?"); args.append(category)
    q = (req.arg("q") or "").strip()
    if q:
        where.append("description LIKE ? ESCAPE '\\'"); args.append(_like(q))
    sql = "SELECT * FROM expenses" + (" WHERE " + " AND ".join(where) if where else "")
    rows = req.db.execute(sql + " ORDER BY date DESC, id DESC", args).fetchall()
    total = sum(_stored_cents(r["amount"]) for r in rows)
    limit = req.arg("limit")
    if limit in (None, ""):
        limit = DEFAULT_LIMIT
    else:
        try:
            limit = int(limit)
        except ValueError:
            raise ApiError(400, "bad limit: %s" % limit)
    if limit < 1:
        raise ApiError(400, "limit must be at least 1")
    rows = rows[:min(limit, MAX_LIMIT)]
    return {"expenses": [_read(req, r) for r in rows], "total": _money(total)}


def _simplify(net):
    """Fewest transfers: repeatedly match the biggest debtor with the biggest creditor."""
    debtors = sorted([[n, -v] for n, v in net.items() if v < 0], key=lambda x: (-x[1], x[0]))
    creditors = sorted([[n, v] for n, v in net.items() if v > 0], key=lambda x: (-x[1], x[0]))
    out, i, j = [], 0, 0
    while i < len(debtors) and j < len(creditors):
        debtor, creditor = debtors[i], creditors[j]
        amount = min(debtor[1], creditor[1])
        if amount > 0:
            out.append({"from": debtor[0], "to": creditor[0], "amount": _money(amount)})
        debtor[1] -= amount
        creditor[1] -= amount
        if debtor[1] == 0:
            i += 1
        if creditor[1] == 0:
            j += 1
    return out


def balances(req):
    net = {name: 0 for name in people(req)}
    for row in req.db.execute("SELECT * FROM expenses ORDER BY id"):
        total, owed = _expense_cents(req, row)
        net[row["paid_by"]] = net.get(row["paid_by"], 0) + total
        for name, cents in owed.items():
            net[name] = net.get(name, 0) - cents
    for row in req.db.execute("SELECT * FROM settlements ORDER BY id"):
        amount = _stored_cents(row["amount"])
        net[row["from_name"]] = net.get(row["from_name"], 0) + amount
        net[row["to_name"]] = net.get(row["to_name"], 0) - amount
    return {"balances": {name: _money(net[name]) for name in sorted(net)}, "debts": _simplify(net)}


def summary(req):
    month = (req.arg("month") or "").strip() or date.today().strftime("%Y-%m")
    if not _MONTH.match(month):
        raise ApiError(400, "bad month: %s (want YYYY-MM)" % month)
    try:
        date.fromisoformat(month + "-01")
    except ValueError:
        raise ApiError(400, "bad month: %s (want YYYY-MM)" % month)
    total, categories, paid, owed = 0, {}, {}, {}
    for row in req.db.execute("SELECT * FROM expenses WHERE date LIKE ? ORDER BY id", (month + "-%",)):
        amount, owes = _expense_cents(req, row)
        total += amount
        category = row["category"] or ""
        categories[category] = categories.get(category, 0) + amount
        paid[row["paid_by"]] = paid.get(row["paid_by"], 0) + amount
        for name, cents in owes.items():
            owed[name] = owed.get(name, 0) + cents
    return {"total": _money(total),
            "by_category": [{"category": c, "total": _money(v)}
                            for c, v in sorted(categories.items(), key=lambda kv: (-kv[1], kv[0]))],
            "by_person": [{"name": n, "paid": _money(paid.get(n, 0)), "owed": _money(owed.get(n, 0))}
                          for n in sorted(set(paid) | set(owed))]}


def export_csv(req):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "date", "description", "category", "amount", "paid_by", "split", "shares", "owed"])
    for row in req.db.execute("SELECT * FROM expenses ORDER BY date, id"):
        e = _read(req, row)
        writer.writerow([e["id"], e["date"], e["description"], e["category"], "%.2f" % e["amount"], e["paid_by"],
                         e["split"], json.dumps(e["shares"], sort_keys=True), json.dumps(e["owed"], sort_keys=True)])
    return (200, buf.getvalue().encode("utf-8"))


def settlement_list(req):
    return [dict(r) for r in req.db.execute("SELECT * FROM settlements ORDER BY date DESC, id DESC")]


def settlement_add(req):
    body = _body(req)
    frm = _name(body.get("from_name"), "from_name")
    to = _name(body.get("to_name"), "to_name")
    if frm == to:
        raise ApiError(400, "from_name and to_name must differ")
    if body.get("amount") in (None, ""):
        raise ApiError(400, "missing field: amount")
    amount = _cents(body.get("amount"), "amount")
    if amount <= 0:
        raise ApiError(400, "amount must be more than zero")
    day = _date(body.get("date"), "date", default=date.today().isoformat())
    note = str(body.get("note") or "").strip()
    cur = req.db.execute("INSERT INTO settlements(date,from_name,to_name,amount,note) VALUES(?,?,?,?,?)",
                         (day, frm, to, _money(amount), note))
    return dict(req.db.execute("SELECT * FROM settlements WHERE id=?", (cur.lastrowid,)).fetchone())


def settlement_delete(req):
    row = req.db.execute("SELECT * FROM settlements WHERE id=?", (int(req.params["id"]),)).fetchone()
    if not row:
        raise ApiError(404, "settlement not found")
    req.db.execute("DELETE FROM settlements WHERE id=?", (row["id"],))
    return {"ok": True}


ROUTES = [
    ("GET", r"/api/expenses/people", people_route),
    ("PUT", r"/api/expenses/people", people_route),
    ("GET", r"/api/expenses/balances", balances),
    ("GET", r"/api/expenses/summary", summary),
    ("GET", r"/api/expenses/export\.csv", export_csv),
    ("GET", r"/api/expenses", list_expenses),
    ("POST", r"/api/expenses", add_expense),
    ("PUT", r"/api/expenses/(?P<id>\d+)", update_expense),
    ("DELETE", r"/api/expenses/(?P<id>\d+)", delete_expense),
    ("GET", r"/api/settlements", settlement_list),
    ("POST", r"/api/settlements", settlement_add),
    ("DELETE", r"/api/settlements/(?P<id>\d+)", settlement_delete),
]
