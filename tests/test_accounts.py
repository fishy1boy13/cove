"""Auth lane tests: Tailscale-header identity (no PINs), households. Run: python3 -I tests/test_accounts.py"""
import pathlib, sys, unittest, urllib.parse
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import make_app
from app import server


def call(app, method, path, body=None, headers=None, cookies=None, out=None):
    u = urllib.parse.urlparse(path)
    outh = out if out is not None else []
    try:
        return app.dispatch(method, u.path, urllib.parse.parse_qs(u.query), body, headers or {}, cookies or {}, outh), outh
    except server.ApiError as e:
        return (e.status, {"error": e.msg}), outh

TS = {"x-peer": "127.0.0.1", "tailscale-user-login": "alex@example.com", "tailscale-user-name": "Alex"}


class TestIdentity(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_no_header_is_local(self):
        (st, d), _ = call(self.app, "GET", "/api/auth/state")
        self.assertEqual((st, d["user"]["name"], d["open"]), (200, "local", False))

    def test_tailscale_header_registers_user(self):
        (st, d), _ = call(self.app, "GET", "/api/auth/state", headers=TS)
        self.assertEqual(d["user"]["name"], "alex@example.com")
        self.assertEqual(d["user"]["label"], "Alex")
        call(self.app, "GET", "/api/auth/state", headers=TS)
        names = [u["name"] for u in call(self.app, "GET", "/api/users", headers=TS)[0][1]]
        self.assertEqual(names, ["alex@example.com"])   # registered once, not duplicated

    def test_header_ignored_when_peer_is_not_loopback(self):
        h = dict(TS, **{"x-peer": "100.64.0.9"})
        (_, d), _ = call(self.app, "GET", "/api/auth/state", headers=h)
        self.assertEqual(d["user"]["name"], "local")

    def test_no_pin_routes(self):
        for path in ("/api/auth/login", "/api/auth/setup", "/api/users/me/pin"):
            self.assertEqual(call(self.app, "POST", path, {})[0][0], 404)


class TestHouseholds(unittest.TestCase):
    def setUp(self): self.app = make_app()

    def test_crud_and_select(self):
        self.assertEqual(call(self.app, "POST", "/api/households", {"id": "bb", "name": "Beach"})[0][0], 200)
        self.assertEqual(call(self.app, "POST", "/api/households", {"id": "BAD id", "name": "x"})[0][0], 400)
        (_, st), out = call(self.app, "POST", "/api/households/select", {"id": "bb"})
        self.assertEqual(st["current"], "bb")
        self.assertTrue(any("pad_household=bb" in v for k, v in out if k == "Set-Cookie"))
        # data is separate per household
        call(self.app, "POST", "/api/products", {"name": "Beach Only Tea", "unit": "pcs"}, cookies={"pad_household": "bb"})
        home = str(call(self.app, "GET", "/api/products")[0][1])
        beach = str(call(self.app, "GET", "/api/products", cookies={"pad_household": "bb"})[0][1])
        self.assertIn("Beach Only Tea", beach)
        self.assertNotIn("Beach Only Tea", home)
        self.assertEqual(call(self.app, "PUT", "/api/households/bb", {"name": "Beach house"})[0][1]["name"], "Beach house")
        self.assertEqual(call(self.app, "DELETE", "/api/households/bb")[0][0], 200)
        self.assertEqual(call(self.app, "DELETE", "/api/households/home")[0][0], 400)

    def test_unknown_household_404(self):
        self.assertEqual(call(self.app, "GET", "/api/lists/todo", cookies={"pad_household": "nope"})[0][0], 404)


class TestPersonalTodo(unittest.TestCase):
    def test_mine_is_per_person_todo_is_shared(self):
        app = make_app()
        lark = dict(TS, **{"tailscale-user-login": "jordan@example.com"})
        call(app, "POST", "/api/lists/mine", {"names": ["matt thing"]}, headers=TS)
        call(app, "POST", "/api/lists/mine", {"names": ["lark thing"]}, headers=lark)
        call(app, "POST", "/api/lists/todo", {"names": ["shared thing"]}, headers=lark)
        mine = lambda h: [i["content"] for i in call(app, "GET", "/api/lists/mine", headers=h)[0][1]["items"]]
        self.assertEqual(mine(TS), ["matt thing"])
        self.assertEqual(mine(lark), ["lark thing"])
        for h in (TS, lark):
            self.assertEqual([i["content"] for i in call(app, "GET", "/api/lists/todo", headers=h)[0][1]["items"]], ["shared thing"])
        item = call(app, "GET", "/api/lists/mine", headers=TS)[0][1]["items"][0]
        call(app, "POST", "/api/lists/mine/%s/close" % item["id"], {}, headers=lark)   # not hers: stays
        self.assertEqual(mine(TS), ["matt thing"])
        call(app, "POST", "/api/lists/mine/%s/close" % item["id"], {}, headers=TS)
        self.assertEqual(mine(TS), [])


if __name__ == "__main__": unittest.main()
