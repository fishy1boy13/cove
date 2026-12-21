import json, pathlib, sys, types, unittest
from datetime import date, timedelta
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from helpers import make_app, call
import app as app_pkg
from app import planner, stockcore

TODAY = date.today().isoformat()

def fake_module(name, **attrs):
    m = types.ModuleType("app." + name)
    for k, v in attrs.items(): setattr(m, k, v)
    return m

class PlannerTest(unittest.TestCase):
    def setUp(self): self.app = make_app()
    def seed(self, sql, params=()):
        db = self.app.db()
        try:
            cur = db.execute(sql, params); db.commit(); return cur.lastrowid
        finally: db.close()
    def q(self, sql, params=()):
        db = self.app.db()
        try: return db.execute(sql, params).fetchall()
        finally: db.close()

    def test_crud(self):
        st, dinner = call(self.app, "POST", "/api/plan", {"date": TODAY, "title": "Tacos", "note": "crispy"})
        self.assertEqual((st, dinner["slot"], dinner["title"], dinner["note"], dinner["done"]), (200, "dinner", "Tacos", "crispy", False))
        call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "breakfast", "title": "Toast"})
        call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "lunch", "title": "Soup"})
        st, plan = call(self.app, "GET", "/api/plan?start=%s&days=3" % TODAY)
        self.assertEqual(st, 200)
        self.assertEqual(len(plan["days"]), 3)
        self.assertEqual([m["title"] for m in plan["days"][0]["meals"]], ["Toast", "Soup", "Tacos"])
        self.assertEqual(plan["days"][1]["meals"], [])
        st, upd = call(self.app, "PUT", "/api/plan/%d" % dinner["id"], {"title": "Quesadilla", "servings": 3})
        self.assertEqual((st, upd["title"], upd["servings"]), (200, "Quesadilla", 3))
        st, out = call(self.app, "DELETE", "/api/plan/%d" % dinner["id"])
        self.assertEqual((st, out), (200, {"ok": True}))
        self.assertEqual(call(self.app, "DELETE", "/api/plan/%d" % dinner["id"])[0], 404)
        self.assertEqual(self.q("SELECT id FROM meal_plan WHERE slot='dinner'"), [])

    def test_recipe_meal(self):
        rid = self.seed("INSERT INTO recipes(title,servings,image_url,total_min) VALUES('Pasta',2,'/img/p.png',25)")
        st, meal = call(self.app, "POST", "/api/plan", {"date": TODAY, "recipe_id": rid})
        self.assertEqual(st, 200)
        self.assertEqual((meal["recipe_id"], meal["title"]), (rid, "Pasta"))
        self.assertEqual(meal["recipe"], {"id": rid, "title": "Pasta", "image_url": "/img/p.png", "total_min": 25})
        self.assertEqual(call(self.app, "POST", "/api/plan", {"date": TODAY, "recipe_id": 999})[0], 404)

    def test_validation(self):
        self.assertEqual(call(self.app, "POST", "/api/plan", {"title": "x"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/plan", {"date": "nope", "title": "x"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "brunch", "title": "x"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/plan", {"date": TODAY})[0], 400)
        self.assertEqual(call(self.app, "PUT", "/api/plan/999", {"title": "x"})[0], 404)

    def test_dinner_replace(self):
        call(self.app, "POST", "/api/plan", {"date": TODAY, "title": "Tacos"})
        st, second = call(self.app, "POST", "/api/plan", {"date": TODAY, "title": "Pizza"})
        self.assertEqual([r["id"] for r in self.q("SELECT id FROM meal_plan WHERE date=? AND slot='dinner'", (TODAY,))], [second["id"]])
        self.assertEqual(call(self.app, "DELETE", "/api/plan/%d" % second["id"])[1], {"ok": True})
        self.assertEqual(self.q("SELECT id FROM meal_plan WHERE date=?", (TODAY,)), [])

    def test_other_slots_allow_several(self):
        for t in ("A", "B"):
            call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "lunch", "title": t})
        self.assertEqual(len(self.q("SELECT id FROM meal_plan WHERE slot='lunch'")), 2)

    def test_put_changes_title_slot_and_date(self):
        st, meal = call(self.app, "POST", "/api/plan", {"date": TODAY, "title": "Soup"})
        st, out = call(self.app, "PUT", "/api/plan/%d" % meal["id"], {"title": "Stew", "slot": "lunch", "date": "2026-01-02"})
        self.assertEqual((st, out["title"], out["slot"], out["date"]), (200, "Stew", "lunch", "2026-01-02"))
        self.assertNotIn("warning", out); self.assertNotIn("task_id", out)

    def test_copy_week(self):
        call(self.app, "POST", "/api/plan", {"date": "2026-01-05", "slot": "lunch", "title": "Sandwich"})
        st, meal = call(self.app, "POST", "/api/plan", {"date": "2026-01-06", "title": "Tacos"})
        self.seed("UPDATE meal_plan SET done=1 WHERE id=?", (meal["id"],))
        call(self.app, "POST", "/api/plan", {"date": "2026-01-13", "title": "Old dinner"})
        st, res = call(self.app, "POST", "/api/plan/copy-week", {"from": "2026-01-05", "to": "2026-01-12"})
        self.assertEqual((st, res["copied"]), (200, 2))
        rows = self.q("SELECT date,slot,title,done FROM meal_plan WHERE date>='2026-01-12' ORDER BY date,id")
        self.assertEqual([(r["date"], r["slot"], r["title"], r["done"]) for r in rows],
                         [("2026-01-12", "lunch", "Sandwich", 0), ("2026-01-13", "dinner", "Tacos", 0)])  # copy replaced the old dinner, done flag not copied
        self.assertEqual(call(self.app, "POST", "/api/plan/copy-week", {"from": "2026-01-05", "to": "2026-01-05"})[1], {"copied": 0})

    def test_sync_route_is_gone(self):
        self.assertEqual(call(self.app, "POST", "/api/plan/sync")[0], 404)

    def test_suggest_ordering(self):
        db = self.app.db()
        try:
            rice = stockcore.create_product(db, "rice", "g"); stockcore.purchase(db, rice, 1000)
            spin = stockcore.create_product(db, "spinach", "g")
            stockcore.purchase(db, spin, 100, best_before=(date.today() + timedelta(days=2)).isoformat())
            db.commit()
        finally: db.close()
        def recipe(title, *ings):
            return self.seed("INSERT INTO recipes(title,ingredients) VALUES(?,?)", (title, json.dumps(list(ings))))
        recipe("Rice bowl", {"qty": 100, "unit": "g", "name": "rice"}, {"qty": 50, "unit": "g", "name": "spinach"})
        recipe("Plain rice", {"qty": 100, "unit": "g", "name": "rice"})
        recipe("Two missing", {"qty": 1, "unit": "", "name": "dragon fruit"}, {"qty": 1, "unit": "", "name": "moon cheese"})
        recipe("Toast", {"qty": 2, "unit": "", "name": "bread"})
        old_spin = recipe("Old spinach", {"qty": 10, "unit": "g", "name": "spinach"})
        done_dinner = recipe("Done dinner", {"qty": 10, "unit": "g", "name": "rice"})
        self.seed("INSERT INTO stock_log(product_id,action,qty,ref) VALUES(?,?,?,?)", (spin, "consume", 1, "recipe:%d" % old_spin))
        self.seed("INSERT INTO meal_plan(date,slot,title,done,recipe_id) VALUES(?,?,?,?,?)", (TODAY, "dinner", "Done dinner", 1, done_dinner))
        st, out = call(self.app, "GET", "/api/plan/suggest?limit=10")
        self.assertEqual(st, 200)
        self.assertEqual([x["recipe"]["title"] for x in out], ["Rice bowl", "Plain rice", "Toast", "Old spinach", "Done dinner"])
        self.assertEqual((out[0]["score"], out[0]["reason"]), (5, "uses spinach (expires in 2 days)"))
        self.assertEqual((out[0]["recipe"]["have"], out[0]["recipe"]["total"]), (2, 2))
        st, out = call(self.app, "GET", "/api/plan/suggest?limit=2")
        self.assertEqual([x["recipe"]["title"] for x in out], ["Rice bowl", "Plain rice"])

    def test_shop_groups_passed(self):
        rid = self.seed("INSERT INTO recipes(title,servings,ingredients) VALUES('Pasta',4,?)",
                       (json.dumps([{"qty": 200, "unit": "g", "name": "flour"}]),))
        call(self.app, "POST", "/api/plan", {"date": TODAY, "recipe_id": rid, "servings": 8})
        call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "lunch", "recipe_id": rid})
        seen = {}
        def fake_add_missing(db, backend, groups, only_missing=True, source=""):
            seen.update(groups=groups, only_missing=only_missing, source=source)
            return {"added": [], "covered": [], "skipped": [], "unknown": []}
        fake = fake_module("shopping", add_missing=fake_add_missing)
        with mock.patch.dict(sys.modules, {"app.shopping": fake}), mock.patch.object(app_pkg, "shopping", fake, create=True):
            st, out = call(self.app, "POST", "/api/plan/shop", {"start": TODAY, "days": 1, "only_missing": False})
        self.assertEqual(st, 200)
        self.assertEqual([g[1] for g in seen["groups"]], [2.0, 1.0])
        self.assertEqual(seen["groups"][0][0], [{"qty": 200, "unit": "g", "name": "flour"}])
        self.assertEqual((seen["only_missing"], seen["source"]), (False, "plan"))

    def test_done_cooks_recipe(self):
        rid = self.seed("INSERT INTO recipes(title) VALUES('Pasta')")
        st, meal = call(self.app, "POST", "/api/plan", {"date": TODAY, "recipe_id": rid, "servings": 2})
        seen = {}
        def fake_cook(db, recipe_id, servings=None, ref=""):
            seen.update(recipe_id=recipe_id, servings=servings, ref=ref)
            return {"used": [{"name": "pasta"}], "short": [], "unknown": []}
        fake = fake_module("recipes", cook=fake_cook, get=lambda db, i: None)
        with mock.patch.dict(sys.modules, {"app.recipes": fake}), mock.patch.object(app_pkg, "recipes", fake, create=True):
            st, res = call(self.app, "POST", "/api/plan/%d/done" % meal["id"])
        self.assertEqual(st, 200)
        self.assertEqual(seen, {"recipe_id": rid, "servings": 2, "ref": "plan:%d" % meal["id"]})
        self.assertEqual(res["used"], [{"name": "pasta"}])
        self.assertEqual(self.q("SELECT done FROM meal_plan WHERE id=?", (meal["id"],))[0]["done"], 1)
        st, free = call(self.app, "POST", "/api/plan", {"date": TODAY, "slot": "lunch", "title": "Leftovers"})
        self.assertEqual(call(self.app, "POST", "/api/plan/%d/done" % free["id"]), (200, {}))

class IntegrationTest(unittest.TestCase):
    def test_shop_and_cook_with_real_modules(self):
        try:
            import app.shopping, app.recipes  # noqa: F401
        except Exception:
            self.skipTest("shopping/recipes lanes not ready")
        app = make_app()
        db = app.db()
        try:
            eggs = stockcore.create_product(db, "eggs", "piece")
            stockcore.purchase(db, eggs, 6)
            db.execute("INSERT INTO recipes(title,servings,ingredients) VALUES('Omelette',2,?)",
                       (json.dumps([{"qty": 2, "unit": "piece", "name": "eggs"},
                                    {"qty": 1, "unit": "piece", "name": "zzz unicorn tears"}]),))
            db.commit()
            rid = db.execute("SELECT id FROM recipes WHERE title='Omelette'").fetchone()["id"]
        finally: db.close()
        st, meal = call(app, "POST", "/api/plan", {"date": TODAY, "recipe_id": rid})
        self.assertEqual(st, 200)
        st, shop = call(app, "POST", "/api/plan/shop", {"start": TODAY})
        self.assertEqual(st, 200)
        self.assertTrue(any("unicorn" in (a.get("content") or "") for a in shop.get("added", [])), shop)
        st, cook = call(app, "POST", "/api/plan/%d/done" % meal["id"])
        self.assertEqual(st, 200)
        db = app.db()
        try: left = stockcore.total_qty(db, eggs)
        finally: db.close()
        self.assertLess(left, 6)

if __name__ == "__main__": unittest.main()
