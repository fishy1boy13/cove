"""Done lists: finish times, separation of private and shared, old databases. Run: python3 -I tests/test_done.py"""
import os, sys, tempfile, unittest, pathlib
from datetime import datetime, timezone
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import helpers
from app import db as dbmod

ALEX = {"x-peer": "127.0.0.1", "tailscale-user-login": "alex@example.com", "tailscale-user-name": "Alex"}
JORDAN = dict(ALEX, **{"tailscale-user-login": "jordan@example.com", "tailscale-user-name": "Jordan"})

class T(unittest.TestCase):
    def setUp(self): self.app = helpers.make_app()
    def call(self, who, method, path, body=None):
        try: return self.app.dispatch(method, path, {}, body, headers=who)
        except helpers.server.ApiError as e: return e.status, {"error": e.msg}
    def add(self, who, which, name): return self.call(who, "POST", "/api/lists/" + which, {"names": [name]})[1]["added"][0]["id"]
    def done(self, who, which): return self.call(who, "GET", "/api/lists/%s/done" % which)[1]["items"]
    def tick(self, who, which, tid, body=None):
        st, d = self.call(who, "POST", "/api/lists/%s/%s/close" % (which, tid), body); self.assertEqual(st, 200, d)
    def test_private_and_shared_stay_apart(self):
        self.tick(ALEX, "mine", self.add(ALEX, "mine", "secret")); self.tick(ALEX, "todo", self.add(ALEX, "todo", "bins"))
        self.assertEqual([i["content"] for i in self.done(ALEX, "mine")], ["secret"])
        self.assertEqual(self.done(JORDAN, "mine"), [])
        self.assertEqual([i["content"] for i in self.done(JORDAN, "todo")], ["bins"])
        self.assertEqual(self.call(ALEX, "GET", "/api/lists/todo")[1]["items"], [])
    def test_offline_time_kept_bad_times_ignored_and_first_tick_wins(self):
        a = self.add(ALEX, "todo", "a"); self.tick(ALEX, "todo", a, {"at": "2025-03-01T10:00:00.123Z"})
        self.tick(ALEX, "todo", a, {"at": "2025-04-01T10:00:00Z"})
        self.assertEqual(self.done(ALEX, "todo")[0]["done_at"], "2025-03-01T10:00:00Z")
        for bad in ("2999-01-01T00:00:00Z", "junk", 5, None):
            self.tick(ALEX, "todo", self.add(ALEX, "todo", "b"), {"at": bad})
            got = datetime.fromisoformat(self.done(ALEX, "todo")[0]["done_at"].replace("Z", "+00:00"))
            self.assertLess(abs((datetime.now(timezone.utc) - got).total_seconds()), 10, bad)
    def test_shop_done_is_shared_and_keeps_its_time_when_stocking(self):
        self.tick(ALEX, "shop", self.add(ALEX, "shop", "milk"), {"stock": True, "at": "2025-03-01T10:00:00Z"})
        self.assertEqual([(i["content"], i["done_at"]) for i in self.done(JORDAN, "shop")], [("milk", "2025-03-01T10:00:00Z")])
    def reopen(self, who, which, tid): return self.call(who, "POST", "/api/lists/%s/%s/reopen" % (which, tid))
    def qty(self, name): return sum(p["qty"] for p in self.call(ALEX, "GET", "/api/products")[1] if p["name"] == name)
    def test_undo_todo_keeps_due_and_respects_privacy(self):
        tid = self.call(ALEX, "POST", "/api/lists/mine", {"names": ["tax"], "due": "2027-01-05"})[1]["added"][0]["id"]
        self.assertEqual(self.reopen(ALEX, "mine", tid)[0], 404)   # still open
        self.tick(ALEX, "mine", tid)
        self.assertEqual(self.reopen(JORDAN, "mine", tid)[0], 404)
        self.assertEqual(self.reopen(ALEX, "mine", tid)[0], 200)
        self.assertEqual(self.done(ALEX, "mine"), [])
        self.assertEqual([(i["content"], i["due"]) for i in self.call(ALEX, "GET", "/api/lists/mine")[1]["items"]], [("tax", "2027-01-05")])
        self.tick(ALEX, "mine", tid); self.assertTrue(self.done(ALEX, "mine")[0]["done_at"])
    def test_undo_shop_takes_back_only_its_own_stock(self):
        self.call(ALEX, "POST", "/api/stock/quick-add", {"text": "2 milk"})
        tid = self.add(ALEX, "shop", "3 milk"); self.tick(ALEX, "shop", tid, {"stock": True}); self.assertEqual(self.qty("milk"), 5)
        st, r = self.reopen(JORDAN, "shop", tid); self.assertEqual((st, r["unstocked"]["qty"]), (200, 3)); self.assertEqual(self.qty("milk"), 2)
        self.tick(ALEX, "shop", tid, {"stock": True}); self.assertEqual(self.qty("milk"), 5)   # no double stocking
    def test_undo_shop_without_stocking_leaves_the_pantry(self):
        self.call(ALEX, "POST", "/api/stock/quick-add", {"text": "2 milk"})
        tid = self.add(ALEX, "shop", "milk"); self.tick(ALEX, "shop", tid, {"stock": False})
        self.assertIsNone(self.reopen(ALEX, "shop", tid)[1]["unstocked"]); self.assertEqual(self.qty("milk"), 2)
    def test_old_database_gains_the_column(self):
        p = os.path.join(tempfile.mkdtemp(), "old.db"); c = dbmod.connect(p)
        c.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY, list TEXT NOT NULL, content TEXT NOT NULL, due TEXT, done INTEGER DEFAULT 0, created TEXT)")
        c.execute("INSERT INTO tasks(list,content) VALUES('todo','keep me')"); c.commit(); c.close()
        for _ in range(2): c = dbmod.init(p); row = c.execute("SELECT content,done_at FROM tasks").fetchone(); c.close()
        self.assertEqual(tuple(row), ("keep me", None))

if __name__ == "__main__":
    unittest.main()
