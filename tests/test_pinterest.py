"""Pinterest pins and boards as recipe sources (network mocked). Run: python3 -I tests/test_pinterest.py"""
import json, pathlib, sys, unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import make_app, call
from app import pinterest, recipes

PAGE = """<html><head><script type="application/ld+json">%s</script></head><body></body></html>""" % json.dumps({
    "@context": "https://schema.org", "@type": "Recipe", "name": "Chicken Alfredo", "recipeYield": "4 servings",
    "recipeIngredient": ["1 lb fettuccine", "2 cups heavy cream", "1 lb chicken breast"],
    "recipeInstructions": [{"@type": "HowToStep", "text": "Cook pasta."}, {"@type": "HowToStep", "text": "Make sauce."}]})
PIN = {"id": "237916792811466896", "link": "https://blog.example.com/chicken-alfredo/", "domain": "blog.example.com",
       "description": "Creamy alfredo.", "images": {"564x": {"url": "https://i.pinimg.com/564x/a.jpg"}},
       "rich_metadata": {"title": "Chicken Alfredo", "recipe": {"name": "Chicken Alfredo", "servings_summary": {"serves": "4"},
                         "cook_times": {"total": {"m": 30}}, "ingredients": ["1 lb fettuccine", "cream"]}}}


class Classify(unittest.TestCase):
    def test_urls(self):
        c = pinterest.classify
        self.assertEqual(c("https://www.pinterest.com/pin/237916792811466896/"), ("pin", "237916792811466896"))
        self.assertEqual(c("https://www.pinterest.com/pin/the-best-chicken--368802657013303022/"), ("pin", "368802657013303022"))
        self.assertEqual(c("https://in.pinterest.com/pin/601160250283435286/"), ("pin", "601160250283435286"))
        self.assertEqual(c("https://www.pinterest.com/willcook4smiles/recipes/"), ("board", "willcook4smiles", "recipes"))
        self.assertIsNone(c("https://www.pinterest.com/search/pins/?q=x"))
        self.assertIsNone(c("https://evil.example/pin/123456789"))
        self.assertTrue(pinterest.is_pinterest("https://pin.it/abc"))
        self.assertFalse(pinterest.is_pinterest("https://example.com/a"))


class Import(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_pin_imports_its_source_page(self):
        with mock.patch.object(pinterest, "pin_info", lambda pid: PIN), mock.patch("app.scraper.fetch_url", lambda u: PAGE):
            st, d = call(self.app, "POST", "/api/recipes/import", {"url": "https://www.pinterest.com/pin/237916792811466896/"})
        self.assertEqual(st, 200)
        self.assertEqual(d["title"], "Chicken Alfredo")
        self.assertEqual(d["source_url"], "https://blog.example.com/chicken-alfredo/")
        self.assertIn("pinterest", d["tags"])
        self.assertEqual(len(d["ingredients"]), 3)

    def test_pin_falls_back_to_pin_metadata(self):
        def boom(u): raise OSError("blocked")
        with mock.patch.object(pinterest, "pin_info", lambda pid: PIN), mock.patch("app.scraper.fetch_url", boom):
            st, d = call(self.app, "POST", "/api/recipes/import", {"url": "https://www.pinterest.com/pin/237916792811466896/"})
        self.assertEqual(st, 200)
        self.assertEqual((d["title"], d["servings"], d["total_min"]), ("Chicken Alfredo", 4.0, 30))
        self.assertIn("pinterest", d["tags"])

    def test_board_url_is_not_a_single_recipe(self):
        st, d = call(self.app, "POST", "/api/recipes/import", {"url": "https://www.pinterest.com/user/board/"})
        self.assertEqual(st, 400)

    def test_board_listing_and_dedupe(self):
        pins = [{"id": "1", "title": "A", "link": "https://blog.example.com/a/", "domain": "blog.example.com", "thumb": "", "recipe": True, "url": "https://blog.example.com/a/"}]
        with mock.patch.object(pinterest, "board_pins", lambda u, b: pins):
            st, d = call(self.app, "POST", "/api/recipes/pinterest-board", {"url": "https://www.pinterest.com/user/board/"})
            self.assertEqual((st, d["board"], d["pins"][0]["saved"]), (200, "board", False))
            self.assertEqual(call(self.app, "POST", "/api/recipes/pinterest-board", {"url": "https://example.com/x"})[0], 400)
        with mock.patch.object(pinterest, "pin_info", lambda pid: PIN), mock.patch("app.scraper.fetch_url", lambda u: PAGE):
            db = self.app.db(); cfg = dict(self.app.cfg)
            rid = recipes._import_url(db, cfg, "https://www.pinterest.com/pin/237916792811466896/")
            self.assertTrue(rid)
            self.assertIsNone(recipes._import_url(db, cfg, "https://www.pinterest.com/pin/237916792811466896/"))   # same pin again
            self.assertIsNone(recipes._import_url(db, cfg, "https://blog.example.com/chicken-alfredo/"))            # or its source
            db.close()


class Boards(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def pins(self, urls):
        return [{"id": str(i), "title": "t", "link": u, "domain": "blog.example.com", "thumb": "", "recipe": True, "url": u} for i, u in enumerate(urls)]

    def test_follow_sync_dedupe_and_unfollow(self):
        pages = {"https://blog.example.com/a/": PAGE, "https://blog.example.com/b/": "<html><title>Just a post</title></html>"}
        urls = list(pages)
        with mock.patch.object(pinterest, "board_pins", lambda u, b, limit=50: self.pins(urls)), \
             mock.patch("app.scraper.fetch_url", lambda u: pages[u]), mock.patch.object(recipes, "HOST_DELAY", 0):
            st, b = call(self.app, "POST", "/api/recipes/boards", {"url": "https://www.pinterest.com/lark/dinners/"})
            self.assertEqual((st, b["board"]), (200, "dinners"))
            self.assertEqual(call(self.app, "POST", "/api/recipes/boards", {"url": "https://www.pinterest.com/lark/dinners/"})[0], 400)
            import time; time.sleep(0.5)   # the first import runs in the background
            n = recipes.sync_boards(self.app)      # second pass: nothing new
            self.assertEqual(n, 0)
            titles = [r["title"] for r in call(self.app, "GET", "/api/recipes")[1]]
            self.assertEqual(titles, ["Chicken Alfredo"])          # the non-recipe post was skipped
            row = call(self.app, "GET", "/api/recipes/boards")[1][0]
            self.assertEqual((row["total"], row["last_error"]), (1, ""))
            self.assertTrue(row["last_sync"])
            urls.append("https://blog.example.com/c/"); pages[urls[-1]] = PAGE.replace("Chicken Alfredo", "Beef Stroganoff")
            self.assertEqual(recipes.sync_boards(self.app), 1)      # a new pin arrives
            self.assertEqual(recipes.sync_boards(self.app, older_min=10), 0)   # throttled: just synced
            self.assertEqual(call(self.app, "POST", "/api/recipes/boards/sync", {"if_older_min": 10})[1], {"started": True})
            bid = row["id"]
            self.assertEqual(call(self.app, "DELETE", "/api/recipes/boards/%d" % bid)[0], 200)
            self.assertEqual(call(self.app, "GET", "/api/recipes/boards")[1], [])
            self.assertEqual(call(self.app, "POST", "/api/recipes/boards/sync", {})[1], {"started": False})

    def test_private_or_bad_board_is_refused(self):
        with mock.patch.object(pinterest, "board_pins", lambda u, b, limit=50: []):
            self.assertEqual(call(self.app, "POST", "/api/recipes/boards", {"url": "https://www.pinterest.com/lark/secret/"})[0], 502)
        self.assertEqual(call(self.app, "POST", "/api/recipes/boards", {"url": "https://example.com/x"})[0], 400)


if __name__ == "__main__": unittest.main()
