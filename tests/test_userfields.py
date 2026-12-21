import unittest, sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tests.helpers import make_app, call

class UserfieldsTest(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def add(self, **kw):
        body = {"entity": "product", "name": "warranty", "label": "Warranty", "type": "text"}
        body.update(kw)
        st, f = call(self.app, "POST", "/api/userfields", body)
        self.assertEqual(st, 200, f)
        return f

    def put(self, entity, eid, values):
        return call(self.app, "PUT", "/api/userfields/values/%s/%d" % (entity, eid), values)

    def get(self, entity, eid):
        return call(self.app, "GET", "/api/userfields/values/%s/%d" % (entity, eid))

    def test_crud(self):
        f = self.add(sort=2)
        self.assertEqual((f["entity"], f["name"], f["label"], f["type"], f["options"], f["sort"]),
                         ("product", "warranty", "Warranty", "text", [], 2))
        g = self.add(entity="recipe", name="oven_temp", label="Oven temp", type="number", sort=1)

        st, items = call(self.app, "GET", "/api/userfields")
        self.assertEqual([i["id"] for i in items], [f["id"], g["id"]])  # product sorts before recipe by entity
        st, items = call(self.app, "GET", "/api/userfields?entity=product")
        self.assertEqual([i["id"] for i in items], [f["id"]])
        st, items = call(self.app, "GET", "/api/userfields?entity=chore")
        self.assertEqual(items, [])

        st, up = call(self.app, "PUT", "/api/userfields/%d" % f["id"], {"label": "Warranty months", "type": "number", "sort": 5})
        self.assertEqual(st, 200)
        self.assertEqual((up["label"], up["type"], up["sort"]), ("Warranty months", "number", 5))

        st, out = call(self.app, "DELETE", "/api/userfields/%d" % f["id"])
        self.assertEqual((st, out), (200, {"ok": True}))
        self.assertEqual(call(self.app, "PUT", "/api/userfields/%d" % f["id"], {"label": "x"})[0], 404)
        self.assertEqual(call(self.app, "DELETE", "/api/userfields/%d" % f["id"])[0], 404)
        self.assertEqual(len(call(self.app, "GET", "/api/userfields")[1]), 1)

    def test_field_validation(self):
        for name in ("Warranty", "1abc", "has space", "x" * 32):
            self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "product", "name": name})[0], 400, name)
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"name": "ok"})[0], 400)  # entity required
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "hamster", "name": "ok"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "product", "name": "ok", "type": "color"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "product", "name": "ok", "type": "select"})[0], 400)  # no options
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "product", "name": "ok", "sort": "x"})[0], 400)
        self.assertEqual(call(self.app, "GET", "/api/userfields?entity=nope")[0], 400)

        self.add(name="shared")
        self.assertEqual(call(self.app, "POST", "/api/userfields", {"entity": "product", "name": "shared"})[0], 400)
        self.add(entity="recipe", name="shared")  # same name on another entity is fine
        f = self.add(name="other")
        self.assertEqual(call(self.app, "PUT", "/api/userfields/%d" % f["id"], {"name": "shared"})[0], 400)

    def test_values_by_type(self):
        self.add(name="notes", type="text")
        self.add(name="weight", type="number")
        self.add(name="bought", type="date")
        self.add(name="gift", type="bool")
        self.add(name="colour", type="select", options=["red", "green"])

        st, vals = self.put("product", 1, {"notes": "keep dry", "weight": "12.5", "bought": "2026-12-25",
                                          "gift": True, "colour": "red"})
        self.assertEqual(st, 200)
        self.assertEqual(vals, {"notes": "keep dry", "weight": "12.5", "bought": "2026-12-25", "gift": "1", "colour": "red"})
        self.assertEqual(self.get("product", 1)[1], vals)

        self.assertEqual(self.put("product", 1, {"notes": "x" * 501})[0], 400)
        self.assertEqual(self.put("product", 1, {"weight": "heavy"})[0], 400)
        self.assertEqual(self.put("product", 1, {"bought": "25-12-2026"})[0], 400)
        self.assertEqual(self.put("product", 1, {"bought": "2026-13-01"})[0], 400)
        self.assertEqual(self.put("product", 1, {"gift": "maybe"})[0], 400)
        self.assertEqual(self.put("product", 1, {"colour": "blue"})[0], 400)
        self.assertEqual(self.put("product", 1, {"nope": "x"})[0], 400)
        self.assertEqual(self.put("hamster", 1, {"notes": "x"})[0], 400)

        st, vals = self.put("product", 1, {"gift": "false", "weight": 7})
        self.assertEqual((vals["gift"], vals["weight"]), ("0", "7"))

        # empty string clears, the rest stays; a failed batch changes nothing
        st, vals = self.put("product", 1, {"notes": ""})
        self.assertNotIn("notes", vals)
        before = self.get("product", 1)[1]
        self.assertEqual(self.put("product", 1, {"colour": "red", "weight": "nope"})[0], 400)
        self.assertEqual(self.get("product", 1)[1], before)

    def test_bulk_read(self):
        self.add(name="warranty", type="number")
        self.add(name="colour", type="select", options=["red", "green"])
        self.put("product", 1, {"warranty": 12, "colour": "red"})
        self.put("product", 3, {"colour": "green"})
        self.put("recipe", 1, {"colour": "red"})  # other entity, not in the product bulk read

        st, bulk = call(self.app, "GET", "/api/userfields/values/product")
        self.assertEqual(st, 200)
        self.assertEqual(bulk, {"1": {"warranty": "12", "colour": "red"}, "3": {"colour": "green"}})
        self.assertEqual(call(self.app, "GET", "/api/userfields/values/product/2")[1], {})
        self.assertEqual(call(self.app, "GET", "/api/userfields/values/hamster")[0], 400)

    def test_delete_field_removes_values(self):
        f = self.add(name="warranty")
        keep = self.add(name="colour", type="select", options=["red"])
        self.put("product", 1, {"warranty": "12", "colour": "red"})
        self.put("product", 2, {"warranty": "6"})
        call(self.app, "DELETE", "/api/userfields/%d" % f["id"])
        self.assertEqual(self.get("product", 1)[1], {"colour": "red"})
        self.assertEqual(self.get("product", 2)[1], {})
        self.assertEqual(call(self.app, "GET", "/api/userfields/values/product")[1], {"1": {"colour": "red"}})
        db = self.app.db()
        try:
            left = db.execute("SELECT COUNT(*) FROM userfield_values").fetchone()[0]
            self.assertEqual(left, 1)
        finally:
            db.close()

        # narrowing a select drops values that no longer fit
        self.put("product", 1, {"colour": "red"})
        call(self.app, "PUT", "/api/userfields/%d" % keep["id"], {"options": ["green"]})
        self.assertEqual(self.get("product", 1)[1], {})

if __name__ == "__main__":
    unittest.main()
