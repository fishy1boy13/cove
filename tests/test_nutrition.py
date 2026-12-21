"""Serving size, package size, nutrition and used-in-recipes on products. Run: python3 -I tests/test_nutrition.py"""
import pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import make_app, call
from app import catalog

OFF = {"code": "016000275263", "product_name": "Cheerios", "brands": "General Mills", "quantity": "8.9 oz",
       "serving_size": "1 1/2 cup (39 g)", "nutriscore_grade": "b",
       "nutriments": {"energy-kcal_serving": 140, "fat_serving": 2.5, "proteins_serving": 5, "sodium_serving": 0.19,
                      "energy-kcal_100g": 359, "carbohydrates_100g": 74}}


class Nutrition(unittest.TestCase):
    def test_parse_off(self):
        rec = catalog._off_record(OFF)
        self.assertEqual(rec["serving_size"], "1 1/2 cup (39 g)")
        n = rec["nutrition"]
        self.assertEqual(n["per_serving"]["calories"], 140.0)
        self.assertEqual(n["per_serving"]["sodium_mg"], 190.0)   # g -> mg
        self.assertEqual(n["per_100g"]["carbs"], 74.0)
        self.assertEqual(n["grade"], "b")
        self.assertEqual(catalog._nutrition({}), {})
        self.assertEqual(catalog._nutrition({"energy_100g": 418.4})["per_100g"]["calories"], 100.0)   # kJ only

    def test_draft_create_and_recipes(self):
        app = make_app()
        d = catalog.draft(catalog._off_record(OFF))
        self.assertEqual(d["serving_size"], "1 1/2 cup (39 g)")
        st, p = call(app, "POST", "/api/products", dict(d, name="Cheerios", unit="oz", barcode=d.get("barcode") or "016000275263"))
        self.assertEqual(st, 200)
        self.assertEqual(p["nutrition"]["per_serving"]["fat"], 2.5)
        self.assertEqual(p["serving_size"], "1 1/2 cup (39 g)")
        self.assertEqual(p["recipes"], [])
        st, r = call(app, "POST", "/api/recipes", {"title": "Cereal bars", "servings": 4,
                     "ingredients": [{"name": "cheerios", "qty": 2, "unit": "cup"}], "steps": ["Mix"]})
        self.assertIn(st, (200, 201))
        st, p = call(app, "GET", "/api/products/%d" % p["id"])
        self.assertEqual([x["title"] for x in p["recipes"]], ["Cereal bars"])
        st, p = call(app, "PUT", "/api/products/%d" % p["id"], {"serving_size": "1 cup", "nutrition": {"per_serving": {"calories": 100}}})
        self.assertEqual((p["serving_size"], p["nutrition"]["per_serving"]["calories"]), ("1 cup", 100))

    def test_sweep_fills_everything_it_can_and_retries_weekly(self):
        from unittest import mock
        app = make_app()
        st, p = call(app, "POST", "/api/products", {"name": "Cheerios", "unit": "oz", "barcode": "016000275263"})
        st, q = call(app, "POST", "/api/products", {"name": "Mystery jar", "unit": "pcs"})
        rec = catalog._off_record(OFF)
        rec["image_url"] = "https://images.example/front.jpg"
        calls = []
        def fake_product(code):
            calls.append(code); return rec if code == "016000275263" else None
        with mock.patch.object(catalog, "off_product", fake_product), \
             mock.patch.object(catalog, "off_search", lambda *a, **k: []), \
             mock.patch("app.images.commons_image", lambda q: None), \
             mock.patch("app.images.download_and_store", lambda *a, **k: {"url": "/img/products/x.jpg"}):
            catalog.sweep(app)
            full = call(app, "GET", "/api/products/%d" % p["id"])[1]
            self.assertEqual(full["serving_size"], "1 1/2 cup (39 g)")
            self.assertEqual(full["nutrition"]["per_serving"]["calories"], 140.0)
            n = len(calls)
            catalog.sweep(app)   # tried today: not retried
            self.assertEqual(len(calls), n)
            inc = call(app, "GET", "/api/products?incomplete=1")[1]
            self.assertEqual([x["name"] for x in inc], ["Mystery jar"])
            call(app, "PUT", "/api/products/%d" % q["id"], {"details_ok": True})
            self.assertEqual(call(app, "GET", "/api/products?incomplete=1")[1], [])

    def test_old_database_gets_columns(self):
        import sqlite3, tempfile, os
        from app import db
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        old = db.SCHEMA.replace(", serving_size TEXT DEFAULT '', nutrition TEXT DEFAULT '{}', details_ok INTEGER DEFAULT 0, enriched_at TEXT DEFAULT ''", "")   # the schema before these columns
        c = sqlite3.connect(path); c.executescript(old); c.commit(); c.close()
        self.assertNotIn("serving_size", {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(products)")})
        db.init(path).close()
        cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(products)")}
        self.assertTrue({"serving_size", "nutrition", "details_ok"} <= cols)


if __name__ == "__main__": unittest.main()
