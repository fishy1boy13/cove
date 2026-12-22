"""Stock lane tests: products/flags, FIFO, open split, transfer, adjust, barcode, scan, expiring.
Off-by-one dates are relative to today so the suite never rots."""
import sys, pathlib, unittest
from datetime import date, timedelta
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from helpers import make_app, call

def day(n): return (date.today() + timedelta(days=n)).isoformat()

class StockTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def api(self, method, path, body=None):
        status, data = call(self.app, method, path, body)
        self.assertEqual(status, 200, data)
        return data

    def product(self, **body):
        body.setdefault("name", "thing")
        return self.api("POST", "/api/products", body)

    # ------------------------------------------------------------- list flags
    def test_list_flags_and_filters(self):
        milk = self.product(name="milk", unit="l", min_stock=2, qty=1, best_before=day(2), location_id=1)
        flour = self.product(name="flour", qty=5, best_before=day(-1))
        self.assertTrue(milk["low"]); self.assertTrue(milk["expiring_soon"]); self.assertFalse(milk["expired"])
        self.assertEqual(milk["next_expiry"], day(2)); self.assertEqual(milk["qty"], 1); self.assertEqual(len(milk["entries"]), 1)
        self.assertFalse(flour["low"]); self.assertTrue(flour["expired"]); self.assertFalse(flour["expiring_soon"])
        self.assertEqual(self.api("GET", "/api/products?q=milk")[0]["entries"], 1)  # list folds batches into a count

        self.assertEqual([p["name"] for p in self.api("GET", "/api/products?low=1")], ["milk"])
        self.assertEqual(sorted(p["name"] for p in self.api("GET", "/api/products?expiring=1")), ["flour", "milk"])
        self.assertEqual([p["name"] for p in self.api("GET", "/api/products?q=flo")], ["flour"])
        self.assertEqual([p["name"] for p in self.api("GET", "/api/products?location=1")], ["milk"])

    # ------------------------------------------------------ purchase/consume FIFO
    def test_purchase_consume_fifo(self):
        p = self.product(name="yogurt")
        self.api("POST", "/api/products/%d/purchase" % p["id"], {"qty": 1, "best_before": "2030-02-01"})
        self.api("POST", "/api/products/%d/purchase" % p["id"], {"qty": 1, "best_before": "2030-01-01"})
        out = self.api("POST", "/api/products/%d/consume" % p["id"], {"qty": 1.5})
        self.assertEqual(len(out["entries"]), 1)
        self.assertEqual(out["entries"][0]["best_before"], "2030-02-01")
        self.assertAlmostEqual(out["entries"][0]["qty"], 0.5)
        self.assertAlmostEqual(out["qty"], 0.5)
        log = self.api("GET", "/api/stock/log?product_id=%d" % p["id"])
        self.assertEqual([r["action"] for r in log].count("purchase"), 2)
        self.assertEqual(log[0]["action"], "consume")

    # --------------------------------------------------------------- open split
    def test_open_split(self):
        p = self.product(name="juice", qty=2, best_before="2030-01-01")
        self.api("POST", "/api/products/%d/purchase" % p["id"], {"qty": 1, "best_before": "2030-02-01"})
        out = self.api("POST", "/api/products/%d/open" % p["id"], {"qty": 1.5})
        self.assertAlmostEqual(out["qty"], 3)  # splitting never changes the total
        opened = [e for e in out["entries"] if e["opened"]]
        self.assertEqual(len(opened), 1)
        self.assertAlmostEqual(opened[0]["qty"], 1.5)
        self.assertEqual(opened[0]["best_before"], "2030-01-01")
        # the remainder of the split batch stays unopened
        unopened = sorted(e["qty"] for e in out["entries"] if not e["opened"])
        self.assertEqual(unopened, [0.5, 1])

    # ----------------------------------------------------------------- transfer
    def test_transfer(self):
        p = self.product(name="rice", unit="kg", qty=3, location_id=1)
        out = self.api("POST", "/api/products/%d/transfer" % p["id"], {"qty": 1.5, "location_id": 2})
        self.assertAlmostEqual(out["qty"], 3)
        by_loc = sorted((e["location_id"], e["qty"]) for e in out["entries"])
        self.assertEqual(by_loc, [(1, 1.5), (2, 1.5)])
        self.assertEqual(self.api("GET", "/api/stock/log?product_id=%d" % p["id"])[0]["action"], "transfer")

    # ------------------------------------------------------------------- adjust
    def test_adjust(self):
        p = self.product(name="beans", qty=2)
        self.assertAlmostEqual(self.api("POST", "/api/products/%d/adjust" % p["id"], {"qty": 5})["qty"], 5)
        self.assertAlmostEqual(self.api("POST", "/api/products/%d/adjust" % p["id"], {"qty": 1})["qty"], 1)
        log = self.api("GET", "/api/stock/log?product_id=%d" % p["id"])
        self.assertEqual([r["action"] for r in log].count("adjust"), 2)
        self.assertAlmostEqual(log[0]["qty"], -4)

    # ---------------------------------------------------------------- barcode
    def test_upc_and_ean_spelling_match(self):
        p = self.product(name="cereal", barcode="016000275263")
        q = self.product(name="soda", barcode="0049000006346")
        for code, want in (("0016000275263", p), ("049000006346", q)):
            got = self.api("POST", "/api/stock/scan", {"code": code, "mode": "lookup"})
            self.assertEqual((got["result"], got["product"]["id"]), ("done", want["id"]))

    def test_by_barcode(self):
        p = self.product(name="chips", barcode="012345678905")
        got = self.api("GET", "/api/products/by-barcode/012345678905")
        self.assertEqual((got["found"], got["source"], got["product"]["id"]), (True, "local", p["id"]))

        with mock.patch("app.stock.off_lookup", return_value={"name": "Chips", "image_url": "http://img/x.png"}) as off:
            got = self.api("GET", "/api/products/by-barcode/11111111")
        self.assertEqual((got["found"], got["source"], got["draft"]["name"]), (True, "off", "Chips"))
        self.assertEqual(got["draft"]["barcode"], "11111111"); off.assert_called_once_with("11111111")

        with mock.patch("app.stock.off_lookup", return_value=None):
            self.assertEqual(self.api("GET", "/api/products/by-barcode/22222222"), {"found": False})
        with mock.patch("app.stock.off_lookup", side_effect=AssertionError("too short: must not call OFF")):
            self.assertEqual(self.api("GET", "/api/products/by-barcode/123"), {"found": False})

    # -------------------------------------------------------------------- scan
    def test_scan_flow(self):
        p = self.product(name="milk", unit="l", barcode="1111111111", qty=1)
        self.app.backend.add_task("shop", "2 l milk")
        got = self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "in", "qty": 1})
        self.assertEqual((got["result"], got["action"], got.get("ticked")), ("done", "in", True))
        self.assertEqual(self.app.backend.list_tasks("shop"), [])
        self.assertAlmostEqual(got["product"]["qty"], 2)

        self.assertEqual(self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "out"})["product"]["qty"], 1)
        opened = self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "open"})["product"]
        self.assertTrue(any(e["opened"] for e in opened["entries"]))
        look = self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "lookup"})
        self.assertEqual((look["action"], look["product"]["qty"]), ("lookup", 1))  # lookup never changes stock

        self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "out", "qty": 5})
        empty = self.api("POST", "/api/stock/scan", {"code": "1111111111", "mode": "out"})
        self.assertEqual(empty["result"], "empty"); self.assertEqual(empty["product"]["id"], p["id"])

        unk = self.api("POST", "/api/stock/scan", {"code": "22222222", "mode": "in"})
        self.assertEqual((unk["result"], unk["draft"]["barcode"]), ("unknown", "22222222"))
        with mock.patch("app.stock.off_lookup", return_value={"name": "Unknown snack"}):
            unk = self.api("POST", "/api/stock/scan", {"code": "33333333", "mode": "lookup"})
        self.assertEqual(unk["draft"]["name"], "Unknown snack")

    # ---------------------------------------------------------------- expiring
    def test_expiring(self):
        self.product(name="soon", qty=1, best_before=day(2))
        self.product(name="past", qty=1, best_before=day(-1))
        self.product(name="later", qty=1, best_before=day(30))
        rows = self.api("GET", "/api/stock/expiring?days=7")
        self.assertEqual([r["name"] for r in rows], ["past", "soon"])  # sorted by best_before, expired included
        self.assertEqual(rows[0]["days_left"], -1)

    # ------------------------------------------------------- locations + CRUD
    def test_locations_and_product_delete(self):
        loc = self.api("POST", "/api/locations", {"name": "Garage"})
        self.assertEqual(loc["name"], "Garage")
        self.assertEqual(call(self.app, "POST", "/api/locations", {"name": "Garage"})[0], 400)  # duplicate
        self.assertEqual(self.api("PUT", "/api/locations/%d" % loc["id"], {"name": "Garage shelf"})["name"], "Garage shelf")

        p = self.product(name="eggs", location_id=loc["id"], qty=1)
        self.assertEqual(self.api("DELETE", "/api/locations/%d" % loc["id"]), {"ok": True})
        self.assertIsNone(self.api("GET", "/api/products/%d" % p["id"])["location_id"])  # location cleared, product kept

        self.api("PUT", "/api/products/%d" % p["id"], {"barcode": "99999999", "location_id": 2})
        got = self.api("GET", "/api/products/%d" % p["id"])
        self.assertEqual((got["barcode"], got["location"]), ("99999999", "Freezer"))
        self.assertEqual(self.api("GET", "/api/products/by-barcode/99999999")["source"], "local")

        self.assertEqual(self.api("DELETE", "/api/products/%d" % p["id"]), {"ok": True})
        self.assertEqual(call(self.app, "GET", "/api/products/%d" % p["id"])[0], 404)
        kept = self.api("GET", "/api/stock/log?product_id=%d" % p["id"])
        self.assertEqual([r["action"] for r in kept], ["purchase"])  # log survives the product

    def test_quick_add(self):
        got = self.api("POST", "/api/stock/quick-add", {"text": "2 cups flour", "best_before": "2030-01-01"})
        self.assertTrue(got["created"]); self.assertAlmostEqual(got["qty"], 2)
        rows = self.api("GET", "/api/products?q=flour")
        self.assertEqual(len(rows), 1); self.assertAlmostEqual(rows[0]["qty"], 2)

if __name__ == "__main__": unittest.main()
