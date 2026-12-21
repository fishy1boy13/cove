import unittest, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app import db as dbmod, stockcore as sc
import tempfile

class T(unittest.TestCase):
    def setUp(self): self.db = dbmod.init(tempfile.mkdtemp() + "/t.db")
    def test_flow(self):
        r = sc.quick_add(self.db, "2 cups flour"); self.assertTrue(r["created"]); pid = r["product_id"]
        self.assertAlmostEqual(sc.total_qty(self.db, pid), 2.0)
        c = sc.check_ingredient(self.db, {"qty": 1.0, "unit": "cup", "name": "flour"}); self.assertEqual(c["status"], "have")
        c = sc.check_ingredient(self.db, {"qty": 3.0, "unit": "cup", "name": "flour"}); self.assertEqual((c["status"], round(c["missing_qty"], 2)), ("partial", 1.0))
        c = sc.check_ingredient(self.db, {"qty": 100.0, "unit": "ml", "name": "flour"}); self.assertEqual(c["status"], "have")  # vol family converts
        c = sc.check_ingredient(self.db, {"qty": 100.0, "unit": "g", "name": "flour"}); self.assertEqual(c["status"], "unknown_unit")
        c = sc.check_ingredient(self.db, {"qty": 1.0, "unit": "", "name": "eggs"}); self.assertEqual(c["status"], "missing")
        u = sc.consume_ingredient(self.db, {"qty": 0.5, "unit": "cup", "name": "flour"}); self.assertEqual(u["status"], "used"); self.assertAlmostEqual(sc.total_qty(self.db, pid), 1.5)
    def test_fifo_and_low(self):
        pid = sc.create_product(self.db, "milk", "l", min_stock=2)
        sc.purchase(self.db, pid, 1, best_before="2030-02-01"); sc.purchase(self.db, pid, 1, best_before="2030-01-01")
        self.assertEqual(sc.consume(self.db, pid, 1.5), 1.5)
        left = self.db.execute("SELECT best_before,qty FROM stock").fetchall(); self.assertEqual((left[0]["best_before"], round(left[0]["qty"], 2)), ("2030-02-01", 0.5))
        self.assertEqual(sc.low_products(self.db)[0]["name"], "milk")
    def test_brands_add_up(self):
        a = sc.create_product(self.db, "Horizon Organic Milk", "cup", item="Milk", brand="Horizon") if False else None
        self.db.execute("INSERT INTO products(name,unit,item,brand) VALUES('Horizon Organic Milk','cup','Milk','Horizon')")
        self.db.execute("INSERT INTO products(name,unit,item,brand) VALUES('Store Milk','cup','Milk','Store')")
        p1, p2 = [r["id"] for r in self.db.execute("SELECT id FROM products ORDER BY id")]
        sc.purchase(self.db, p1, 2, best_before="2030-03-01"); sc.purchase(self.db, p2, 3, best_before="2030-02-01")
        c = sc.check_ingredient(self.db, {"qty": 4.0, "unit": "cup", "name": "milk"}); self.assertEqual(c["status"], "have"); self.assertAlmostEqual(c["stock_qty"], 5.0)
        u = sc.consume_ingredient(self.db, {"qty": 4.0, "unit": "cup", "name": "milk"}); self.assertEqual(u["status"], "used")
        self.assertAlmostEqual(sc.total_qty(self.db, p2), 0.0); self.assertAlmostEqual(sc.total_qty(self.db, p1), 1.0)  # earliest-expiring brand used first
        self.assertEqual(len(sc.find_products(self.db, "Milk")), 2)
if __name__ == "__main__": unittest.main()
