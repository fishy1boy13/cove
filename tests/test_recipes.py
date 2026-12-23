"""Tests for the recipes lane: parsers on the fixtures, scraper safety, CRUD, check/cook, rate/favorite, shop, import."""
import sys, pathlib, types, unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import helpers
from app import recipes, scraper, stockcore

FIX = HERE / "fixtures"
def fixture(name): return (FIX / name).read_text()

# ---------------------------------------------------------------- parsers

class ParserTest(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(scraper.parse_duration("PT1H15M"), 75)
        self.assertEqual(scraper.parse_duration("PT30M"), 30)
        self.assertEqual(scraper.parse_duration("P1DT2H"), 1560)
        self.assertEqual(scraper.parse_duration("45 min"), 45)
        self.assertEqual(scraper.parse_duration("1 hour 15 minutes"), 75)
        self.assertIsNone(scraper.parse_duration(""))
        self.assertIsNone(scraper.parse_duration(None))

    def test_yield(self):
        self.assertEqual(scraper.parse_yield("4 servings"), 4)
        self.assertEqual(scraper.parse_yield(6), 6)
        self.assertEqual(scraper.parse_yield(["8 servings"]), 8)
        self.assertEqual(scraper.parse_yield("Serves 2-4"), 2)
        self.assertIsNone(scraper.parse_yield(""))

    def test_jsonld(self):
        rec = scraper.parse_html(fixture("recipe_jsonld.html"), "https://example.com/banana-bread")
        self.assertEqual(rec["title"], "Best Banana Bread")
        self.assertEqual(rec["servings"], 8)
        self.assertEqual((rec["prep_min"], rec["cook_min"], rec["total_min"]), (15, 60, 75))
        self.assertEqual(rec["image_url"], "https://example.com/img/banana-bread.jpg")
        self.assertEqual(rec["tags"], ["bread", "banana", "baking"])
        self.assertEqual(rec["categories"], ["Baking"])
        self.assertEqual(len(rec["ingredients"]), 3)
        self.assertEqual(rec["ingredients"][0]["qty"], 3)
        self.assertEqual(rec["ingredients"][1]["unit"], "cup")
        self.assertEqual(rec["ingredients"][1]["qty"], 1.5)
        self.assertEqual(rec["ingredients"][2]["note"], "softened")
        self.assertEqual(rec["steps"], ["Mash the bananas.", "Mix and bake for 60 minutes."])
        self.assertEqual(rec["nutrition"]["calories"], "220 kcal")
        self.assertEqual(rec["source_url"], "https://example.com/banana-bread")

    def test_graph(self):
        rec = scraper.parse_html(fixture("recipe_graph.html"), "https://example.com/pasta")
        self.assertEqual(rec["title"], "Weeknight Pasta")
        self.assertEqual(rec["servings"], 4)
        self.assertEqual(rec["total_min"], 30)  # no totalTime: prep + cook
        self.assertEqual(rec["image_url"], "https://example.com/img/pasta.png")
        self.assertEqual(rec["categories"], ["Dinner", "Italian"])
        self.assertEqual(rec["tags"], ["pasta", "quick"])
        self.assertEqual(len(rec["ingredients"]), 3)
        self.assertEqual(rec["steps"], ["Pasta", "Boil the pasta.", "Fry the garlic.", "Combine and serve."])

    def test_microdata(self):
        rec = scraper.parse_html(fixture("recipe_microdata.html"), "https://example.com/recipes/soup")
        self.assertEqual(rec["title"], "Tomato Soup")
        self.assertEqual(rec["servings"], 4)
        self.assertEqual(rec["total_min"], 45)
        self.assertEqual(rec["image_url"], "https://example.com/img/soup.jpg")
        self.assertEqual([i["name"] for i in rec["ingredients"]], ["tomatoes", "broth"])
        self.assertEqual(rec["steps"], ["Chop the tomatoes.", "Simmer for 30 minutes."])

    def test_plain(self):
        rec = scraper.parse_html(fixture("recipe_plain.html"), "https://example.com/garlic-bread")
        self.assertEqual(rec["title"], "Garlic Bread")
        self.assertEqual(rec["servings"], 2)
        self.assertEqual(len(rec["ingredients"]), 3)
        self.assertEqual(rec["steps"], ["Slice the bread.", "Mix butter and garlic, spread it on.", "Bake at 200C for 10 minutes."])

    def test_parse_text(self):
        text = """Chocolate Cake
Serves 8
Prep time: 15 min
Cook time: 30 min

Ingredients
- 2 cups flour
- 1 cup sugar
- 3 eggs

Instructions
1. Mix everything.
2. Bake for 30 minutes.
"""
        rec = scraper.parse_text(text)
        self.assertEqual(rec["title"], "Chocolate Cake")
        self.assertEqual(rec["servings"], 8)
        self.assertEqual((rec["prep_min"], rec["cook_min"], rec["total_min"]), (15, 30, 45))
        self.assertEqual(len(rec["ingredients"]), 3)
        self.assertEqual(rec["ingredients"][0]["unit"], "cup")
        self.assertEqual(rec["steps"], ["Mix everything.", "Bake for 30 minutes."])

# ---------------------------------------------------------------- scraper safety

class _Resp:
    """Tiny stand-in for the http response used by fetch/image tests (no network)."""
    def __init__(self, data):
        self.data = data
        self.headers = {"Content-Type": "text/html; charset=utf-8"}
    def read(self, n=-1): return self.data if n < 0 else self.data[:n]
    def __enter__(self): return self
    def __exit__(self, *a): return False

class SafetyTest(unittest.TestCase):
    def test_bad_scheme(self):
        for u in ("ftp://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "", "example.com/x"):
            with self.assertRaises(ValueError): scraper.check_url(u)

    def test_private_hosts(self):
        for u in ("http://127.0.0.1/x", "http://10.0.0.5/", "http://192.168.1.2/", "http://169.254.169.254/latest",
                  "http://[::1]/", "http://0.0.0.0/"):
            with self.assertRaises(ValueError): scraper.check_url(u)

    def test_public_host(self):
        addrs = [(2, 1, 6, "", ("93.184.216.34", 80))]
        with mock.patch("socket.getaddrinfo", return_value=addrs):
            u = scraper.check_url("https://example.com/recipe")
        self.assertEqual(u.hostname, "example.com")

    def test_fetch_rejects_before_network(self):
        with self.assertRaises(ValueError): scraper.fetch_url("ftp://example.com/x")

    def test_redirect_recheck(self):
        with self.assertRaises(ValueError):
            scraper._SafeRedirect().redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/secret")

    def test_page_size_cap(self):
        with mock.patch.object(scraper, "_open", return_value=_Resp(b"x" * (scraper.MAX_PAGE + 1))):
            with self.assertRaises(ValueError): scraper.fetch_url("http://example.com/")

    def test_image_download(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="fridgeimg-")
        addrs = [(2, 1, 6, "", ("93.184.216.34", 80))]
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
        with mock.patch("socket.getaddrinfo", return_value=addrs), mock.patch.object(scraper, "_open", return_value=_Resp(png)):
            url = scraper.download_image("http://example.com/x.png", d, 7)
        self.assertTrue(url.startswith("/img/"))
        self.assertTrue((pathlib.Path(d) / "images" / url[5:]).is_file())
        with mock.patch("socket.getaddrinfo", return_value=addrs), mock.patch.object(scraper, "_open", return_value=_Resp(b"GIF89a not allowed")):
            self.assertIsNone(scraper.download_image("http://example.com/x.gif", d, 8))

# ---------------------------------------------------------------- API

class ApiTest(unittest.TestCase):
    def setUp(self): self.app = helpers.make_app()

    def call(self, method, path, body=None): return helpers.call(self.app, method, path, body)

    def make(self, body):
        status, rec = self.call("POST", "/api/recipes", body)
        self.assertEqual(status, 200, rec)
        return rec

    def stock(self, name, unit, qty):
        db = self.app.db()
        pid = stockcore.create_product(db, name, unit)
        stockcore.purchase(db, pid, qty)
        db.commit(); db.close()
        return pid

    def test_crud(self):
        rec = self.make({"title": "Pancakes", "servings": 2, "prep_min": 5, "cook_min": 10,
                         "ingredients": ["2 cups flour", "1 egg"], "steps": ["Mix", "Cook"],
                         "tags": ["breakfast", "quick"], "categories": ["Brunch"]})
        self.assertEqual(rec["total_min"], 15)
        self.assertEqual(rec["servings"], 2)
        self.assertEqual(rec["ingredients"][0]["raw"], "2 cups flour")
        self.assertEqual(rec["ingredients"][0]["unit"], "cup")
        self.assertFalse(rec["favorite"])
        self.assertEqual(rec["steps"], ["Mix", "Cook"])
        rid = rec["id"]
        status, got = self.call("GET", "/api/recipes/%d" % rid)
        self.assertEqual((status, got["title"]), (200, "Pancakes"))
        status, upd = self.call("PUT", "/api/recipes/%d" % rid,
                               {"title": "Better Pancakes", "ingredients": [{"name": "milk", "qty": 1, "unit": "cup"}]})
        self.assertEqual((status, upd["title"]), (200, "Better Pancakes"))
        self.assertEqual(upd["ingredients"][0]["raw"], "1 cup milk")
        status, upd = self.call("PUT", "/api/recipes/%d" % rid, {"prep_min": 20})
        self.assertEqual(upd["total_min"], 30)  # recomputed from prep + cook
        status, dele = self.call("DELETE", "/api/recipes/%d" % rid)
        self.assertEqual(dele, {"ok": True})
        status, _ = self.call("GET", "/api/recipes/%d" % rid)
        self.assertEqual(status, 404)

    def test_missing_title(self):
        status, res = self.call("POST", "/api/recipes", {"servings": 2})
        self.assertEqual(status, 400)
        self.assertIn("error", res)

    def test_list_filters_and_sort(self):
        self.make({"title": "Apple Cake", "tags": ["dessert"], "rating": 4, "total_min": 50, "ingredients": ["1 apple"]})
        self.make({"title": "Bread", "tags": ["baking"], "rating": 2, "total_min": 20})
        self.make({"title": "Chili", "tags": ["dinner"], "favorite": True, "total_min": 90})
        status, rows = self.call("GET", "/api/recipes")
        self.assertEqual([r["title"] for r in rows], ["Apple Cake", "Bread", "Chili"])
        status, rows = self.call("GET", "/api/recipes?sort=time")
        self.assertEqual([r["title"] for r in rows], ["Bread", "Apple Cake", "Chili"])
        status, rows = self.call("GET", "/api/recipes?sort=rating")
        self.assertEqual([r["title"] for r in rows], ["Apple Cake", "Bread", "Chili"])
        status, rows = self.call("GET", "/api/recipes?tag=baking")
        self.assertEqual([r["title"] for r in rows], ["Bread"])
        status, rows = self.call("GET", "/api/recipes?favorite=1")
        self.assertEqual([r["title"] for r in rows], ["Chili"])
        status, rows = self.call("GET", "/api/recipes?q=apple")
        self.assertEqual([r["title"] for r in rows], ["Apple Cake"])
        status, rows = self.call("GET", "/api/recipes?sort=recent")
        self.assertEqual([r["title"] for r in rows], ["Chili", "Bread", "Apple Cake"])

    def test_can_make_and_coverage(self):
        self.stock("flour", "cup", 5)
        self.make({"title": "Can", "ingredients": ["2 cups flour"]})
        self.make({"title": "Cannot", "ingredients": ["2 cups flour", "1 egg"]})
        status, rows = self.call("GET", "/api/recipes?can_make=1")
        self.assertEqual([r["title"] for r in rows], ["Can"])
        status, rows = self.call("GET", "/api/recipes?q=Can")
        by = {r["title"]: r for r in rows}
        self.assertEqual((by["Can"]["have"], by["Can"]["total"]), (1, 1))
        self.assertEqual((by["Cannot"]["have"], by["Cannot"]["total"]), (1, 2))

    def test_check(self):
        self.stock("flour", "cup", 3)
        self.stock("milk", "cup", 1)
        rec = self.make({"title": "X", "servings": 2, "ingredients": ["2 cups flour", "2 cups milk", "1 cup sugar"]})
        status, res = self.call("GET", "/api/recipes/%d/check" % rec["id"])
        self.assertEqual(status, 200)
        self.assertEqual((res["servings"], res["factor"], res["have"], res["total"]), (2, 1.0, 1, 3))
        by = {i["name"]: i for i in res["ingredients"]}
        self.assertEqual(by["flour"]["status"], "have")
        self.assertEqual(by["milk"]["status"], "partial")
        self.assertAlmostEqual(by["milk"]["missing_qty"], 1.0)
        self.assertEqual(by["sugar"]["status"], "missing")
        self.assertEqual(by["flour"]["raw"], "2 cups flour")
        status, res = self.call("GET", "/api/recipes/%d/check?servings=4" % rec["id"])
        self.assertEqual(res["factor"], 2.0)
        none = self.make({"title": "No servings", "servings": 0, "ingredients": ["2 cups flour"]})
        status, res = self.call("GET", "/api/recipes/%d/check?servings=8" % none["id"])
        self.assertEqual(res["factor"], 2.0)   # counts as 4 servings, the same default the page uses
        self.assertEqual(res["have"], 0)
        self.assertEqual({i["name"]: i["status"] for i in res["ingredients"]}["flour"], "partial")

    def test_cook(self):
        self.stock("eggs", "", 6)
        self.stock("butter", "g", 100)
        rec = self.make({"title": "Omelette", "ingredients": ["2 eggs", "5 eggs", "1 cup butter"]})
        db = self.app.db()
        db.execute("INSERT INTO meal_plan(date,slot,recipe_id,title) VALUES('2026-12-20','dinner',?,'Omelette')", (rec["id"],))
        mid = db.execute("SELECT max(id) FROM meal_plan").fetchone()[0]
        db.commit(); db.close()
        status, res = self.call("POST", "/api/recipes/%d/cook" % rec["id"], {"meal_plan_id": mid})
        self.assertEqual(status, 200)
        self.assertEqual(res["used"], ["eggs"])
        self.assertEqual(res["short"], ["eggs"])
        self.assertEqual(res["unknown"], ["butter"])
        db = self.app.db()
        try:
            self.assertEqual(stockcore.total_qty(db, stockcore.find_product(db, "eggs")["id"]), 0)
            self.assertEqual(db.execute("SELECT done FROM meal_plan WHERE id=?", (mid,)).fetchone()[0], 1)
        finally:
            db.close()

    def test_rate_favorite(self):
        rec = self.make({"title": "R"})
        status, r = self.call("POST", "/api/recipes/%d/rate" % rec["id"], {"rating": 9})
        self.assertEqual(r["rating"], 5)
        status, r = self.call("POST", "/api/recipes/%d/rate" % rec["id"], {"rating": -2})
        self.assertEqual(r["rating"], 0)
        status, r = self.call("POST", "/api/recipes/%d/favorite" % rec["id"], {"favorite": True})
        self.assertTrue(r["favorite"])
        status, r = self.call("POST", "/api/recipes/%d/favorite" % rec["id"], {"favorite": False})
        self.assertFalse(r["favorite"])

    def test_shop(self):
        rec = self.make({"title": "Soup", "servings": 2, "ingredients": ["2 cups broth"]})
        calls = {}
        fake = types.ModuleType("app.shopping")
        def add_missing(db, backend, groups, only_missing=True, source=""):
            calls.update(groups=groups, only_missing=only_missing, source=source)
            return {"added": [], "covered": [], "skipped": [], "unknown": []}
        fake.add_missing = add_missing
        import app as app_pkg
        with mock.patch.dict(sys.modules, {"app.shopping": fake}), \
             mock.patch.object(app_pkg, "shopping", fake, create=True):
            status, res = self.call("POST", "/api/recipes/%d/shop" % rec["id"], {"servings": 4, "only_missing": False})
        self.assertEqual(status, 200)
        self.assertEqual(res, {"added": [], "covered": [], "skipped": [], "unknown": []})
        self.assertEqual(calls["source"], "Soup")
        self.assertFalse(calls["only_missing"])
        items, factor = calls["groups"][0]
        self.assertEqual(factor, 2.0)
        self.assertEqual(items[0]["name"], "broth")

    def test_saving_never_keeps_a_hotlink(self):
        from app import images
        ok = lambda url, data_dir, subdir, name, referer=None: {"url": "/img/%s/%s.jpg" % (subdir, name), "thumb": ""}
        with mock.patch.object(images, "download_and_store", side_effect=ok):
            st, r = self.call("POST", "/api/recipes", {"title": "Soup", "image_url": "https://example.com/soup.jpg"})
            self.assertEqual((st, r["image_url"]), (200, "/img/recipes/%d.jpg" % r["id"]))
            st, r2 = self.call("PUT", "/api/recipes/%d" % r["id"], {"image_url": "https://example.com/other.jpg"})
            self.assertEqual(r2["image_url"], "/img/recipes/%d.jpg" % r["id"])
            st, r3 = self.call("PUT", "/api/recipes/%d" % r["id"], {"image_url": "javascript:alert(1)"}); self.assertEqual(r3["image_url"], "")
            st, r4 = self.call("PUT", "/api/recipes/%d" % r["id"], {"image_url": "/img/recipes/keep.jpg"}); self.assertEqual(r4["image_url"], "/img/recipes/keep.jpg")
        with mock.patch.object(images, "download_and_store", return_value=None):   # download fails: the hotlink is dropped, not stored
            st, r5 = self.call("POST", "/api/recipes", {"title": "Stew", "image_url": "https://example.com/stew.jpg"})
            self.assertEqual(r5["image_url"], "")

    def test_import(self):
        page = fixture("recipe_jsonld.html")
        from app import images
        fake = lambda url, data_dir, subdir, name, referer=None: {"url": "/img/%s/%s.jpg" % (subdir, name), "thumb": "/img/%s/%s.t.jpg" % (subdir, name)}
        with mock.patch.object(scraper, "fetch_url", return_value=page), \
             mock.patch.object(images, "download_and_store", side_effect=fake), \
             mock.patch.object(images, "commons_image", return_value=None):
            status, draft = self.call("POST", "/api/recipes/import", {"url": "https://example.com/banana-bread"})
            self.assertEqual(status, 200, draft)
            self.assertEqual(draft["title"], "Best Banana Bread")
            self.assertTrue(draft["image_url"].startswith("/img/recipes/"), draft["image_url"])   # a local copy, never the page's own URL
            self.assertNotIn("id", draft)
            status, saved = self.call("POST", "/api/recipes/import", {"url": "https://example.com/banana-bread", "save": True})
        self.assertEqual(status, 200, saved)
        self.assertIn("id", saved)
        self.assertEqual(saved["source_url"], "https://example.com/banana-bread")
        self.assertEqual(saved["image_url"], "/img/recipes/%d.jpg" % saved["id"])
        self.assertEqual(saved["servings"], 8)

    def test_import_rejects_unsafe(self):
        with mock.patch.object(scraper, "fetch_url", side_effect=ValueError("only http(s) urls are allowed")):
            status, res = self.call("POST", "/api/recipes/import", {"url": "ftp://x"})
        self.assertEqual(status, 400)
        self.assertIn("error", res)

    def test_import_text(self):
        text = "Chocolate Cake\nServes 8\n\nIngredients\n- 2 cups flour\n- 3 eggs\n\nInstructions\n1. Mix.\n2. Bake."
        status, draft = self.call("POST", "/api/recipes/import-text", {"text": text})
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft["title"], "Chocolate Cake")
        self.assertEqual(draft["servings"], 8)
        self.assertEqual(len(draft["ingredients"]), 2)
        status, saved = self.call("POST", "/api/recipes/import-text", {"text": text, "save": True})
        self.assertEqual(status, 200, saved)
        self.assertIn("id", saved)

    def test_tags(self):
        self.make({"title": "A", "tags": ["dinner", "quick"], "categories": ["Main"]})
        self.make({"title": "B", "tags": ["dinner"], "categories": ["Main", "Dessert"]})
        status, t = self.call("GET", "/api/recipes/tags")
        self.assertEqual({x["name"]: x["count"] for x in t["tags"]}, {"dinner": 2, "quick": 1})
        self.assertEqual({x["name"]: x["count"] for x in t["categories"]}, {"Main": 2, "Dessert": 1})

    def test_export_bulk(self):
        self.make({"title": "A", "source_url": "http://x", "ingredients": ["1 egg"], "tags": ["t"]})
        self.make({"title": "B", "ingredients": ["2 eggs"]})
        status, dump = self.call("GET", "/api/recipes/export")
        self.assertEqual(len(dump["recipes"]), 2)
        app2 = helpers.make_app()
        status, res = helpers.call(app2, "POST", "/api/recipes/bulk-import", dump)
        self.assertEqual((status, res), (200, {"added": 2, "skipped": 0}))
        status, res = helpers.call(app2, "POST", "/api/recipes/bulk-import", dump)
        self.assertEqual(res, {"added": 0, "skipped": 2})

    def test_helpers(self):
        self.stock("eggs", "", 3)
        rec = self.make({"title": "H", "ingredients": ["1 egg"]})
        db = self.app.db()
        try:
            self.assertEqual(recipes.get(db, rec["id"])["title"], "H")
            self.assertIsNone(recipes.get(db, 999))
            res = recipes.cook(db, rec["id"])
            self.assertEqual(res, {"used": ["eggs"], "short": [], "unknown": []})
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
