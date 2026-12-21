"""Sheet-backed personal to-do: only the configured user is routed to the script. Run: python3 -I tests/test_sheettodo.py"""
import os, sys, stat, tempfile, unittest, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import helpers
from app import sheettodo

FAKE = '''import sys, json, os
db = os.environ.get("FAKE_DB") or __file__ + ".json"
rows = json.load(open(db)) if os.path.exists(db) else [[1, "open", "Call the dentist"], [2, "idea", "Gamepad"], [3, "open", "Fix tracker"]]
c = sys.argv[1]
if c == "list":
    sel = [r for r in rows if r[1] == "open"]
    print("%d open item(s)" % len(sel))
    for r in sel: print("%d. [%s] %s" % (r[0], r[1], r[2]))
elif c == "add":
    nid = max(r[0] for r in rows) + 1; rows.append([nid, "open", sys.argv[2]]); print("added", nid)
elif c == "done":
    for r in rows:
        if str(r[0]) == sys.argv[2]: r[1] = "done"
        
else: sys.exit("bad")
json.dump(rows, open(db, "w"))
'''
ALEX = {"x-peer": "127.0.0.1", "tailscale-user-login": "alex@example.com", "tailscale-user-name": "Alex"}
JORDAN = dict(ALEX, **{"tailscale-user-login": "jordan@example.com", "tailscale-user-name": "Jordan"})

class T(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp(); self.script = os.path.join(d, "fake_todo.py"); open(self.script, "w").write(FAKE)
        sheettodo._cache.clear()
        self.app = helpers.make_app(TODO_SHEET_CMD=self.script, TODO_SHEET_USER="alex@example.com")
    def call(self, who, method, path, body=None):
        import urllib.parse
        u = urllib.parse.urlparse(path)
        try: return self.app.dispatch(method, u.path, urllib.parse.parse_qs(u.query), body, headers=who)
        except helpers.server.ApiError as e: return e.status, {"error": e.msg}
    def test_only_the_configured_user_uses_the_sheet(self):
        st, d = self.call(ALEX, "GET", "/api/lists/mine")
        self.assertEqual(st, 200, d); self.assertEqual(d["backend"], "sheet")
        self.assertEqual([i["content"] for i in d["items"]], ["Call the dentist", "Fix tracker"])   # ideas stay out
        st, d = self.call(JORDAN, "GET", "/api/lists/mine")
        self.assertNotEqual(d.get("backend"), "sheet"); self.assertEqual(d["items"], [])
        st, d = self.call(ALEX, "GET", "/api/lists/todo")      # the shared list is never the sheet
        self.assertNotEqual(d.get("backend"), "sheet")
    def test_add_and_tick_write_through_and_refresh(self):
        st, d = self.call(ALEX, "POST", "/api/lists/mine", {"names": ["Buy a lamp"]}); self.assertEqual(st, 200, d)
        self.assertEqual(d["added"][0]["content"], "Buy a lamp")
        st, d = self.call(ALEX, "GET", "/api/lists/mine")
        ids = {i["content"]: i["id"] for i in d["items"]}; self.assertIn("Buy a lamp", ids)
        st, d = self.call(ALEX, "POST", "/api/lists/mine/%s/close" % ids["Buy a lamp"], {}); self.assertEqual(st, 200, d)
        st, d = self.call(ALEX, "GET", "/api/lists/mine")
        self.assertNotIn("Buy a lamp", [i["content"] for i in d["items"]])
        st, d = self.call(ALEX, "GET", "/api/lists/mine/done")
        self.assertEqual([i["content"] for i in d["items"]], ["Buy a lamp"]); self.assertTrue(d["items"][0]["done_at"])
        st, r = self.call(ALEX, "POST", "/api/lists/mine/%s/reopen" % d["items"][0]["id"]); self.assertEqual(st, 200, r)   # undo writes to the sheet
        self.assertEqual(self.call(ALEX, "GET", "/api/lists/mine/done")[1]["items"], [])
        st, d = self.call(ALEX, "GET", "/api/lists/mine")
        back = [i["id"] for i in d["items"] if i["content"] == "Buy a lamp"]; self.assertEqual(len(back), 1)
        self.call(ALEX, "POST", "/api/lists/mine/%s/close" % back[0], {})
        st, d = self.call(JORDAN, "POST", "/api/lists/mine", {"names": ["Her own thing"]})   # Jordan's add never reaches the script
        st, d = self.call(ALEX, "GET", "/api/lists/mine")
        self.assertNotIn("Her own thing", [i["content"] for i in d["items"]])
    def test_script_failure_is_a_clean_502_not_a_hang(self):
        self.app.cfg["TODO_SHEET_CMD"] = "/nonexistent/script.py"
        st, d = self.call(ALEX, "GET", "/api/lists/mine"); self.assertEqual(st, 502); self.assertIn("isn't answering", d["error"])
    def test_unconfigured_app_is_unchanged(self):
        app = helpers.make_app()
        self.assertFalse(sheettodo.applies(app.cfg, {"name": "alex@example.com"}))

if __name__ == "__main__":
    unittest.main()
