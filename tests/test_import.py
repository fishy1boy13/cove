"""Tests for the import lane: every parser path on fixtures, category normalization and inference,
photo choice order and saving (images monkeypatched), MediaWiki API reading with cmcontinue pagination,
bulk import jobs, dedupe on source_url, reimport that never overwrites edits, private hosts rejected."""
import json, pathlib, sys, time, unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import helpers
from app import images, mediawiki, recipes, scraper

FIX = HERE / "fixtures"
def fixture(name): return (FIX / name).read_text()

WIKI_API = "https://en.wikibooks.org/api.php"
WIKI_URL = "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread"

# ---------------------------------------------------------------- parsers

class SchemaExtrasTest(unittest.TestCase):
    def test_full_jsonld(self):
        rec = scraper.parse_html(fixture("recipe_full.html"), "https://example.com/lemon-chicken")
        self.assertEqual(rec["title"], "Lemon Garlic Chicken")
        self.assertEqual(rec["author"], "Jane Cook")
        self.assertEqual(rec["cuisine"], "Mediterranean")
        self.assertEqual(rec["yield_text"], "4 servings")
        self.assertEqual(rec["diet"], ["Vegetarian"])
        self.assertEqual(rec["rating"], 4.5)
        self.assertEqual(rec["categories"], ["Dinner", "Mediterranean"])
        self.assertEqual(rec["tags"], ["chicken", "garlic", "lemon"])
        self.assertEqual((rec["prep_min"], rec["cook_min"], rec["total_min"]), (10, 20, 30))
        self.assertEqual(rec["nutrition"]["calories"], "300 kcal")
        self.assertEqual(rec["source_url"], "https://example.com/lemon-chicken")
        self.assertEqual(rec["method"], "jsonld")
        self.assertIn("warnings", rec)
        self.assertFalse(rec["photo"])

    def test_jsonld_graph_still_read(self):
        rec = scraper.parse_html(fixture("recipe_graph.html"), "https://example.com/pasta")
        self.assertEqual((rec["title"], rec["servings"], rec["total_min"]), ("Weeknight Pasta", 4, 30))

    def test_microdata_still_read(self):
        rec = scraper.parse_html(fixture("recipe_microdata.html"), "https://example.com/soup")
        self.assertEqual(rec["title"], "Tomato Soup")
        self.assertEqual(rec["total_min"], 45)

    def test_text_still_read(self):
        text = "Chocolate Cake\nServes 8\n\nIngredients\n- 2 cups flour\n- 3 eggs\n\nInstructions\n1. Mix.\n2. Bake."
        rec = scraper.parse_text(text)
        self.assertEqual(rec["title"], "Chocolate Cake")
        self.assertEqual(rec["servings"], 8)
        self.assertEqual(len(rec["ingredients"]), 2)

    def test_image_order(self):
        cands = scraper.image_candidates(fixture("recipe_full.html"), "https://example.com/lemon-chicken",
                                         ["https://example.com/img/chicken-big.jpg", "https://example.com/img/chicken-small.jpg"])
        self.assertEqual([c[0] for c in cands][:5], ["jsonld", "jsonld", "og", "twitter", "article"])
        self.assertEqual(cands[0][1], "https://example.com/img/chicken-big.jpg")
        self.assertIn("https://example.com/img/article.jpg", [c[1] for c in cands])

    def test_private_host_rejected(self):
        for url in ("http://127.0.0.1/x", "http://10.0.0.5/", "http://[::1]/"):
            with self.assertRaises(ValueError):
                scraper.check_url(url)

    def test_metadata_hints(self):
        rec = scraper.parse_html(fixture("recipe_hints.html"), "https://example.com/apple-pie")
        self.assertEqual(rec["title"], "Grandma's Apple Pie")
        self.assertEqual(rec["description"], "A simple apple pie.")
        self.assertEqual(rec["source_name"], "Example Kitchen")
        self.assertEqual(rec["categories"], ["Baking", "Apple", "Dessert"])
        self.assertEqual(rec["servings"], 6)
        self.assertEqual(len(rec["ingredients"]), 3)
        self.assertEqual(rec["steps"], ["Peel and slice the apples.", "Bake for 45 minutes."])
        self.assertEqual(rec["method"], "text")


class CategoriesTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(scraper.normalize_categories(["main course", "Dinner", "sweets", "DESSERT", "main dish", "  "]),
                         ["Dinner", "Dessert"])
        self.assertEqual(scraper.normalize_categories(["under 30 minutes"]), ["Under 30 minutes"])
        self.assertEqual(scraper.normalize_categories("italian, Italian; mexican"), ["Italian", "Mexican"])

    def test_infer_categories(self):
        cases = [
            ({"title": "Chocolate Cake", "ingredients": [{"name": "flour"}], "total_min": 60}, ["Dessert"]),
            ({"title": "Banana Pancakes", "ingredients": [{"name": "banana"}]}, ["Breakfast"]),
            ({"title": "Chicken Curry", "ingredients": [{"name": "curry powder"}, {"name": "garam masala"}, {"name": "rice"}],
              "total_min": 40}, ["Dinner", "Indian"]),
            ({"title": "Quick Tomato Soup", "ingredients": [{"name": "tomatoes"}], "total_min": 20}, ["Soup", "Under 30 minutes"]),
            ({"title": "Garden Salad", "ingredients": [{"name": "lettuce"}]}, ["Salad"]),
            ({"title": "Banana Bread", "ingredients": [{"name": "bananas"}]}, ["Bread"]),
        ]
        for rec, want in cases:
            self.assertEqual(scraper.infer_categories(rec), want, rec)

    def test_infer_diet(self):
        self.assertEqual(scraper.infer_diet({"ingredients": [{"name": "lettuce"}, {"name": "tomatoes"}]}),
                         ["Vegetarian", "Vegan"])
        self.assertEqual(scraper.infer_diet({"ingredients": [{"name": "eggs"}, {"name": "butter"}]}), ["Vegetarian"])
        self.assertEqual(scraper.infer_diet({"ingredients": [{"name": "chicken thighs"}]}), [])


class PluginTest(unittest.TestCase):
    def test_wprm(self):
        rec = scraper.parse_html(fixture("recipe_wprm.html"), "https://example.com/pasta")
        self.assertEqual(rec["method"], "plugin")
        self.assertEqual(rec["title"], "Creamy Tomato Pasta")
        self.assertEqual([i["name"] for i in rec["ingredients"]], ["pasta", "tomatoes"])
        self.assertEqual(rec["steps"], ["Boil the pasta.", "Simmer the sauce and combine."])
        self.assertEqual(rec["servings"], 4)
        self.assertEqual(rec["total_min"], 30)
        self.assertEqual(rec["categories"], ["Dinner", "Italian"])
        self.assertEqual(rec["cuisine"], "Italian")

    def test_tasty(self):
        rec = scraper.parse_html(fixture("recipe_tasty.html"), "https://example.com/cookies")
        self.assertEqual(rec["method"], "plugin")
        self.assertEqual(rec["title"], "Chocolate Chip Cookies")
        self.assertEqual(rec["servings"], 24)
        self.assertEqual(rec["total_min"], 25)
        self.assertEqual(rec["categories"], ["Dessert"])
        self.assertEqual(len(rec["ingredients"]), 2)

    def test_recipe_microformat(self):
        html = """<div class="hrecipe"><h1 class="recipe-title">Simple Jam</h1>
          <ul class="recipe-ingredients"><li>2 cups berries</li><li>1 cup sugar</li></ul>
          <ol class="recipe-instructions"><li>Mash.</li><li>Cook slowly.</li></ol></div>"""
        rec = scraper.parse_html(html, "https://example.com/jam")
        self.assertEqual(rec["method"], "plugin")
        self.assertEqual(rec["title"], "Simple Jam")
        self.assertEqual([i["name"] for i in rec["ingredients"]], ["berries", "sugar"])
        self.assertEqual(rec["steps"], ["Mash.", "Cook slowly."])


# ---------------------------------------------------------------- MediaWiki

class MediaWikiTest(unittest.TestCase):
    def test_is_wiki_url(self):
        self.assertTrue(mediawiki.is_wiki_url(WIKI_URL))
        self.assertFalse(mediawiki.is_wiki_url("https://example.com/recipe"))

    def test_page_url(self):
        self.assertEqual(mediawiki.page_url(WIKI_API, "Cookbook:Banana Bread"),
                         "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread")

    def test_detect_tries_both_api_paths(self):
        calls = []
        def fake_get(api, params):
            calls.append(api)
            if api == "https://en.wikibooks.org/api.php": return {"query": {}}   # not an API here
            return {"query": {"general": {"sitename": "Wikibooks"}}}
        with mock.patch.object(mediawiki, "mw_get", side_effect=fake_get):
            api, title = mediawiki.detect(WIKI_URL)
        self.assertEqual(api, "https://en.wikibooks.org/w/api.php")
        self.assertEqual(title, "Cookbook:Banana_Bread")
        self.assertEqual(calls, ["https://en.wikibooks.org/api.php", "https://en.wikibooks.org/w/api.php"])

    def test_category_titles_follows_cmcontinue(self):
        pages = [
            {"query": {"categorymembers": [{"title": "Cookbook:Banana Bread"}, {"title": "Cookbook:Recipes"}]},
             "continue": {"cmcontinue": "page2"}},
            {"query": {"categorymembers": [{"title": "Cookbook:Chocolate Cake"}]}},
        ]
        with mock.patch.object(mediawiki, "mw_get", side_effect=pages) as get:
            titles = mediawiki.category_titles(WIKI_API, "Category:Recipes", 25)
        self.assertEqual(titles, ["Cookbook:Banana Bread", "Cookbook:Chocolate Cake"])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[1][0][1]["cmcontinue"], "page2")

    def test_category_titles_limit(self):
        pages = [{"query": {"categorymembers": [{"title": "Cookbook:A"}, {"title": "Cookbook:B"}]}}]
        with mock.patch.object(mediawiki, "mw_get", return_value=pages[0]):
            self.assertEqual(mediawiki.category_titles(WIKI_API, "Category:Recipes", 1), ["Cookbook:A"])

    def test_wiki_categories(self):
        raw = [{"category": "Cookbook:Dessert recipes"}, {"category": "Cookbook:Recipes"},
               {"category": "Cookbook:Pages with broken file links", "hidden": ""},
               {"category": "Cookbook:Recipes needing images"}]
        self.assertEqual(mediawiki.wiki_categories(raw), ["Dessert"])

    def test_parse_wikibooks_page(self):
        draft = mediawiki.parse_wiki_html(
            fixture("wikibooks_banana_bread.html"), title="Banana Bread",
            categories=["Cookbook:Banana Bread recipes", "Cookbook:Recipes", "Cookbook:Dessert recipes"],
            lead_image="https://upload.wikimedia.org/banana.jpg", source_name="Wikibooks", source_url=WIKI_URL)
        self.assertEqual(draft["title"], "Banana Bread")
        self.assertEqual(len(draft["ingredients"]), 5)
        self.assertEqual(draft["ingredients"][0]["unit"], "cup")
        self.assertEqual(draft["steps"], ["Preheat the oven to 350°F (175°C).",
                                          "Mash the bananas and mix in the butter and eggs.", "Bake for 60 minutes."])
        self.assertEqual(draft["servings"], 8)
        self.assertEqual(draft["total_min"], 65)
        self.assertEqual(draft["categories"], ["Banana Bread", "Dessert", "Bread"])
        self.assertEqual(draft["method"], "mediawiki")
        self.assertEqual(draft["source_name"], "Wikibooks")
        self.assertEqual(draft["_candidates"][0], ("mediawiki", "https://upload.wikimedia.org/banana.jpg", ""))
        self.assertTrue(any(c[0] == "article" for c in draft["_candidates"]))


# ---------------------------------------------------------------- photos

class PhotoTest(unittest.TestCase):
    def setUp(self):
        self.app = helpers.make_app()
        self.dir = self.app.cfg["DATA_DIR"]

    def call(self, method, path, body=None): return helpers.call(self.app, method, path, body)

    def make(self, body):
        status, rec = self.call("POST", "/api/recipes", body)
        self.assertEqual(status, 200, rec)
        return rec

    def test_save_photo_order(self):
        draft = {"title": "Pie", "warnings": [],
                 "_candidates": [("jsonld", "https://x/a.jpg", ""), ("og", "https://x/b.jpg", "")]}
        tried = []
        def store(url, data_dir, subdir, name, referer=None):
            tried.append(url)
            return {"url": "/img/recipes/pie.jpg"} if url.endswith("b.jpg") else None
        with mock.patch.object(images, "download_and_store", store), \
             mock.patch.object(images, "commons_image", side_effect=AssertionError("commons must not be asked")):
            self.assertTrue(scraper.save_photo(draft, self.dir, "7"))
        self.assertEqual(tried, ["https://x/a.jpg", "https://x/b.jpg"])
        self.assertEqual(draft["image_url"], "/img/recipes/pie.jpg")
        self.assertTrue(draft["photo"])
        self.assertNotIn("_candidates", draft)

    def test_save_photo_commons_with_credit(self):
        draft = {"title": "Banana Bread", "warnings": [], "_candidates": [("og", "https://x/a.jpg", "")]}
        commons = {"url": "https://commons/b.jpg", "credit": "Someone, CC-BY-SA (Wikimedia Commons)"}
        def store(url, data_dir, subdir, name, referer=None):
            return {"url": "/img/recipes/banana.jpg"} if url == commons["url"] else None
        with mock.patch.object(images, "download_and_store", store), \
             mock.patch.object(images, "commons_image", return_value=commons):
            self.assertTrue(scraper.save_photo(draft, self.dir, "8"))
        self.assertEqual(draft["image_url"], "/img/recipes/banana.jpg")
        self.assertEqual(draft["image_credit"], "Someone, CC-BY-SA (Wikimedia Commons)")

    def test_save_photo_never_hotlinks(self):
        draft = {"title": "Pie", "warnings": [], "image_url": "", "_candidates": [("og", "https://x/a.jpg", "")]}
        with mock.patch.object(images, "download_and_store", return_value=None), \
             mock.patch.object(images, "commons_image", return_value=None):
            self.assertFalse(scraper.save_photo(draft, self.dir, "9"))
        self.assertEqual(draft["image_url"], "")
        self.assertFalse(draft["photo"])
        self.assertIn("no photo could be saved", draft["warnings"])

    def test_upload_base64(self):
        rec = self.make({"title": "Pie"})
        with mock.patch.object(images, "from_upload", return_value={"url": "/img/recipes/1.jpg"}):
            status, out = self.call("POST", "/api/recipes/%d/photo" % rec["id"], {"data_base64": "aGk="})
        self.assertEqual((status, out["image_url"]), (200, "/img/recipes/1.jpg"))

    def test_upload_url_failure(self):
        rec = self.make({"title": "Pie"})
        with mock.patch.object(images, "download_and_store", return_value=None):
            status, out = self.call("POST", "/api/recipes/%d/photo" % rec["id"], {"url": "https://example.com/x.jpg"})
        self.assertEqual(status, 400)

    def test_upload_needs_body(self):
        rec = self.make({"title": "Pie"})
        status, out = self.call("POST", "/api/recipes/%d/photo" % rec["id"], {})
        self.assertEqual(status, 400)

    def test_upload_real_image(self):
        """The real images helper (no monkeypatching): a JPEG upload lands on disk under DATA_DIR/images."""
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        import base64, io
        buf = io.BytesIO()
        Image.new("RGB", (200, 150), (200, 100, 50)).save(buf, "JPEG")
        rec = self.make({"title": "Real photo"})
        status, out = self.call("POST", "/api/recipes/%d/photo" % rec["id"],
                                {"data_base64": base64.b64encode(buf.getvalue()).decode()})
        self.assertEqual(status, 200, out)
        self.assertTrue(out["image_url"].startswith("/img/recipes/"))
        self.assertTrue((pathlib.Path(self.dir) / "images" / out["image_url"][5:]).is_file())

    def test_photo_candidates(self):
        rec = self.make({"title": "Grandma's Apple Pie", "source_url": "https://example.com/apple-pie"})
        commons = {"url": "https://commons/pie.jpg", "thumb_url": "https://commons/pie.t.jpg",
                   "credit": "Someone, CC-BY (Wikimedia Commons)"}
        with mock.patch.object(scraper, "fetch_url", return_value=fixture("recipe_hints.html")), \
             mock.patch.object(images, "commons_image", return_value=commons):
            status, out = self.call("GET", "/api/recipes/%d/photo-candidates" % rec["id"])
        self.assertEqual(status, 200)
        sources = [c["source"] for c in out]
        self.assertIn("og", sources); self.assertIn("twitter", sources); self.assertIn("article", sources)
        self.assertEqual(out[-1]["source"], "commons")
        self.assertEqual(out[-1]["credit"], "Someone, CC-BY (Wikimedia Commons)")


# ---------------------------------------------------------------- API import

def fake_mw_get(api, params):
    action = params.get("action")
    if action == "query" and params.get("meta") == "siteinfo":
        return {"query": {"general": {"sitename": "Wikibooks"}}}
    if action == "parse":
        return {"parse": {"title": "Cookbook:Banana Bread", "displaytitle": "Cookbook:Banana Bread",
                          "text": {"*": fixture("wikibooks_banana_bread.html")},
                          "categories": [{"category": "Cookbook:Bread recipes"},
                                         {"category": "Cookbook:Pages with broken file links", "hidden": ""}]}}
    if action == "query" and params.get("prop") == "pageimages":
        return {"query": {"pages": {"1": {"original": {"source": "https://upload.wikimedia.org/banana.jpg"}}}}}
    return {}

class ImportApiTest(unittest.TestCase):
    def setUp(self): self.app = helpers.make_app()

    def call(self, method, path, body=None): return helpers.call(self.app, method, path, body)

    def test_private_host_rejected(self):
        status, res = self.call("POST", "/api/recipes/import", {"url": "http://127.0.0.1/recipe"})
        self.assertEqual(status, 400)
        self.assertIn("error", res)

    def test_import_draft_and_save(self):
        url = "https://example.com/lemon-chicken"
        with mock.patch.object(scraper, "fetch_url", return_value=fixture("recipe_full.html")), \
             mock.patch.object(images, "download_and_store", return_value={"url": "/img/recipes/1.jpg"}), \
             mock.patch.object(images, "commons_image", return_value=None):
            status, draft = self.call("POST", "/api/recipes/import", {"url": url})
            self.assertEqual(status, 200, draft)
            self.assertEqual(draft["title"], "Lemon Garlic Chicken")
            self.assertEqual(draft["method"], "jsonld")
            self.assertTrue(draft["photo"])
            self.assertEqual(draft["image_url"], "/img/recipes/1.jpg")
            self.assertNotIn("id", draft)
            self.assertNotIn("_candidates", draft)
            status, saved = self.call("POST", "/api/recipes/import", {"url": url, "save": True})
        self.assertEqual(status, 200, saved)
        self.assertIn("id", saved)
        self.assertEqual(saved["author"], "Jane Cook")
        self.assertEqual(saved["cuisine"], "Mediterranean")
        self.assertEqual(saved["yield_text"], "4 servings")
        self.assertEqual(saved["diet"], ["Vegetarian"])
        self.assertEqual(saved["categories"], ["Dinner", "Mediterranean"])
        self.assertEqual(saved["image_url"], "/img/recipes/1.jpg")

    def test_import_routes_wiki_urls(self):
        with mock.patch.object(mediawiki, "mw_get", side_effect=fake_mw_get), \
             mock.patch.object(images, "download_and_store", return_value=None), \
             mock.patch.object(images, "commons_image", return_value=None):
            status, draft = self.call("POST", "/api/recipes/import", {"url": WIKI_URL})
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft["title"], "Banana Bread")
        self.assertEqual(draft["method"], "mediawiki")
        self.assertEqual(draft["source_name"], "Wikibooks")
        self.assertEqual(draft["servings"], 8)
        self.assertEqual(draft["categories"], ["Bread"])

    def test_import_text_sets_method(self):
        status, draft = self.call("POST", "/api/recipes/import-text",
                                  {"text": "Chocolate Cake\nServes 8\n\nIngredients\n- 2 cups flour\n\nInstructions\n1. Mix."})
        self.assertEqual(status, 200, draft)
        self.assertEqual(draft["method"], "text")
        self.assertEqual(draft["title"], "Chocolate Cake")

    def test_llm_fallback_stub(self):
        app = helpers.make_app(LLM_BASE="http://llm.local/v1", LLM_MODEL="test-model")
        answer = {"choices": [{"message": {"content": json.dumps({
            "title": "Market Soup", "ingredients": ["2 cups broth"], "steps": ["Simmer."], "servings": 2, "total_min": 20})}}]}
        with mock.patch.object(scraper, "_post_json", return_value=answer) as post:
            rec = scraper.parse_html("<html><body><p>Just a market story, and a note on ingredients.</p></body></html>", "https://example.com/x", app.cfg)
        self.assertEqual(rec["method"], "llm")
        self.assertEqual(rec["title"], "Market Soup")
        self.assertEqual(rec["ingredients"][0]["name"], "broth")
        self.assertEqual(post.call_args[0][0], "http://llm.local/v1/chat/completions")

    def test_llm_window_skips_the_story_and_models_fall_through(self):
        story = "<p>" + ("My grandmother loved the market. " * 600) + "</p>"
        page = "<html><body>%s<h2>Ingredients</h2><p>2 cups broth</p><p>1 onion</p><h2>Instructions</h2><p>Simmer it.</p></body></html>" % story
        app = helpers.make_app(LLM_BASE="http://llm.local/v1", LLM_MODEL="bad-model, good-model")
        good = {"choices": [{"message": {"content": json.dumps({"title": "Market Soup", "ingredients": ["2 cups broth", "1 onion"], "steps": ["Simmer."]})}}]}
        junk = {"choices": [{"message": {"content": "sorry, no"}}]}
        sent = []
        def fake(url, payload, key="", timeout=None):
            sent.append(payload)
            return junk if payload["model"] == "bad-model" else good
        with mock.patch.object(scraper, "_post_json", fake):
            rec = scraper.parse_html(page, "https://example.com/x", app.cfg)
        self.assertEqual([p["model"] for p in sent], ["bad-model", "good-model"])
        self.assertIn("2 cups broth", sent[0]["messages"][1]["content"])      # the recipe survived the 12k cut
        self.assertEqual(rec["title"], "Market Soup")

    def test_llm_not_asked_when_the_page_is_structured(self):
        app = helpers.make_app(LLM_BASE="http://llm.local/v1", LLM_MODEL="m")
        page = ('<html><script type="application/ld+json">{"@type":"Recipe","name":"Toast","recipeIngredient":["2 slices bread","1 tbsp butter"],'
                '"recipeInstructions":"Toast it."}</script><body>ingredients</body></html>')
        with mock.patch.object(scraper, "_post_json", side_effect=AssertionError("structured pages need no LLM")):
            rec = scraper.parse_html(page, "https://example.com/x", app.cfg)
        self.assertEqual(rec["title"], "Toast")

    def test_llm_empty_title_falls_back_to_page_title_and_no_recipe_is_rejected(self):
        app = helpers.make_app(LLM_BASE="http://llm.local/v1", LLM_MODEL="m")
        page = "<html><head><title>Grandma Skillet</title></head><body><p>story about ingredients</p></body></html>"
        untitled = {"choices": [{"message": {"content": json.dumps({"title": "", "ingredients": ["1 lb sausage"], "steps": ["Brown it."]})}}]}
        with mock.patch.object(scraper, "_post_json", return_value=untitled) as post:
            rec = scraper.parse_html(page, "https://example.com/x", app.cfg)
        self.assertEqual(rec["method"], "llm")
        self.assertEqual(rec["title"], "Grandma Skillet")
        self.assertIn("Grandma Skillet", post.call_args[0][1]["messages"][1]["content"])   # title is sent to the model
        none = {"choices": [{"message": {"content": json.dumps({"title": "", "ingredients": [], "steps": []})}}]}
        with mock.patch.object(scraper, "_post_json", return_value=none):
            rec = scraper.parse_html(page, "https://example.com/x", app.cfg)
        self.assertNotEqual(rec["method"], "llm")

    def test_llm_off_by_default(self):
        app = helpers.make_app()
        with mock.patch.object(scraper, "_post_json", side_effect=AssertionError("must stay off")):
            rec = scraper.parse_html("<html><body><p>Just a market story.</p></body></html>", "https://example.com/x", app.cfg)
        self.assertNotEqual(rec["method"], "llm")


# ---------------------------------------------------------------- jobs

class JobTest(unittest.TestCase):
    def setUp(self):
        self.app = helpers.make_app()
        recipes._HOST_LAST.clear()

    def call(self, method, path, body=None): return helpers.call(self.app, method, path, body)

    def wait(self, job_id, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            status, job = self.call("GET", "/api/recipes/import-jobs/" + job_id)
            if status == 200 and job["state"] != "running": return job
            time.sleep(0.01)
        self.fail("job did not finish")

    def test_job_lifecycle(self):
        job_id = recipes._new_job(["https://a.test/1", "https://a.test/2"])
        seen = []
        def fake_import(db, cfg, url):
            seen.append(url)
            return 10 + len(seen)
        with mock.patch.object(recipes, "_import_url", fake_import), \
             mock.patch.object(recipes, "_rate_limit", lambda url: None):
            recipes._run_job(job_id, ["https://a.test/1", "https://a.test/2"], self.app.cfg, self.app.dbpath)
        status, job = self.call("GET", "/api/recipes/import-jobs/" + job_id)
        self.assertEqual(status, 200)
        self.assertEqual(job, {"state": "done", "done": 2, "total": 2, "saved": [11, 12], "errors": []})

    def test_job_errors_are_per_url(self):
        job_id = recipes._new_job(["https://a.test/bad", "https://a.test/good"])
        def fake_import(db, cfg, url):
            if url.endswith("bad"): raise RuntimeError("boom")
            return 5
        with mock.patch.object(recipes, "_import_url", fake_import), \
             mock.patch.object(recipes, "_rate_limit", lambda url: None):
            recipes._run_job(job_id, ["https://a.test/bad", "https://a.test/good"], self.app.cfg, self.app.dbpath)
        job = recipes._JOBS[job_id]
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["saved"], [5])
        self.assertEqual(job["errors"], [{"url": "https://a.test/bad", "error": "boom"}])

    def test_import_urls_route_starts_a_job(self):
        with mock.patch.object(recipes, "_import_url", lambda db, cfg, url: 7), \
             mock.patch.object(recipes, "_rate_limit", lambda url: None):
            status, res = self.call("POST", "/api/recipes/import-urls", {"urls": ["https://b.test/1", "https://b.test/1"]})
            self.assertEqual(status, 200, res)
            job = self.wait(res["job_id"])
        self.assertEqual(job["saved"], [7])
        self.assertEqual(job["total"], 1)   # duplicates are dropped up front

    def test_import_urls_needs_urls(self):
        status, res = self.call("POST", "/api/recipes/import-urls", {"urls": []})
        self.assertEqual(status, 400)

    def test_import_category_route(self):
        with mock.patch.object(mediawiki, "detect", return_value=(WIKI_API, "Category:Recipes")), \
             mock.patch.object(mediawiki, "category_titles", return_value=["Cookbook:A", "Cookbook:B"]), \
             mock.patch.object(recipes, "_import_url", lambda db, cfg, url: 100 + len(url)), \
             mock.patch.object(recipes, "_rate_limit", lambda url: None):
            status, res = self.call("POST", "/api/recipes/import-category",
                                    {"url": "https://en.wikibooks.org/wiki/Category:Recipes"})
            self.assertEqual(status, 200, res)
            job = self.wait(res["job_id"])
        self.assertEqual(job["total"], 2)
        self.assertEqual(job["state"], "done")

    def test_import_category_rejects_plain_pages(self):
        with mock.patch.object(mediawiki, "detect", return_value=(WIKI_API, "Cookbook:Banana Bread")):
            status, res = self.call("POST", "/api/recipes/import-category", {"url": WIKI_URL})
        self.assertEqual(status, 400)

    def test_unknown_job(self):
        status, res = self.call("GET", "/api/recipes/import-jobs/nope")
        self.assertEqual(status, 404)

    def test_import_url_dedupes_on_source_url(self):
        draft = scraper.finish_draft({"title": "Dup", "ingredients": ["1 egg"], "steps": ["Cook."]},
                                    url="https://c.test/recipe")
        db = self.app.db()
        try:
            with mock.patch.object(recipes, "_fetch_recipe", return_value=draft), \
                 mock.patch.object(images, "download_and_store", return_value=None), \
                 mock.patch.object(images, "commons_image", return_value=None):
                first = recipes._import_url(db, self.app.cfg, "https://c.test/recipe")
                second = recipes._import_url(db, self.app.cfg, "https://c.test/recipe")
            self.assertIsNotNone(first)
            self.assertIsNone(second)
            self.assertEqual(db.execute("SELECT count(*) FROM recipes WHERE source_url=?", ("https://c.test/recipe",)).fetchone()[0], 1)
        finally:
            db.close()

    def test_rate_limit_per_host(self):
        with mock.patch.object(recipes.time, "monotonic", side_effect=[0.0, 0.5, 2.0]), \
             mock.patch.object(recipes.time, "sleep") as sleep:
            recipes._rate_limit("https://slow.test/1")
            recipes._rate_limit("https://slow.test/2")
        sleep.assert_called_once_with(1.0)


# ---------------------------------------------------------------- reimport

class ReimportTest(unittest.TestCase):
    def setUp(self): self.app = helpers.make_app()

    def call(self, method, path, body=None): return helpers.call(self.app, method, path, body)

    def test_reimport_fills_only_empty_fields(self):
        url = "https://example.com/lemon-chicken"
        status, rec = self.call("POST", "/api/recipes", {"title": "Mine", "source_url": url, "prep_min": 5,
                                                         "categories": ["Mine"]})
        self.assertEqual(status, 200, rec)
        with mock.patch.object(scraper, "fetch_url", return_value=fixture("recipe_full.html")), \
             mock.patch.object(images, "download_and_store", return_value={"url": "/img/recipes/1.jpg"}), \
             mock.patch.object(images, "commons_image", return_value=None):
            status, out = self.call("POST", "/api/recipes/%d/reimport" % rec["id"])
        self.assertEqual(status, 200, out)
        self.assertEqual(out["title"], "Mine")                 # user edit kept
        self.assertEqual(out["categories"], ["Mine"])          # user edit kept
        self.assertEqual(out["prep_min"], 5)                   # user edit kept
        self.assertEqual(out["author"], "Jane Cook")           # empty field filled
        self.assertEqual(out["image_url"], "/img/recipes/1.jpg")
        self.assertNotEqual(out["nutrition"], {})

    def test_reimport_needs_source_url(self):
        status, rec = self.call("POST", "/api/recipes", {"title": "No source"})
        status, out = self.call("POST", "/api/recipes/%d/reimport" % rec["id"])
        self.assertEqual(status, 400)

    def test_reimport_unknown_recipe(self):
        status, out = self.call("POST", "/api/recipes/999/reimport")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
