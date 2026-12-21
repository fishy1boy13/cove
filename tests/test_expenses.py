import csv, io, json, pathlib, sys, unittest
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tests.helpers import make_app, call


class ExpensesTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        st, out = call(self.app, "PUT", "/api/expenses/people", {"names": ["Alex", "Jordan", "Sam"]})
        self.assertEqual(st, 200, out)

    def add(self, **body):
        st, out = call(self.app, "POST", "/api/expenses", body)
        self.assertEqual(st, 200, out)
        return out

    def assertSumsExactly(self, expense):
        self.assertEqual(round(sum(expense["owed"].values()) * 100), round(expense["amount"] * 100))
        for value in expense["owed"].values():
            self.assertGreaterEqual(value, 0)

    # ------------------------------------------------------------------ splits
    def test_equal_split_awkward(self):
        e = self.add(description="Pizza", amount=10.00, paid_by="Alex")
        self.assertEqual(e["split"], "equal")
        self.assertEqual(e["shares"], {"Alex": 1, "Jordan": 1, "Sam": 1})
        self.assertEqual(e["owed"], {"Alex": 3.34, "Jordan": 3.33, "Sam": 3.33})
        self.assertSumsExactly(e)
        self.assertEqual(e["date"], date.today().isoformat())

    def test_equal_split_participants(self):
        e = self.add(description="Taxi", amount=10.01, paid_by="Alex", participants=["Alex", "Jordan"])
        self.assertEqual(e["owed"], {"Alex": 5.01, "Jordan": 5.00})
        self.assertSumsExactly(e)

    def test_percent_split(self):
        e = self.add(description="Rent", amount=10.00, paid_by="Alex", split="percent",
                     shares={"Alex": 33.33, "Jordan": 33.33, "Sam": 33.34})
        self.assertEqual(e["owed"], {"Alex": 3.33, "Jordan": 3.33, "Sam": 3.34})
        self.assertSumsExactly(e)

    def test_exact_split(self):
        e = self.add(description="Groceries", amount=10.00, paid_by="Alex", split="exact",
                     shares={"Alex": 5.00, "Jordan": 3.00, "Sam": 1.99})  # one cent short: fixed on the largest
        self.assertEqual(e["owed"], {"Alex": 5.01, "Jordan": 3.00, "Sam": 1.99})
        self.assertSumsExactly(e)

    def test_weighted_split(self):
        e = self.add(description="Weekend", amount=10.00, paid_by="Alex", split="shares",
                     shares={"Alex": 1, "Jordan": 2, "Sam": 3})
        self.assertEqual(e["owed"], {"Alex": 1.67, "Jordan": 3.33, "Sam": 5.00})
        self.assertSumsExactly(e)

    def test_awkward_amounts_always_sum(self):
        for amount in (0.01, 0.02, 10.00, 99.99):
            cases = [
                {"split": "equal", "participants": ["Alex", "Jordan", "Sam"]},
                {"split": "percent", "shares": {"Alex": 33.33, "Jordan": 33.33, "Sam": 33.34}},
                {"split": "shares", "shares": {"Alex": 1, "Jordan": 2, "Sam": 4}},
            ]
            for case in cases:
                e = self.add(description="x", amount=amount, paid_by="Alex", **case)
                self.assertSumsExactly(e)
                self.assertEqual(round(sum(e["owed"].values()) * 100), round(amount * 100))

    # ---------------------------------------------------------------- balances
    def test_balances_and_simplified_debts(self):
        self.add(description="Dinner", amount=30.00, paid_by="Alex")
        self.add(description="Movie", amount=10.00, paid_by="Jordan", participants=["Jordan", "Sam"])
        st, b = call(self.app, "GET", "/api/expenses/balances")
        self.assertEqual(st, 200)
        self.assertEqual(b["balances"], {"Jordan": -5.0, "Alex": 20.0, "Sam": -15.0})
        self.assertEqual(b["debts"], [{"from": "Sam", "to": "Alex", "amount": 15.0},
                                      {"from": "Jordan", "to": "Alex", "amount": 5.0}])

    def test_settlements_zero_the_balances(self):
        self.add(description="Dinner", amount=30.00, paid_by="Alex")
        self.add(description="Movie", amount=10.00, paid_by="Jordan", participants=["Jordan", "Sam"])
        st, s = call(self.app, "POST", "/api/settlements", {"from_name": "Sam", "to_name": "Alex", "amount": 15})
        self.assertEqual(st, 200)
        self.assertEqual((s["from_name"], s["to_name"], s["amount"]), ("Sam", "Alex", 15.0))
        st, b = call(self.app, "GET", "/api/expenses/balances")
        self.assertEqual(b["balances"], {"Jordan": -5.0, "Alex": 5.0, "Sam": 0.0})
        self.assertEqual(b["debts"], [{"from": "Jordan", "to": "Alex", "amount": 5.0}])

        call(self.app, "POST", "/api/settlements", {"from_name": "Jordan", "to_name": "Alex", "amount": 5})
        st, b = call(self.app, "GET", "/api/expenses/balances")
        self.assertEqual(b["balances"], {"Jordan": 0.0, "Alex": 0.0, "Sam": 0.0})
        self.assertEqual(b["debts"], [])

        st, rows = call(self.app, "GET", "/api/settlements")
        self.assertEqual(len(rows), 2)
        st, out = call(self.app, "DELETE", "/api/settlements/%d" % s["id"])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(call(self.app, "DELETE", "/api/settlements/%d" % s["id"])[0], 404)

    def test_debts_chain_through_middle_people(self):
        # Alex is owed, Jordan owes, Sam owes nothing: one transfer, not a chain
        self.add(description="Lunch", amount=9.00, paid_by="Alex", participants=["Jordan"])
        st, b = call(self.app, "GET", "/api/expenses/balances")
        self.assertEqual(b["balances"], {"Jordan": -9.0, "Alex": 9.0, "Sam": 0.0})
        self.assertEqual(b["debts"], [{"from": "Jordan", "to": "Alex", "amount": 9.0}])

    # ----------------------------------------------------------------- summary
    def test_summary(self):
        self.add(description="Lunch", amount=12.50, paid_by="Alex", category="Food", date="2026-11-03")
        self.add(description="Bus", amount=2.50, paid_by="Jordan", category="Travel", date="2026-11-04",
                 participants=["Jordan"])
        self.add(description="Other month", amount=100, paid_by="Alex", date="2026-12-01")
        st, s = call(self.app, "GET", "/api/expenses/summary?month=2026-11")
        self.assertEqual(st, 200)
        self.assertEqual(s["total"], 15.0)
        self.assertEqual(s["by_category"], [{"category": "Food", "total": 12.5},
                                            {"category": "Travel", "total": 2.5}])
        self.assertEqual(s["by_person"], [{"name": "Alex", "paid": 12.5, "owed": 4.17},
                                          {"name": "Jordan", "paid": 2.5, "owed": 6.67},
                                          {"name": "Sam", "paid": 0.0, "owed": 4.16}])
        self.assertEqual(call(self.app, "GET", "/api/expenses/summary?month=2026-13")[0], 400)
        self.assertEqual(call(self.app, "GET", "/api/expenses/summary?month=nope")[0], 400)

    # -------------------------------------------------------------------- list
    def test_list_filters(self):
        self.add(description="Apples", amount=3, paid_by="Alex", category="Food", date="2026-11-01")
        self.add(description="Pears", amount=5, paid_by="Jordan", category="Food", date="2026-11-10")
        self.add(description="Screws", amount=7, paid_by="Sam", category="Hardware", date="2026-12-02")
        st, out = call(self.app, "GET", "/api/expenses")
        self.assertEqual([e["description"] for e in out["expenses"]], ["Screws", "Pears", "Apples"])
        self.assertEqual(out["total"], 15.0)
        st, out = call(self.app, "GET", "/api/expenses?from=2026-11-01&to=2026-11-30")
        self.assertEqual([e["description"] for e in out["expenses"]], ["Pears", "Apples"])
        self.assertEqual(out["total"], 8.0)
        st, out = call(self.app, "GET", "/api/expenses?category=Food&q=pea")
        self.assertEqual([e["description"] for e in out["expenses"]], ["Pears"])
        self.assertEqual(out["total"], 5.0)
        st, out = call(self.app, "GET", "/api/expenses?limit=1")
        self.assertEqual(len(out["expenses"]), 1)
        self.assertEqual(out["total"], 15.0)  # total covers every match, not just the page
        self.assertEqual(call(self.app, "GET", "/api/expenses?limit=x")[0], 400)
        self.assertEqual(call(self.app, "GET", "/api/expenses?from=soon")[0], 400)

    # ------------------------------------------------------------- update/delete
    def test_update_and_delete(self):
        e = self.add(description="Book", amount=20.00, paid_by="Alex")
        st, u = call(self.app, "PUT", "/api/expenses/%d" % e["id"], {"amount": 10.00})
        self.assertEqual(st, 200)
        self.assertEqual(u["description"], "Book")
        self.assertEqual(u["owed"], {"Alex": 3.34, "Jordan": 3.33, "Sam": 3.33})

        st, u = call(self.app, "PUT", "/api/expenses/%d" % e["id"], {"split": "percent",
                                                                    "shares": {"Alex": 50, "Jordan": 50}})
        self.assertEqual(u["owed"], {"Alex": 5.0, "Jordan": 5.0})

        st, u = call(self.app, "PUT", "/api/expenses/%d" % e["id"], {"split": "equal"})
        self.assertEqual(u["owed"], {"Alex": 3.34, "Jordan": 3.33, "Sam": 3.33})

        st, out = call(self.app, "DELETE", "/api/expenses/%d" % e["id"])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(call(self.app, "PUT", "/api/expenses/%d" % e["id"], {"amount": 1})[0], 404)
        self.assertEqual(call(self.app, "DELETE", "/api/expenses/%d" % e["id"])[0], 404)

    # -------------------------------------------------------------- validation
    def test_validation(self):
        bad = [
            {"amount": 10},                                                    # no description
            {"description": "x"},                                              # no amount
            {"description": "x", "amount": 0},
            {"description": "x", "amount": -1},
            {"description": "x", "amount": 1.005},                              # finer than a cent
            {"description": "x", "amount": "abc"},
            {"description": "x", "amount": 10, "date": "2026-13-01"},
            {"description": "x", "amount": 10, "date": "01/02/2026"},
            {"description": "x", "amount": 10, "paid_by": "Nobody"},
            {"description": "x", "amount": 10, "split": "weird"},
            {"description": "x", "amount": 10, "split": "percent", "shares": {"Alex": 40}},
            {"description": "x", "amount": 10, "split": "percent", "shares": {"Alex": -10, "Jordan": 110}},
            {"description": "x", "amount": 10, "split": "exact", "shares": {"Alex": 4}},
            {"description": "x", "amount": 10, "split": "shares", "shares": {"Alex": 0}},
            {"description": "x", "amount": 10, "split": "shares", "shares": []},
            {"description": "x", "amount": 10, "participants": []},
        ]
        for body in bad:
            st, out = call(self.app, "POST", "/api/expenses", body)
            self.assertEqual(st, 400, body)
            self.assertIn("error", out)
        self.assertEqual(call(self.app, "PUT", "/api/expenses/999", {"amount": 1})[0], 404)

    def test_settlement_validation(self):
        self.assertEqual(call(self.app, "POST", "/api/settlements",
                              {"from_name": "Alex", "to_name": "Alex", "amount": 5})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/settlements",
                              {"from_name": "Alex", "to_name": "Jordan", "amount": 0})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/settlements",
                              {"from_name": "Alex", "to_name": "Jordan", "amount": 5, "date": "nope"})[0], 400)
        self.assertEqual(call(self.app, "POST", "/api/settlements", {"amount": 5})[0], 400)
        self.assertEqual(call(self.app, "DELETE", "/api/settlements/999")[0], 404)

    # --------------------------------------------------------------------- csv
    def test_csv_export(self):
        self.add(description="Coffee, beans", amount=4.25, paid_by="Alex", category="Food", date="2026-11-05")
        st, data = call(self.app, "GET", "/api/expenses/export.csv")
        self.assertEqual(st, 200)
        self.assertIsInstance(data, bytes)
        rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
        self.assertEqual(rows[0], ["id", "date", "description", "category", "amount", "paid_by",
                                   "split", "shares", "owed"])
        self.assertEqual(rows[1][:7], ["1", "2026-11-05", "Coffee, beans", "Food", "4.25", "Alex", "equal"])
        self.assertEqual(json.loads(rows[1][7]), {"Alex": 1, "Jordan": 1, "Sam": 1})
        self.assertEqual(json.loads(rows[1][8]), {"Alex": 1.42, "Jordan": 1.42, "Sam": 1.41})

    # ------------------------------------------------------------------ people
    def test_people_setting(self):
        self.assertEqual(call(self.app, "GET", "/api/expenses/people")[1], ["Alex", "Jordan", "Sam"])
        st, p = call(self.app, "PUT", "/api/expenses/people", {"names": [" A ", "B", "A", ""]})
        self.assertEqual(p, ["A", "B"])
        self.assertEqual(call(self.app, "GET", "/api/expenses/people")[1], ["A", "B"])
        self.assertEqual(call(self.app, "PUT", "/api/expenses/people", {"names": "A"})[0], 400)

    def test_people_fallback_to_used_names(self):
        app = make_app()
        self.assertEqual(call(app, "GET", "/api/expenses/people")[1], [])
        st, e = call(app, "POST", "/api/expenses", {"description": "Snack", "amount": 1, "paid_by": "Kim"})
        self.assertEqual(st, 200)
        call(app, "POST", "/api/settlements", {"from_name": "Kim", "to_name": "Zo", "amount": 1})
        self.assertEqual(call(app, "GET", "/api/expenses/people")[1], ["Kim", "Zo"])

    def test_payer_defaults_to_logged_in_user(self):
        self.app.hooks.append(lambda req: setattr(req, "user", {"name": "jordan"}))
        e = self.add(description="Tickets", amount=30)
        self.assertEqual(e["paid_by"], "Jordan")  # canonical spelling from people


if __name__ == "__main__":
    unittest.main()
