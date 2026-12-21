"""Test helpers: spin up an App on a temp dir with the local backend; call it in-process."""
import sys, pathlib, tempfile, json
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app import server

def make_app(**over):
    d = tempfile.mkdtemp(prefix="fridgetest-")
    cfg = server.load_env("/nonexistent"); cfg.update({"DATA_DIR": d, "BACKUP_DIR": d + "/bk", "NO_AUTO_ENRICH": "1"}); cfg.update(over)
    return server.App(cfg)

def call(app, method, path, body=None):
    import urllib.parse
    u = urllib.parse.urlparse(path)
    try: return app.dispatch(method, u.path, urllib.parse.parse_qs(u.query), body)
    except server.ApiError as e: return e.status, {"error": e.msg}
