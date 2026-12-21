import base64, pathlib, sys, unittest, urllib.parse
from datetime import date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tests.helpers import make_app, call
from app import server

def iso(d): return d.isoformat()
def today(): return date.today()

def call_h(app, method, path, body=None, headers=None):
    """helpers.call with request headers (household selection)."""
    u = urllib.parse.urlparse(path)
    try: return app.dispatch(method, u.path, urllib.parse.parse_qs(u.query), body, headers=headers)
    except server.ApiError as e: return e.status, {"error": e.msg}


class BatteryTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_charge_cycles_and_due(self):
        st, b = call(self.app, "POST", "/api/batteries",
                     {"name": "AA remote", "kind": "AA", "location": "Living room", "interval_days": 30})
        self.assertEqual(st, 200)
        self.assertEqual((b["kind"], b["location"], b["interval_days"]), ("AA", "Living room", 30))
        self.assertEqual((b["charge_cycles"], b["last_charged"], b["days_since"]), (0, None, None))
        self.assertTrue(b["due"])  # never charged with an interval set
        bid = b["id"]

        st, b = call(self.app, "POST", "/api/batteries/%d/charge" % bid, {"note": "fresh cells"})
        self.assertEqual(st, 200)
        self.assertEqual((b["charge_cycles"], b["last_charged"], b["days_since"]), (1, iso(today()), 0))
        self.assertFalse(b["due"])
        st, b = call(self.app, "POST", "/api/batteries/%d/charge" % bid)
        self.assertEqual(b["charge_cycles"], 2)
        st, log = call(self.app, "GET", "/api/batteries/%d/log" % bid)
        self.assertEqual([r["note"] for r in log], ["", "fresh cells"])  # newest first
        self.assertEqual(log[0]["battery_id"], bid)
        self.assertTrue(log[0]["ts"])

        st, b = call(self.app, "PUT", "/api/batteries/%d" % bid, {"last_charged": iso(today() - timedelta(days=31))})
        self.assertEqual((b["days_since"], b["due"]), (31, True))
        st, b = call(self.app, "PUT", "/api/batteries/%d" % bid, {"interval_days": None})
        self.assertFalse(b["due"])  # no interval, no reminder
        st, b = call(self.app, "PUT", "/api/batteries/%d" % bid, {"interval_days": 31})
        self.assertTrue(b["due"])  # exactly on the interval

        st, items = call(self.app, "GET", "/api/batteries")
        self.assertEqual([i["id"] for i in items], [bid])

        st, out = call(self.app, "DELETE", "/api/batteries/%d" % bid)
        self.assertEqual(out, {"ok": True})
        self.assertEqual(call(self.app, "GET", "/api/batteries/%d/log" % bid)[0], 404)
        self.assertEqual(call(self.app, "PUT", "/api/batteries/%d" % bid, {"name": "x"})[0], 404)

    def test_validation(self):
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"kind": "AA"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"name": " "})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"name": "x", "interval_days": 0})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"name": "x", "interval_days": "soon"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"name": "x", "last_charged": "nope"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/batteries", {"name": "x", "charge_cycles": -1})[0], 400)


class EquipmentTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_warranty_math(self):
        st, e = call(self.app, "POST", "/api/equipment",
                     {"name": "Fridge", "model": "X1", "serial": "S", "purchased": "2025-01-05",
                      "warranty_until": iso(today() + timedelta(days=10))})
        self.assertEqual(st, 200)
        self.assertEqual(e["purchased"], "2025-01-05")
        self.assertEqual((e["warranty_days_left"], e["warranty_soon"]), (10, True))
        eid = e["id"]

        st, e = call(self.app, "PUT", "/api/equipment/%d" % eid, {"warranty_until": iso(today() + timedelta(days=60))})
        self.assertTrue(e["warranty_soon"])  # boundary still counts
        st, e = call(self.app, "PUT", "/api/equipment/%d" % eid, {"warranty_until": iso(today() + timedelta(days=61))})
        self.assertFalse(e["warranty_soon"])
        st, e = call(self.app, "PUT", "/api/equipment/%d" % eid, {"warranty_until": iso(today() - timedelta(days=1))})
        self.assertEqual((e["warranty_days_left"], e["warranty_soon"]), (-1, False))
        st, e = call(self.app, "PUT", "/api/equipment/%d" % eid, {"warranty_until": None})
        self.assertEqual((e["warranty_days_left"], e["warranty_soon"]), (None, False))

    def test_validation(self):
        self.assertEqual(call(self.app, "POST", "/api/equipment", {"model": "x"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/equipment", {"name": "x", "warranty_until": "nope"})[0], 400)
        self.assertEqual(call(self.app, "PUT", "/api/equipment/999", {"name": "x"})[0], 404)


class EquipmentFileTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.data = pathlib.Path(self.app.cfg["DATA_DIR"])
        st, e = call(self.app, "POST", "/api/equipment", {"name": "Dishwasher"})
        self.eid = e["id"]

    def upload(self, filename, raw, headers=None):
        body = {"filename": filename, "data_base64": base64.b64encode(raw).decode()}
        return call_h(self.app, "POST", "/api/equipment/%d/file" % self.eid, body, headers)

    def test_upload_replace_and_delete(self):
        st, e = self.upload("manual.pdf", b"%PDF-1.4 hello")
        self.assertEqual(st, 200)
        self.assertEqual(e["file"], "/files/home/equipment/%d-manual.pdf" % self.eid)
        path = self.data / "files" / "home" / "equipment" / ("%d-manual.pdf" % self.eid)
        self.assertEqual(path.read_bytes(), b"%PDF-1.4 hello")

        st, e = self.upload("front photo (1).PNG", b"\x89PNG data")
        self.assertEqual(st, 200)
        self.assertEqual(e["file"], "/files/home/equipment/%d-front_photo__1_.PNG" % self.eid)
        self.assertFalse(path.exists())  # old file replaced
        new = self.data / "files" / "home" / "equipment" / ("%d-front_photo__1_.PNG" % self.eid)
        self.assertEqual(new.read_bytes(), b"\x89PNG data")

        st, out = call(self.app, "DELETE", "/api/equipment/%d" % self.eid)
        self.assertEqual(out, {"ok": True})
        self.assertFalse(new.exists())

    def test_bad_extension_base64_and_fields(self):
        for name in ("setup.exe", "noext", "shell.sh"):
            self.assertEqual(self.upload(name, b"nope")[0], 400, name)
        self.assertEqual(call_h(self.app, "POST", "/api/equipment/%d/file" % self.eid,
                                {"filename": "x.txt", "data_base64": "not base64!!"})[0], 400)
        self.assertEqual(call_h(self.app, "POST", "/api/equipment/%d/file" % self.eid, {"filename": "x.txt"})[0], 400)
        self.assertEqual(call_h(self.app, "POST", "/api/equipment/%d/file" % self.eid,
                                {"data_base64": "eA=="})[0], 400)
        self.assertEqual(call_h(self.app, "POST", "/api/equipment/999/file",
                                {"filename": "x.txt", "data_base64": "eA=="})[0], 404)
        self.assertEqual(list((self.data / "files").rglob("*")) if (self.data / "files").exists() else [], [])

    def test_traversal_filename_stays_in_folder(self):
        st, e = self.upload("../../etc/passwd.pdf", b"data")
        self.assertEqual(st, 200)
        folder = (self.data / "files" / "home" / "equipment").resolve()
        name = e["file"].rsplit("/", 1)[-1]
        self.assertNotIn("/", name)
        path = (folder / name).resolve()
        self.assertEqual(path.parent, folder)
        self.assertTrue(path.exists())
        self.assertFalse((self.data / "etc").exists())

    def test_size_cap(self):
        big = b"x" * (10 * 1024 * 1024 + 1)
        self.assertEqual(self.upload("big.txt", big)[0], 413)
        st, e = self.upload("limit.txt", b"x" * (10 * 1024 * 1024))
        self.assertEqual(st, 200)  # exactly 10 MB is allowed

    def test_household_folder(self):
        auth = self.app.authdb()
        auth.execute("INSERT INTO households(id,name) VALUES('cabin','Cabin')")
        auth.commit(); auth.close()
        st, e = call_h(self.app, "POST", "/api/equipment", {"name": "Cabin oven"}, headers={"x-household": "cabin"})
        self.assertEqual(st, 200)
        body = {"filename": "manual.pdf", "data_base64": base64.b64encode(b"pdf").decode()}
        st, e = call_h(self.app, "POST", "/api/equipment/%d/file" % e["id"], body, headers={"x-household": "cabin"})
        self.assertEqual(st, 200)
        self.assertEqual(e["file"], "/files/cabin/equipment/%d-manual.pdf" % e["id"])
        self.assertTrue((self.data / "files" / "cabin" / "equipment" / ("%d-manual.pdf" % e["id"])).is_file())


class AlertsTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def seed(self):
        db = self.app.db()
        t = today()
        for name, due in (("past", t - timedelta(days=1)), ("today", t), ("tomorrow", t + timedelta(days=1))):
            db.execute("INSERT INTO chores(name,next_due) VALUES(?,?)", (name, iso(due)))
        db.execute("INSERT INTO chores(name) VALUES('none')")
        db.execute("INSERT INTO products(name,unit,min_stock) VALUES('milk','l',2)")
        db.execute("INSERT INTO stock(product_id,qty) VALUES(1,1)")  # low
        db.execute("INSERT INTO products(name,unit,min_stock) VALUES('eggs','',2)")
        db.execute("INSERT INTO stock(product_id,qty,best_before) VALUES(2,3,?)", (iso(t + timedelta(days=3)),))
        db.execute("INSERT INTO stock(product_id,qty,best_before) VALUES(2,1,?)", (iso(t - timedelta(days=2)),))
        db.execute("INSERT INTO products(name) VALUES('salt')")
        db.execute("INSERT INTO stock(product_id,qty,best_before) VALUES(3,1,?)", (iso(t + timedelta(days=5)),))
        db.execute("INSERT INTO products(name,min_stock) VALUES('rice',5)")  # low, no stock
        db.execute("INSERT INTO batteries(name,interval_days,last_charged) VALUES('due',7,?)", (iso(t - timedelta(days=8)),))
        db.execute("INSERT INTO batteries(name,interval_days,last_charged) VALUES('fresh',7,?)", (iso(t - timedelta(days=1)),))
        db.execute("INSERT INTO batteries(name) VALUES('no interval')")
        db.execute("INSERT INTO equipment(name,warranty_until) VALUES('soon',?)", (iso(t + timedelta(days=10)),))
        db.execute("INSERT INTO equipment(name,warranty_until) VALUES('later',?)", (iso(t + timedelta(days=100)),))
        db.execute("INSERT INTO equipment(name,warranty_until) VALUES('expired',?)", (iso(t - timedelta(days=3)),))
        db.commit(); db.close()

    def test_counts(self):
        self.seed()
        st, a = call(self.app, "GET", "/api/home/alerts")
        self.assertEqual(st, 200)
        self.assertEqual(a["chores_due"], 2)          # past + today, not tomorrow
        self.assertEqual(a["expiring_products"], 2)  # eggs (soon and expired) + salt (5 days)
        self.assertEqual(a["low_products"], 2)       # milk + rice
        self.assertEqual([b["name"] for b in a["batteries_due"]], ["due"])
        self.assertEqual([e["name"] for e in a["warranties"]], ["soon"])
        self.assertEqual(a["total"], 2 + 2 + 2 + 1 + 1)

    def test_empty(self):
        st, a = call(self.app, "GET", "/api/home/alerts")
        self.assertEqual(st, 200)
        self.assertEqual(a, {"batteries_due": [], "warranties": [], "chores_due": 0,
                             "expiring_products": 0, "low_products": 0, "total": 0})


if __name__ == "__main__":
    unittest.main()
