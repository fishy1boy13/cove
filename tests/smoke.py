#!/usr/bin/env python3
"""End-to-end smoke test over real HTTP: boots app/server.py on a temp data dir and walks the household flow across lanes."""
import json, os, pathlib, subprocess, sys, tempfile, time, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("SMOKE_PORT", "8470"))
tmp = tempfile.mkdtemp(prefix="fridgesmoke-")
env = dict(os.environ, NO_AUTO_ENRICH="1", PORT=str(PORT), DATA_DIR=tmp, BACKUP_DIR=tmp + "/bk")
srv = subprocess.Popen([sys.executable, "-I", str(ROOT / "app/server.py")], env=env, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
fails = []
def call(method, path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), method=method, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r: raw = r.read(); return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read(); return e.code, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  -> " + str(info)[:300])); 
    if not cond: fails.append(name)
try:
    for _ in range(60):
        try: call("GET", "/api/health"); break
        except Exception: time.sleep(0.2)
    s, h = call("GET", "/api/health"); check("health", s == 200 and h.get("ok"), h)
    mods = set(h.get("modules", [])); check("all lane modules loaded", {"lists","shopping","stock","recipes","planner","chores","system"} <= mods, mods)
    # error paths must be real 4xx JSON over HTTP (guards the server-run-as-script ApiError identity bug)
    s, e = call("GET", "/api/products/999999"); check("missing product is a 404, not a 500", s == 404 and "error" in e, (s, e))
    s, e = call("POST", "/api/lists/shop/close", {}); check("unknown route is a 404", s == 404, (s, e))
    s, e = call("POST", "/api/recipes", {}); check("validation error is a 400", s == 400, (s, e))
    # lists + aisles
    s, r = call("POST", "/api/lists/shop", {"names": ["milk", "bananas", "2 cups flour"]}); check("add shop items", s == 200 and len(r["added"]) == 3, r)
    s, r = call("GET", "/api/lists/shop"); aisles = {i["content"]: i.get("aisle") for i in r["items"]}; check("aisle grouping", aisles.get("milk") == "Dairy & eggs" and aisles.get("bananas") == "Produce", aisles)
    # recipe from text, stock part of it
    s, d = call("POST", "/api/recipes/import-text", {"text": "Pancakes\nServes 4\nIngredients\n2 cups flour\n2 eggs\n1 1/2 cups milk\n1 tbsp sugar\nInstructions\nMix everything.\nFry in a pan 3 minutes per side."})
    check("import-text draft", s == 200 and d.get("title") == "Pancakes" and len(d.get("ingredients", [])) >= 4, d)
    s, rec = call("POST", "/api/recipes", d); check("save recipe", s in (200, 201) and rec.get("id"), rec); rid = rec["id"]
    call("POST", "/api/stock/quick-add", {"text": "3 cups flour"}); call("POST", "/api/stock/quick-add", {"text": "1 cup milk"})
    s, c = call("GET", "/api/recipes/%d/check" % rid); st = {i["name"].lower(): i["status"] for i in c["ingredients"]}
    check("check statuses", st.get("flour") == "have" and "partial" in st.values() and "missing" in st.values(), st)
    s, lst = call("GET", "/api/recipes?can_make=1"); check("can_make excludes it", all(x["id"] != rid for x in lst), lst)
    s, sh = call("POST", "/api/recipes/%d/shop" % rid, {}); check("recipe shop adds only missing", s == 200 and sh["added"] and not any("flour" in a["content"].lower() for a in sh["added"]), sh)
    s, l2 = call("GET", "/api/lists/shop"); texts = [i["content"].lower() for i in l2["items"]]; check("eggs now on shopping list", any("egg" in t for t in texts), texts)
    # buy flour via tick with stock
    fid = [i["id"] for i in l2["items"] if "flour" in i["content"].lower()][0]
    s, cl = call("POST", "/api/lists/shop/%s/close" % fid, {"stock": True}); check("tick stocks pantry", s == 200 and cl.get("stocked"), cl)
    # cook consumes
    call("POST", "/api/stock/quick-add", {"text": "6 eggs"}); call("POST", "/api/stock/quick-add", {"text": "2 cups milk"}); call("POST", "/api/stock/quick-add", {"text": "1 cup sugar"})
    s, ck = call("POST", "/api/recipes/%d/cook" % rid, {}); check("cook", s == 200 and ck.get("used"), ck)
    s, pr = call("GET", "/api/products?q=egg"); check("eggs consumed", s == 200 and pr and abs(pr[0]["qty"] - 4) < 1e-6, pr)
    # planner
    today = time.strftime("%Y-%m-%d")
    s, m = call("POST", "/api/plan", {"date": today, "slot": "dinner", "recipe_id": rid}); check("plan dinner", s in (200, 201) and m.get("id"), m)
    s, menu = call("GET", "/api/lists/todo"); s2, ms = call("GET", "/api/plan?start=%s&days=7" % today); check("plan week has meal", s2 == 200 and any(mm for d_ in ms["days"] for mm in d_["meals"]), ms)
    s, ps = call("POST", "/api/plan/shop", {"start": today, "days": 7}); check("plan shop", s == 200 and "added" in ps, ps)
    s, sg = call("GET", "/api/plan/suggest?date=" + today); check("suggest ok", s == 200 and isinstance(sg, list), sg)
    s, dn = call("POST", "/api/plan/%d/done" % m["id"], {}); check("plan done cooks", s == 200, dn)
    # chores, search, export/import, backup, scan
    s, ch = call("POST", "/api/chores", {"name": "Wipe counters", "interval_days": 2}); s, _ = call("POST", "/api/chores/%d/done" % ch["id"], {"by": "Lark"}); check("chore done", s == 200)
    s, se = call("GET", "/api/search?q=pancake"); check("search finds recipe", s == 200 and se["recipes"], se)
    call("POST", "/api/products", {"name": "Test Oat Milk", "unit": "l", "barcode": "0123456789012", "qty": 1})
    s, sc = call("POST", "/api/stock/scan", {"code": "0123456789012", "mode": "out"}); check("scan out", s == 200 and sc.get("result") == "done", sc)
    s, sc = call("POST", "/api/stock/scan", {"code": "0123456789012", "mode": "out"}); check("scan out empty", sc.get("result") == "empty", sc)
    s, ex = call("GET", "/api/export"); check("export", s == 200 and "recipes" in ex, list(ex)[:5] if isinstance(ex, dict) else ex)
    s, bk = call("POST", "/api/backup", {}); check("backup", s == 200 and bk.get("path") and os.path.exists(bk["path"]), bk)
    s, ac = call("GET", "/api/auth/state"); check("state: local user, no login", s == 200 and ac.get("open") is False and ac["user"]["name"] == "local", ac)
    s, e = call("POST", "/api/auth/login", {"name": "x", "pin": "1"}); check("no login route", s == 404, (s, e))
    s, ix = call("GET", "/"); check("index served", s == 200 and b"Cove" in ix if isinstance(ix, bytes) else s == 200)
finally:
    srv.terminate(); 
    try: srv.wait(5)
    except Exception: srv.kill()
    out = srv.stdout.read().decode(errors="replace")
    if "Traceback" in out: print("SERVER TRACEBACKS:\n" + out[-2500:]); fails.append("server traceback")
print("\nSMOKE:", "FAILED %s" % fails if fails else "ALL OK")
sys.exit(1 if fails else 0)
