"""Catalog lane tests: sort/group, the Type > Item > Brand tree, classify, split_name,
OFF lookups (always monkeypatched - no network), suggest, barcode/scan drafts, photos
and the enrich job."""
import sys, pathlib, time, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from helpers import make_app, call


class CatalogTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def api(self, method, path, body=None):
        status, data = call(self.app, method, path, body)
        self.assertEqual(status, 200, data)
        return data

    def product(self, **body):
        body.setdefault("name", "thing")
        return self.api("POST", "/api/products", body)

    def aisles(self):
        return {a["name"]: a for a in self.api("GET", "/api/aisles")}

    # ------------------------------------------------------------ sort and group
    def test_sort_and_group(self):
        A = self.aisles()
        self.product(name="Store Milk", item="Milk", brand="Store", type_id=A["Dairy & eggs"]["id"])
        self.product(name="Horizon Organic 2% Milk", item="Milk", brand="Horizon Organic", type_id=A["Dairy & eggs"]["id"])
        self.product(name="Black Beans", item="Beans", brand="Bush's", type_id=A["Canned & jarred"]["id"])
        self.product(name="Banana", item="Banana", brand="", type_id=A["Produce"]["id"])

        names = lambda rows: [r["name"] for r in rows]
        self.assertEqual(names(self.api("GET", "/api/products?sort=type")),
                         ["Banana", "Horizon Organic 2% Milk", "Store Milk", "Black Beans"])
        self.assertEqual(names(self.api("GET", "/api/products?sort=item")),
                         ["Banana", "Black Beans", "Horizon Organic 2% Milk", "Store Milk"])
        self.assertEqual(names(self.api("GET", "/api/products?sort=brand")),
                         ["Banana", "Black Beans", "Horizon Organic 2% Milk", "Store Milk"])
        self.assertEqual(names(self.api("GET", "/api/products?sort=brand&dir=desc")),
                         ["Store Milk", "Horizon Organic 2% Milk", "Black Beans", "Banana"])
        rows = self.api("GET", "/api/products?group=type")
        self.assertEqual(rows[0]["group"], "Produce")
        self.assertEqual([r["group"] for r in rows].count("Dairy & eggs"), 2)
        self.assertNotIn("group", self.api("GET", "/api/products")[0])

    # ------------------------------------------------------------------ tree view
    def test_tree(self):
        self.product(name="Horizon Milk", item="Milk", brand="Horizon", unit="l", qty=1)
        self.product(name="Store Milk", item="Milk", brand="Store", unit="ml", qty=500)
        self.product(name="Milk Carton", item="Milk", brand="Carton Co", unit="", qty=1)
        self.product(name="Cheddar", item="Cheese", brand="Tillamook", unit="g", qty=200)
        tree = self.api("GET", "/api/products/tree")
        self.assertEqual(len(tree["types"]), 1)
        t = tree["types"][0]
        self.assertEqual((t["type"], t["count"]), ("Dairy & eggs", 4))
        entries = {(e["item"], e["unit"]): e for e in t["items"]}
        self.assertAlmostEqual(entries[("Milk", "l")]["qty"], 1.5)  # 1 l + 500 ml add up
        self.assertEqual(len(entries[("Milk", "l")]["products"]), 2)
        self.assertAlmostEqual(entries[("Milk", "")]["qty"], 1)     # count unit stays separate
        self.assertEqual(len(entries[("Milk", "")]["products"]), 1)
        self.assertAlmostEqual(entries[("Cheese", "g")]["qty"], 200)
        self.assertEqual(self.api("GET", "/api/products/tree?q=cheddar")["types"][0]["items"][0]["item"], "Cheese")

    # ------------------------------------------------------------------- classify
    def test_classify(self):
        from app import catalog
        db = self.app.db("home")
        try:
            self.assertEqual(catalog.classify("milk", db=db)["name"], "Dairy & eggs")
            self.assertEqual(catalog.classify("canned black beans", db=db)["name"], "Canned & jarred")
            self.assertEqual(catalog.classify("Mystery", categories=["en:dairies"], db=db)["name"], "Dairy & eggs")
            self.assertEqual(catalog.classify("Mystery", categories=["en:beverages"], db=db)["name"], "Drinks")
            # OFF lists categories generic -> specific; the most specific mapped tag wins
            self.assertEqual(catalog.classify("Mystery", categories=["en:beverages", "en:dairies"], db=db)["name"], "Dairy & eggs")
            self.assertEqual(catalog.classify("zzzz", db=db)["name"], "Other")
            self.assertEqual(catalog.classify("milk")["name"], "Dairy & eggs")  # no db: built-in defaults
            # an existing product's type wins over keywords
            self.product(name="thingamajig", type_id=self.aisles()["Snacks"]["id"])
            self.assertEqual(catalog.classify("thingamajig", db=db)["name"], "Snacks")
        finally:
            db.close()

    # ---------------------------------------------------------------- split_name
    def test_split_name(self):
        from app import catalog
        self.product(name="Branded Milk", brand="Horizon Organic")
        db = self.app.db("home")
        try:
            s = catalog.split_name("Horizon Organic 2% Milk 1 gal", db)
            self.assertEqual((s["brand"], s["item"], s["size_text"]), ("Horizon Organic", "Milk", "1 gal"))
            s = catalog.split_name("Black Beans 15 oz", db)
            self.assertEqual((s["item"], s["size_text"]), ("Black Beans", "15 oz"))
            self.assertNotIn("brand", s)
            self.assertEqual(catalog.split_name("Half & Half 1/2 gal", db)["size_text"], "1/2 gal")
            self.assertEqual(catalog.split_name("Milk")["item"], "Milk")
        finally:
            db.close()

    # --------------------------------------------------- product create/update meta
    def test_product_create_derives(self):
        p = self.product(name="Canned Black Beans 15 oz", brand="Bush's")
        self.assertEqual((p["item"], p["brand"], p["size_text"]), ("Canned Black Beans", "Bush's", "15 oz"))
        self.assertEqual(p["type"], "Canned & jarred")
        self.assertEqual(p["type_id"], self.aisles()["Canned & jarred"]["id"])
        dairy = self.aisles()["Dairy & eggs"]["id"]
        q = self.product(name="milk", item="Oat Milk", brand="Oatly", size_text="1 l", type_id=dairy)
        self.assertEqual((q["item"], q["brand"], q["size_text"], q["type"]), ("Oat Milk", "Oatly", "1 l", "Dairy & eggs"))

    def test_product_update_fills_blanks_only(self):
        p = self.product(name="mystery", item="Kept")
        got = self.api("PUT", "/api/products/%d" % p["id"], {"name": "Store Milk 1 l"})
        self.assertEqual(got["item"], "Kept")   # a set value is never overridden
        self.assertEqual(got["size_text"], "1 l")

    # ------------------------------------------------------------- OFF plumbing
    def test_off_rate_limit_and_failures(self):
        from app import catalog
        calls = []

        def fake_get(url, timeout=6):
            calls.append(url)
            return {"products": [{"product_name": "Thing", "code": "1"}]}

        old = catalog._last_search[0]
        catalog._last_search[0] = 0.0
        try:
            with mock.patch("app.catalog._get_json", side_effect=fake_get):
                self.assertEqual(len(catalog.off_search("milk")), 1)
                self.assertEqual(catalog.off_search("eggs"), [])   # inside the 6 s window: skipped
        finally:
            catalog._last_search[0] = old
        self.assertEqual(len(calls), 1)
        with mock.patch("app.catalog._get_json", side_effect=OSError("no net")):
            self.assertIsNone(catalog.off_product("12345678"))
            self.assertEqual(catalog.off_search("milk"), [])

    # ---------------------------------------------------------------- OFF drafts
    OFF = {"code": "0123456789012", "name": "Horizon Organic 2% Milk", "generic_name": "Milk",
           "brands": "Horizon Organic", "quantity": "1 gal", "categories": ["en:dairies"],
           "image_url": "https://off/f.jpg", "image_small": "https://off/f.s.jpg"}

    def test_barcode_and_scan_drafts(self):
        with mock.patch("app.catalog.off_product", return_value=dict(self.OFF)):
            got = self.api("GET", "/api/products/by-barcode/0123456789012")
        self.assertEqual((got["found"], got["source"]), (True, "off"))
        d = got["draft"]
        self.assertEqual((d["name"], d["item"], d["brand"], d["size_text"]),
                         ("Horizon Organic 2% Milk", "Milk", "Horizon Organic", "1 gal"))
        self.assertEqual((d["type"], d["barcode"]), ("Dairy & eggs", "0123456789012"))
        self.assertNotIn("categories", d)
        with mock.patch("app.catalog.off_product", return_value=dict(self.OFF)):
            got = self.api("POST", "/api/stock/scan", {"code": "0123456789012", "mode": "lookup"})
        self.assertEqual(got["result"], "unknown")
        self.assertEqual((got["draft"]["brand"], got["draft"]["type"]), ("Horizon Organic", "Dairy & eggs"))

    # ------------------------------------------------------------------- suggest
    def test_suggest_local_and_off(self):
        self.product(name="Horizon Organic 2% Milk", item="Milk", brand="Horizon Organic")
        off = [{"code": "123", "name": "Organic Valley Milk", "generic_name": "Milk", "brands": "Organic Valley",
                "quantity": "1 gal", "categories": ["en:dairies"],
                "image_url": "https://off/x.jpg", "image_small": "https://off/x.s.jpg"},
               {"code": "124", "name": "Horizon Organic 2% Milk", "generic_name": "Milk", "brands": "Horizon Organic",
                "quantity": "", "categories": [], "image_url": "", "image_small": ""}]
        with mock.patch("app.catalog.off_search", return_value=off):
            got = self.api("GET", "/api/catalog/suggest?q=milk")
        self.assertEqual([g["source"] for g in got], ["local", "off"])  # local first, OFF duplicate dropped
        self.assertEqual(got[0]["brand"], "Horizon Organic")
        self.assertEqual((got[1]["item"], got[1]["brand"], got[1]["type"]),
                         ("Milk", "Organic Valley", "Dairy & eggs"))

    # -------------------------------------------------------------------- photos
    def test_photo_endpoints(self):
        p = self.product(name="Widget", barcode="12345678")
        off = {"code": "12345678", "name": "Widget", "generic_name": "Widget", "brands": "Acme", "quantity": "200 g",
               "categories": ["en:snacks"], "image_url": "https://off/w.jpg", "image_small": "https://off/w.s.jpg"}
        search = [{"code": "99", "name": "Widget Deluxe", "generic_name": "Widget", "brands": "Other", "quantity": "",
                   "categories": [], "image_url": "https://off/w2.jpg", "image_small": "https://off/w2.s.jpg"}]
        commons = {"url": "https://commons/w.jpg", "thumb_url": "https://commons/w.t.jpg",
                   "credit": "Someone, CC-BY-SA (Wikimedia Commons)"}
        with mock.patch("app.catalog.off_product", return_value=off), \
             mock.patch("app.catalog.off_search", return_value=search), \
             mock.patch("app.images.commons_image", return_value=commons):
            cands = self.api("GET", "/api/products/%d/photo-candidates" % p["id"])
        self.assertEqual([c["source"] for c in cands], ["off", "off", "commons"])
        self.assertEqual(cands[0]["url"], "https://off/w.jpg")

        stored = {"url": "/img/products/%d.jpg" % p["id"], "thumb": "/img/products/%d.t.jpg" % p["id"],
                  "width": 100, "height": 100}
        with mock.patch("app.images.download_and_store", return_value=stored) as dl:
            got = self.api("POST", "/api/products/%d/photo" % p["id"], {"url": "https://off/w.jpg", "credit": "Open Food Facts"})
        self.assertEqual((got["image_url"], got["image_credit"], got["thumb_url"]),
                         (stored["url"], "Open Food Facts", stored["thumb"]))
        dl.assert_called_once_with("https://off/w.jpg", self.app.cfg["DATA_DIR"], "products", p["id"])

        with mock.patch("app.images.download_and_store", return_value=None):
            self.assertEqual(call(self.app, "POST", "/api/products/%d/photo" % p["id"], {"url": "https://off/bad.jpg"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/products/%d/photo" % p["id"], {})[0], 400)

        upload = {"url": "/img/products/%d.webp" % p["id"], "thumb": "/img/products/%d.t.webp" % p["id"],
                  "width": 100, "height": 100}
        with mock.patch("app.images.from_upload", return_value=upload):
            got = self.api("POST", "/api/products/%d/photo" % p["id"], {"data_base64": "abc"})
        self.assertEqual(got["thumb_url"], upload["thumb"])

        got = self.api("DELETE", "/api/products/%d/photo" % p["id"])
        self.assertEqual((got["image_url"], got["image_credit"], got["thumb_url"]), ("", "", ""))

    def test_create_downloads_photo(self):
        stored = {"url": "/img/products/x.jpg", "thumb": "/img/products/x.t.jpg", "width": 100, "height": 100}
        with mock.patch("app.images.download_and_store", return_value=stored) as dl:
            p = self.product(name="Photo Milk", image_url="https://off/p.jpg")
        self.assertEqual(p["image_url"], stored["url"])
        self.assertEqual(dl.call_args[0][2:], ("products", p["id"]))

    # -------------------------------------------------------------------- enrich
    def _wait_job(self, job_id):
        for _ in range(300):
            job = self.api("GET", "/api/catalog/jobs/" + job_id)
            if job["state"] != "running":
                return job
            time.sleep(0.01)
        self.fail("job did not finish")

    def test_enrich_fills_blanks_only(self):
        a = self.product(name="Mystery Snack")
        b = self.product(name="Kept Brand Thing", brand="Keep Me", item="Kept Item")
        db = self.app.db("home")
        db.execute("UPDATE products SET item='', brand='', aisle_id=NULL WHERE id=?", (a["id"],))
        db.commit(); db.close()
        off_a = {"code": "", "name": "Mystery Snack Deluxe", "generic_name": "Mystery", "brands": "Acme",
                 "quantity": "", "categories": ["en:snacks"], "image_url": "https://off/a.jpg", "image_small": ""}
        off_b = {"code": "", "name": "Kept Brand Thing", "generic_name": "Wrong Item", "brands": "Wrong Brand",
                 "quantity": "", "categories": ["en:beverages"], "image_url": "https://off/b.jpg", "image_small": ""}

        def fake_search(q, wait=False, limit=10):
            return [off_a] if "Mystery" in q else [off_b]

        stored = {"url": "/img/products/e.jpg", "thumb": "/img/products/e.t.jpg", "width": 100, "height": 100}
        with mock.patch("app.catalog.off_search", side_effect=fake_search), \
             mock.patch("app.images.download_and_store", return_value=stored):
            job_id = self.api("POST", "/api/catalog/enrich", {"limit": 10})["job_id"]
            job = self._wait_job(job_id)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["total"], 2)   # both products were missing something (b: only the photo)
        self.assertEqual(job["filled"], {"photo": 2, "brand": 1, "type": 1, "item": 1})
        got_a = self.api("GET", "/api/products/%d" % a["id"])
        self.assertEqual((got_a["item"], got_a["brand"], got_a["type"]), ("Mystery", "Acme", "Snacks"))
        self.assertEqual(got_a["image_url"], stored["url"])
        got_b = self.api("GET", "/api/products/%d" % b["id"])
        self.assertEqual((got_b["item"], got_b["brand"], got_b["type"]), ("Kept Item", "Keep Me", "Other"))
        self.assertEqual(call(self.app, "GET", "/api/catalog/jobs/nope")[0], 404)


if __name__ == "__main__": unittest.main()
