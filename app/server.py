#!/usr/bin/env python3
"""Cove server: stdlib HTTP, SQLite. Lane modules in app/ expose ROUTES = [(METHOD, regex, fn)].
fn(req) returns a JSON-able value (200) or (status, value). Raise ApiError(status, msg) for errors."""
import http.cookies, importlib, json, mimetypes, os, pathlib, re, sys, threading, traceback, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import db as dbmod, backend as backendmod
if __name__ == "__main__":
    sys.modules["app.server"] = sys.modules[__name__]   # run as a script, lane modules' `from .server import ApiError` must get THIS module, or their errors turn into 500s

MODULES = ["auth", "lists", "shopping", "stock", "recipes", "planner", "chores", "system", "expenses", "home", "userfields"]

class ApiError(Exception):
    def __init__(self, status, msg): super().__init__(msg); self.status = status; self.msg = msg

def load_env(path):
    cfg = {"PORT": "8452", "HOST": "127.0.0.1", "NO_AUTO_ENRICH": "",
           "DATA_DIR": str(ROOT / "data"), "BACKUP_DIR": str(ROOT / "data" / "backups")}
    p = pathlib.Path(path)
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1); cfg[k.strip()] = v.strip()
    for k in list(cfg):
        if k in os.environ: cfg[k] = os.environ[k]
    return cfg

class Req:
    """hid = household id (header X-Household, else cookie pad_household, else the user's default, else 'home'). user is set by the auth hook."""
    def __init__(self, app, method, path, query, body, params, headers=None, cookies=None, out_headers=None):
        self.app, self.method, self.path, self.query, self.json, self.params = app, method, path, query, body, params
        self.headers, self.cookies = headers or {}, cookies or {}
        self.out_headers = out_headers if out_headers is not None else []   # (name, value) pairs added to the response, e.g. Set-Cookie
        self.cfg, self.user = app.cfg, None
        self.hid = self.headers.get("x-household") or self.cookies.get("pad_household") or "home"
        self._db = None
    @property
    def backend(self): return self.app.backend_for(self.hid)
    @property
    def db(self):
        if self._db is None: self._db = self.app.db(self.hid)
        return self._db
    def arg(self, name, default=None):
        v = self.query.get(name); return v[0] if v else default
    def need(self, name):
        v = (self.json or {}).get(name)
        if v in (None, ""): raise ApiError(400, "missing field: " + name)
        return v

class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.dbpath = pathlib.Path(cfg["DATA_DIR"]) / "fridgepad.db"
        dbmod.init(self.dbpath).close()
        self.authpath = pathlib.Path(cfg["DATA_DIR"]) / "auth.db"
        dbmod.init_auth(self.authpath).close()
        self._backends, self._lock = {}, threading.Lock()
        self.hooks = []   # fn(req) run before every route, may set req.user / req.hid or raise ApiError(401/403)
        self.routes, self.loaded = [], []
        for m in MODULES:
            try: mod = importlib.import_module("app." + m)
            except ModuleNotFoundError as e:
                if e.name == "app." + m: continue
                raise
            for method, pat, fn in getattr(mod, "ROUTES", []):
                self.routes.append((method, re.compile("^" + pat + "$"), fn))
            if hasattr(mod, "start"): mod.start(self)
            self.loaded.append(m)
    def authdb(self): return dbmod.connect(self.authpath)
    def household_ids(self):
        c = self.authdb()
        try: return [r["id"] for r in c.execute("SELECT id FROM households ORDER BY id")]
        finally: c.close()
    def dbpath_for(self, hid):
        if not hid or hid == "home": return self.dbpath
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", hid): raise ApiError(400, "bad household id")
        return pathlib.Path(self.cfg["DATA_DIR"]) / "households" / (hid + ".db")
    def db(self, hid="home"):
        p = self.dbpath_for(hid)
        if not p.exists(): dbmod.init(p).close()
        return dbmod.connect(p)
    def backend_for(self, hid="home"):
        """Per-household task backend (lists stored in that household's own database)."""
        with self._lock:
            b = self._backends.get(hid)
            if b is None:
                if hid not in self.household_ids(): raise ApiError(404, "unknown household")
                b = self._backends[hid] = backendmod.make(self.cfg, lambda hid=hid: self.db(hid))
            return b
    @property
    def backend(self): return self.backend_for("home")
    def dispatch(self, method, path, query, body, headers=None, cookies=None, out_headers=None):
        for m, rx, fn in self.routes:
            if m == method:
                mt = rx.match(path)
                if mt:
                    req = Req(self, method, path, query, body, mt.groupdict(), headers, cookies, out_headers)
                    try:
                        for hook in self.hooks: hook(req)
                        out = fn(req)
                        if req._db: req._db.commit()
                        return out if isinstance(out, tuple) else (200, out)
                    finally:
                        if req._db: req._db.close()
        raise ApiError(404, "no route: %s %s" % (method, path))

STATIC = ROOT / "static"
def make_handler(app):
    class H(BaseHTTPRequestHandler):
        server_version = "cove"
        def log_message(self, *a): pass
        def _send(self, status, body, ctype="application/json", extra=None):
            if not isinstance(body, (bytes, bytearray)): body = json.dumps(body).encode()
            self.send_response(status); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra.items() if isinstance(extra, dict) else (extra or [])): self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD": self.wfile.write(body)
        def _api(self, method):
            u = urllib.parse.urlparse(self.path); body = None
            if method in ("POST", "PUT", "PATCH", "DELETE"):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                if raw:
                    if "application/json" not in (self.headers.get("Content-Type") or ""):
                        return self._send(415, {"error": "Content-Type must be application/json"})
                    try: body = json.loads(raw)
                    except ValueError: return self._send(400, {"error": "bad json"})
            hdrs = {k.lower(): v for k, v in self.headers.items()}; hdrs["x-peer"] = self.client_address[0]
            ck = http.cookies.SimpleCookie(self.headers.get("Cookie") or ""); cookies = {k: m.value for k, m in ck.items()}
            outh = []
            try:
                status, out = app.dispatch(method, u.path, urllib.parse.parse_qs(u.query), body, hdrs, cookies, outh)
            except ApiError as e: status, out = e.status, {"error": e.msg}
            except Exception as e:
                traceback.print_exc(); status, out = 500, {"error": "%s: %s" % (type(e).__name__, e)}
            extra = [("Cache-Control", "no-store")] + outh   # list of pairs so several Set-Cookie lines survive
            if isinstance(out, (bytes, bytearray)): return self._send(status, out, "application/octet-stream", extra)
            self._send(status, out, extra=extra)
        def _static(self):
            p = urllib.parse.urlparse(self.path).path
            if p.startswith("/img/"): base, rel = pathlib.Path(app.cfg["DATA_DIR"]) / "images", p[5:]
            elif p.startswith("/files/"): base, rel = pathlib.Path(app.cfg["DATA_DIR"]) / "files", p[7:]
            else: base, rel = STATIC, ("index.html" if p in ("/", "") else p.lstrip("/"))
            f = (base / rel).resolve()
            if not str(f).startswith(str(base.resolve())) or not f.is_file(): return self._send(404, {"error": "not found"})
            ct = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            hdr = {"Cache-Control": "no-cache"}
            if p.startswith("/files/"): hdr["Content-Disposition"] = 'inline; filename="%s"' % f.name.replace('"', "")
            if f.name == "sw.js": hdr["Service-Worker-Allowed"] = "/"
            self._send(200, f.read_bytes(), ct, hdr)
        def do_GET(self): self._api("GET") if self.path.startswith("/api/") else self._static()
        do_HEAD = do_GET
        def do_POST(self): self._api("POST")
        def do_PUT(self): self._api("PUT")
        def do_PATCH(self): self._api("PATCH")
        def do_DELETE(self): self._api("DELETE")
    return H

def main():
    cfg = load_env(ROOT / ".env")
    app = App(cfg)
    srv = ThreadingHTTPServer((cfg["HOST"], int(cfg["PORT"])), make_handler(app))
    print("cove on %s:%s backend=%s modules=%s" % (cfg["HOST"], cfg["PORT"], app.backend.name, ",".join(app.loaded)), flush=True)
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__": main()
