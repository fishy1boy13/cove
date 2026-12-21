import unittest, sys, pathlib, sqlite3
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tests.helpers import make_app, call

def today(): return date.today()
def iso(d): return d.isoformat()

class ChoresTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_lifecycle(self):
        st, c = call(self.app, "POST", "/api/chores", {"name": "Water plants", "interval_days": 3, "assignee": "Lark", "notes": "balcony"})
        self.assertEqual(st, 200)
        self.assertEqual(c["next_due"], iso(today() + timedelta(days=3)))
        self.assertEqual(c["days_until"], 3)
        self.assertFalse(c["overdue"])
        self.assertIsNone(c["last_done"])
        cid = c["id"]

        st, items = call(self.app, "GET", "/api/chores")
        self.assertEqual([i["name"] for i in items], ["Water plants"])
        st, items = call(self.app, "GET", "/api/chores?due=1")
        self.assertEqual(items, [])  # due in three days

        st, c = call(self.app, "PUT", "/api/chores/%d" % cid, {"next_due": iso(today() - timedelta(days=2)), "interval_days": 5})
        self.assertTrue(c["overdue"])
        self.assertEqual(c["days_until"], -2)
        self.assertEqual(c["interval_days"], 5)
        st, items = call(self.app, "GET", "/api/chores?due=1")
        self.assertEqual([i["id"] for i in items], [cid])

        # tomorrow is still inside the due window, the day after is not
        call(self.app, "PUT", "/api/chores/%d" % cid, {"next_due": iso(today() + timedelta(days=1))})
        self.assertEqual(len(call(self.app, "GET", "/api/chores?due=1")[1]), 1)
        call(self.app, "PUT", "/api/chores/%d" % cid, {"next_due": iso(today() + timedelta(days=2))})
        self.assertEqual(len(call(self.app, "GET", "/api/chores?due=1")[1]), 0)

        st, c = call(self.app, "POST", "/api/chores/%d/done" % cid, {"by": "Matt"})
        self.assertEqual(c["last_done"], iso(today()))
        self.assertEqual(c["next_due"], iso(today() + timedelta(days=5)))
        self.assertEqual(c["days_until"], 5)
        st, log = call(self.app, "GET", "/api/chores/%d/log" % cid)
        self.assertEqual(len(log), 1)
        self.assertEqual((log[0]["chore_id"], log[0]["by"]), (cid, "Matt"))
        self.assertTrue(log[0]["ts"])

        st, out = call(self.app, "DELETE", "/api/chores/%d" % cid)
        self.assertEqual(out, {"ok": True})
        self.assertEqual(call(self.app, "PUT", "/api/chores/%d" % cid, {"name": "x"})[0], 404)
        self.assertEqual(call(self.app, "GET", "/api/chores/%d/log" % cid)[0], 404)

    def test_done_defaults_to_assignee(self):
        st, c = call(self.app, "POST", "/api/chores", {"name": "Trash", "interval_days": 7, "assignee": "Matt"})
        st, c = call(self.app, "POST", "/api/chores/%d/done" % c["id"])
        self.assertEqual(st, 200)
        st, log = call(self.app, "GET", "/api/chores/%d/log" % c["id"])
        self.assertEqual(log[0]["by"], "Matt")

    def test_validation(self):
        self.assertEqual(call(self.app, "POST", "/api/chores", {"interval_days": 3})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/chores", {"name": "x", "interval_days": 0})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/chores", {"name": "x", "next_due": "nope"})[0], 400)
        self.assertEqual(call(self.app, "PUT", "/api/chores/999", {"name": "x"})[0], 404)

class SystemTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_health_config(self):
        st, h = call(self.app, "GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(h["ok"])
        self.assertEqual((h["backend"], h["version"]), ("local", "0.1.0"))
        self.assertIn("chores", h["modules"])
        self.assertIn("system", h["modules"])
        st, c = call(self.app, "GET", "/api/config")
        self.assertEqual(c["backend"], "local")
        self.assertNotIn("todoist", c["features"])
        self.assertTrue(c["features"]["barcode"])

    def test_settings(self):
        self.assertEqual(call(self.app, "GET", "/api/settings")[1], {})
        st, s = call(self.app, "PUT", "/api/settings", {"theme": "dark", "n": 5})
        self.assertEqual(s, {"n": "5", "theme": "dark"})
        st, s = call(self.app, "PUT", "/api/settings", {"theme": "light", "n": None})
        self.assertEqual(s, {"theme": "light"})
        self.assertEqual(call(self.app, "GET", "/api/settings")[1], {"theme": "light"})

    def _seed(self, app):
        db = app.db()
        db.execute("INSERT INTO products(name,unit,barcode,location_id,min_stock,aliases) VALUES('milk','l','12345',1,2,'whole milk')")
        db.execute("INSERT INTO stock(product_id,qty,best_before,location_id) VALUES(1,2,'2030-01-01',1)")
        db.execute("INSERT INTO stock_log(product_id,action,qty,note) VALUES(1,'purchase',2,'test')")
        db.execute("INSERT INTO recipes(title,steps,ingredients,tags) VALUES('Soup','[\"boil\"]','[]','[\"dinner\"]')")
        db.execute("INSERT INTO meal_plan(date,recipe_id,title) VALUES('2026-12-25',1,'Soup')")
        db.execute("INSERT INTO chores(name,interval_days,next_due) VALUES('Dishes',2,'2026-12-22')")
        db.execute("INSERT INTO chore_log(chore_id,by) VALUES(1,'Matt')")
        db.commit(); db.close()
        app.backend.add_task("shop", "eggs", due="2026-12-24")
        call(app, "PUT", "/api/settings", {"theme": "dark"})

    def test_export_import_roundtrip(self):
        self._seed(self.app)
        st, dump = call(self.app, "GET", "/api/export")
        self.assertEqual(st, 200)
        for t in ("locations", "aisles", "products", "stock", "stock_log", "recipes", "meal_plan", "chores", "chore_log", "tasks", "settings"):
            self.assertTrue(dump[t], t)
        self.assertEqual(dump["products"][0]["id"], 1)
        self.assertEqual(dump["tasks"][0]["content"], "eggs")

        other = make_app()
        self.assertEqual(call(other, "POST", "/api/import", {"dump": dump})[0], 400)  # replace flag required
        self.assertEqual(call(other, "POST", "/api/import", {"dump": dump, "replace": False})[0], 400)
        st, out = call(other, "POST", "/api/import", {"dump": dump, "replace": True})
        self.assertEqual(st, 200)
        self.assertTrue(out["ok"])
        st, dump2 = call(other, "GET", "/api/export")
        self.assertEqual(dump2, dump)

    def test_import_rolls_back_on_bad_row(self):
        self._seed(self.app)
        st, before = call(self.app, "GET", "/api/export")
        bad = dict(before)
        bad["products"] = [{"id": 1, "name": "x", "location_id": 999}]  # no such location
        st, out = call(self.app, "POST", "/api/import", {"dump": bad, "replace": True})
        self.assertEqual(st, 400)
        self.assertEqual(call(self.app, "GET", "/api/export")[1], before)

    def test_backup_written_and_pruned(self):
        bk = pathlib.Path(self.app.cfg["BACKUP_DIR"])
        bk.mkdir(parents=True, exist_ok=True)
        for i in range(35):
            (bk / ("fridgepad_2020-01-01_%04d.db" % i)).write_bytes(b"old")
        st, out = call(self.app, "POST", "/api/backup")
        self.assertEqual(st, 200)
        path = pathlib.Path(out["path"])
        self.assertTrue(path.is_file())
        self.assertTrue(path.name.startswith("fridgepad_" + iso(today())))
        files = sorted(p.name for p in bk.glob("fridgepad_*.db"))
        self.assertEqual(len(files), 30)
        self.assertIn(path.name, files)
        self.assertFalse((bk / "fridgepad_2020-01-01_0005.db").exists())  # six oldest pruned
        self.assertTrue((bk / "fridgepad_2020-01-01_0006.db").exists())
        con = sqlite3.connect(str(path))
        try:
            self.assertIsNotNone(con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='chores'").fetchone())
        finally:
            con.close()

    def test_search(self):
        db = self.app.db()
        db.execute("INSERT INTO recipes(title,tags) VALUES('Spinach Pie','[\"vegetarian\"]')")
        db.execute("INSERT INTO products(name,aliases) VALUES('Spinach','')")
        db.execute("INSERT INTO products(name,aliases) VALUES('Milk','baby spinach')")
        db.commit(); db.close()
        self.app.backend.add_task("shop", "spinach")
        self.app.backend.add_task("todo", "call about spinach")
        self.app.backend.add_task("todo", "unrelated")
        st, r = call(self.app, "GET", "/api/search?q=spin")
        self.assertEqual([x["title"] for x in r["recipes"]], ["Spinach Pie"])
        self.assertEqual(len(r["products"]), 2)
        self.assertEqual([t["content"] for t in r["tasks"]], ["spinach", "call about spinach"])
        self.assertEqual(r["tasks"][0]["list"], "shop")
        self.assertEqual(call(self.app, "GET", "/api/search?q=")[1], {"recipes": [], "products": [], "tasks": []})

        # max 8 per kind
        db = self.app.db()
        for i in range(10): db.execute("INSERT INTO recipes(title) VALUES(?)", ("Spinach %d" % i,))
        db.commit(); db.close()
        st, r = call(self.app, "GET", "/api/search?q=spinach")
        self.assertEqual(len(r["recipes"]), 8)

        # LIKE wildcards in the query are literal
        db = self.app.db()
        db.execute("INSERT INTO recipes(title) VALUES('100% rye')")
        db.commit(); db.close()
        st, r = call(self.app, "GET", "/api/search?q=%25")
        self.assertEqual([x["title"] for x in r["recipes"]], ["100% rye"])

class BackupHouseholdsTest(unittest.TestCase):
    def test_each_household_and_auth_backed_up_and_pruned_separately(self):
        from tests.helpers import make_app
        app = make_app(); bk = pathlib.Path(app.cfg["BACKUP_DIR"]); bk.mkdir(parents=True, exist_ok=True)
        c = app.authdb(); c.execute("INSERT INTO households(id,name) VALUES('lark','Lark')"); c.commit(); c.close()
        for i in range(33): (bk / ("fridgepad-lark_2020-01-01_%04d.db" % i)).write_bytes(b"old")
        from app import system
        paths = system.backup_all(app)
        names = sorted(pathlib.Path(p).name for p in paths)
        self.assertTrue(any(n.startswith("fridgepad_") for n in names)); self.assertTrue(any(n.startswith("fridgepad-lark_") for n in names)); self.assertTrue(any(n.startswith("auth_") for n in names))
        self.assertEqual(len(list(bk.glob("fridgepad-lark_*.db"))), 30)   # lark pruned on its own
        self.assertEqual(len(list(bk.glob("fridgepad_*.db"))), 1)         # home untouched by lark's pruning
        before = len(list(bk.glob("auth_*.db"))); system.backup_all(app, []); self.assertEqual(len(list(bk.glob("fridgepad_*.db"))), 1)  # empty list means auth only, not everything
if __name__ == "__main__":
    unittest.main()
