import unittest, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import helpers
from app import shopping, stockcore as sc


class T(unittest.TestCase):
    def setUp(self):
        self.app = helpers.make_app()
        self.db = self.app.db()

    def tearDown(self):
        self.db.close()

    def call(self, method, path, body=None):
        return helpers.call(self.app, method, path, body)

    def shop(self):
        return self.call("GET", "/api/lists/shop")[1]["items"]

    def add_missing(self, groups, **kw):
        return shopping.add_missing(self.db, self.app.backend, groups, **kw)

    # --- lists + aisles -------------------------------------------------
    def test_aisle_assignment_and_sort(self):
        st, out = self.call("POST", "/api/lists/shop", {"names": ["paper towels", "milk", "tomatoes", "mystery thing"]})
        self.assertEqual(st, 200)
        self.assertEqual(len(out["added"]), 4)
        items = self.shop()
        self.assertEqual([i["aisle"] for i in items], ["Produce", "Dairy & eggs", "Household", "Other"])
        sorts = [i["aisle_sort"] for i in items]
        self.assertEqual(sorts, sorted(sorts))

    def test_common_items_land_in_the_right_aisle(self):
        names = {"Sharp Cheddar": "Dairy & eggs", "Heavy Cream": "Dairy & eggs", "Romaine Lettuce": "Produce",
                 "Chicken Leg Quarters": "Meat & seafood", "Pork Chops": "Meat & seafood", "Venison": "Meat & seafood",
                 "Penne": "Pasta, rice & grains", "Brussels sprouts": "Produce"}
        self.call("POST", "/api/lists/shop", {"names": list(names)})
        got = {i["content"]: i["aisle"] for i in self.shop()}
        self.assertEqual(got, names)

    def test_existing_installs_pick_up_new_default_keywords_once(self):
        self.db.execute("UPDATE aisles SET keywords='milk' WHERE name='Dairy & eggs'")
        self.db.execute("PRAGMA user_version=0")
        from app import db as dbmod
        dbmod._grow_aisle_keywords(self.db)
        kw = self.db.execute("SELECT keywords FROM aisles WHERE name='Dairy & eggs'").fetchone()[0].split(",")
        self.assertIn("cheddar", kw); self.assertEqual(kw[0], "milk")           # added after the person's own words
        self.db.execute("UPDATE aisles SET keywords='milk' WHERE name='Dairy & eggs'")
        dbmod._grow_aisle_keywords(self.db)                                      # same version: a deliberate removal sticks
        self.assertEqual(self.db.execute("SELECT keywords FROM aisles WHERE name='Dairy & eggs'").fetchone()[0], "milk")

    def test_product_aisle_wins_over_keywords(self):
        drinks = self.db.execute("SELECT id FROM aisles WHERE name='Drinks'").fetchone()["id"]
        sc.create_product(self.db, "tomato paste", "can", aisle_id=drinks)
        self.db.commit()
        self.call("POST", "/api/lists/shop", {"names": ["tomato paste"]})
        self.assertEqual(self.shop()[0]["aisle"], "Drinks")

    def test_add_close_and_stock_on_tick(self):
        st, out = self.call("POST", "/api/lists/shop", {"names": ["2 cup flour"]})
        tid = out["added"][0]["id"]
        self.assertEqual(len(self.shop()), 1)
        st, out = self.call("POST", "/api/lists/shop/%s/close" % tid, {"stock": True})
        self.assertEqual(st, 200)
        self.assertTrue(out["ok"])
        self.assertEqual(out["stocked"]["name"], "flour")
        self.assertAlmostEqual(out["stocked"]["qty"], 2.0)
        self.assertEqual(out["stocked"]["unit"], "cup")
        self.assertEqual(self.shop(), [])
        self.assertAlmostEqual(sc.total_qty(self.db, out["stocked"]["product_id"]), 2.0)

    def test_close_without_stock_and_todo_due_order(self):
        st, out = self.call("POST", "/api/lists/shop", {"names": ["milk"]})
        st, out = self.call("POST", "/api/lists/shop/%s/close" % out["added"][0]["id"])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(self.shop(), [])
        self.call("POST", "/api/lists/todo", {"content": "later"})
        self.call("POST", "/api/lists/todo", {"content": "soon", "due": "2026-12-25"})
        items = self.call("GET", "/api/lists/todo")[1]["items"]
        self.assertEqual([i["content"] for i in items], ["soon", "later"])
        self.assertNotIn("aisle", items[0])

    def test_unknown_list_is_404(self):
        st, out = self.call("GET", "/api/lists/menu")
        self.assertEqual(st, 404)

    def test_blank_names_skipped(self):
        st, out = self.call("POST", "/api/lists/shop", {"names": ["milk", " ", ""]})
        self.assertEqual([a["content"] for a in out["added"]], ["milk"])

    def test_aisles_put_keeps_ids_and_moves_products(self):
        aisles = self.call("GET", "/api/aisles")[1]
        produce = next(a for a in aisles if a["name"] == "Produce")
        drinks = next(a for a in aisles if a["name"] == "Drinks")
        pid = sc.create_product(self.db, "kale", "bunch", aisle_id=produce["id"])
        sid = sc.create_product(self.db, "soda", "can", aisle_id=drinks["id"])
        self.db.commit()
        st, out = self.call("PUT", "/api/aisles", [
            {"id": produce["id"], "name": "Fresh", "sort": 0, "keywords": "kale"},
            {"name": "Pantry", "sort": 1, "keywords": "flour"},
        ])
        self.assertEqual(st, 200)
        names = {a["id"]: a["name"] for a in out}
        self.assertEqual(names[produce["id"]], "Fresh")
        self.assertIn("Other", names.values())
        self.assertEqual(self.db.execute("SELECT aisle_id FROM products WHERE id=?", (pid,)).fetchone()["aisle_id"], produce["id"])
        other = next(a["id"] for a in out if a["name"] == "Other")
        self.assertEqual(self.db.execute("SELECT aisle_id FROM products WHERE id=?", (sid,)).fetchone()["aisle_id"], other)

    # --- shopping.add_missing -------------------------------------------
    def test_have_partial_missing(self):
        sc.quick_add(self.db, "2 cup flour")
        self.db.commit()
        r = self.add_missing([([{"qty": 1, "unit": "cup", "name": "flour"}], 1)])
        self.assertEqual((r["covered"], r["added"]), (["flour"], []))
        r = self.add_missing([([{"qty": 3, "unit": "cup", "name": "flour"}], 1)])
        self.assertEqual([a["content"] for a in r["added"]], ["1 cup flour"])
        r = self.add_missing([([{"qty": 1, "unit": "cup", "name": "sugar"}], 1)])
        self.assertEqual([a["content"] for a in r["added"]], ["1 cup sugar"])

    def test_sum_two_groups(self):
        sc.quick_add(self.db, "1 cup flour")
        self.db.commit()
        groups = [([{"qty": 1, "unit": "cup", "name": "flour"}], 1), ([{"qty": 2, "unit": "cup", "name": "flour"}], 1)]
        r = self.add_missing(groups)
        self.assertEqual([a["content"] for a in r["added"]], ["2 cup flour"])

    def test_sum_mixed_units(self):
        groups = [([{"qty": 1, "unit": "cup", "name": "flour"}], 1), ([{"qty": 4, "unit": "tbsp", "name": "flour"}], 1)]
        r = self.add_missing(groups)
        self.assertEqual(r["added"][0]["content"], "1.25 cup flour")

    def test_dedupe_against_open_list(self):
        self.app.backend.add_task("shop", "1 cup flour")
        r = self.add_missing([([{"qty": 2, "unit": "cup", "name": "flour"}], 1)])
        self.assertEqual((r["skipped"], r["added"]), (["flour"], []))

    def test_unknown_unit_still_added(self):
        pid = sc.create_product(self.db, "milk", "l")
        sc.purchase(self.db, pid, 1)
        self.db.commit()
        r = self.add_missing([([{"qty": 200, "unit": "g", "name": "milk"}], 1)])
        self.assertEqual(r["unknown"], ["milk"])
        self.assertEqual([a["content"] for a in r["added"]], ["200 g milk"])

    def test_qty_none(self):
        r = self.add_missing([([{"qty": None, "unit": "", "name": "salt"}], 1)])
        self.assertEqual([a["content"] for a in r["added"]], ["salt"])
        sc.quick_add(self.db, "100 g salt")
        self.db.commit()
        r = self.add_missing([([{"qty": None, "unit": "", "name": "salt"}], 1)])
        self.assertEqual((r["covered"], r["added"]), (["salt"], []))

    def test_only_missing_false_adds_everything(self):
        sc.quick_add(self.db, "2 cup flour")
        self.db.commit()
        r = self.add_missing([([{"qty": 1, "unit": "cup", "name": "flour"}], 1)], only_missing=False)
        self.assertEqual([a["content"] for a in r["added"]], ["1 cup flour"])

    # --- /api/shopping ------------------------------------------------
    def test_low_stock_add(self):
        pid = sc.create_product(self.db, "milk", "l", min_stock=2)
        sc.purchase(self.db, pid, 1)
        self.db.commit()
        st, out = self.call("POST", "/api/shopping/low")
        self.assertEqual([a["content"] for a in out["added"]], ["1 l milk"])
        st, out = self.call("POST", "/api/shopping/low")
        self.assertEqual((out["added"], out["skipped"]), ([], ["milk"]))

    def test_shopping_add_route(self):
        sc.quick_add(self.db, "1 cup flour")
        self.db.commit()
        st, out = self.call("POST", "/api/shopping/add",
                            {"groups": [{"ingredients": [{"qty": 2, "unit": "cup", "name": "flour"}]}]})
        self.assertEqual(st, 200)
        self.assertEqual([a["content"] for a in out["added"]], ["1 cup flour"])


if __name__ == "__main__":
    unittest.main()
