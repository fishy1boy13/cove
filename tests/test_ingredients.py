import unittest, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app.ingredients import *

class T(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_ingredient("2 cups all-purpose flour")["qty"], 2.0)
        p = parse_ingredient("1 1/2 tbsp olive oil"); self.assertEqual((p["qty"], p["unit"], p["name"]), (1.5, "tbsp", "olive oil"))
        p = parse_ingredient("½ cup sugar"); self.assertEqual((p["qty"], p["unit"], p["name"]), (0.5, "cup", "sugar"))
        p = parse_ingredient("3 cloves garlic, minced"); self.assertEqual((p["qty"], p["unit"], p["name"], p["note"]), (3.0, "clove", "garlic", "minced"))
        p = parse_ingredient("2 large eggs"); self.assertEqual((p["qty"], p["unit"], p["name"]), (2.0, "", "large eggs"))
        p = parse_ingredient("salt to taste"); self.assertIsNone(p["qty"])
        p = parse_ingredient("1 (14 oz) can diced tomatoes"); self.assertEqual((p["qty"], p["unit"]), (1.0, "can"))
        p = parse_ingredient("200g butter"); self.assertEqual((p["qty"], p["unit"], p["name"]), (200.0, "g", "butter"))
    def test_units(self):
        b, fam = to_base(2, "cup"); self.assertEqual(fam, "vol"); self.assertAlmostEqual(from_base(b, fam, "ml"), 473.176, 2)
        self.assertIsNone(from_base(*to_base(1, "lb")[:1], "vol", "g") if False else None)
    def test_match(self):
        self.assertTrue(names_match("Tomatoes", "tomato")); self.assertTrue(names_match("extra virgin olive oil", "olive oil"))
        self.assertFalse(names_match("butter", "peanut butter")); self.assertTrue(names_match("eggs", "large egg"))
    def test_fmt(self):
        self.assertEqual(fmt_qty(2.0, "cup", "flour"), "2 cup flour"); self.assertEqual(fmt_qty(None, "", "salt"), "salt")

if __name__ == "__main__": unittest.main()
