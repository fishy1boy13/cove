"""Tests for app/images.py: no network. A local http.server stands in for the internet and is
only reachable when ALLOW_PRIVATE_FOR_TESTS is flipped by a test."""
import base64, io, json, pathlib, socket, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from app import images
from app.images import ImageError

try:
    from PIL import Image
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


def image_bytes(kind="JPEG", size=(200, 150), mode="RGB", color=(200, 100, 50, 128), exif=None):
    buf = io.BytesIO()
    im = Image.new(mode, size, color)
    im.save(buf, kind, **({"exif": exif} if exif is not None else {}))
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    hits, routes = [], {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        Handler.hits.append(self.path)
        route = Handler.routes.get(self.path.split("?")[0])
        if route:
            route(self)
        else:
            self.send_response(404)
            self.end_headers()

    @staticmethod
    def ok(handler):
        body = b"ok-bytes"
        handler.send_response(200)
        handler.send_header("Content-Type", "text/plain")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    @staticmethod
    def big(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/plain")
        handler.end_headers()   # no length: the client's streaming cap has to stop it
        handler.wfile.write(b"x" * 5000)

    @staticmethod
    def redir(handler):
        handler.send_response(302)
        handler.send_header("Location", "/ok")
        handler.end_headers()

    @staticmethod
    def toftp(handler):
        handler.send_response(302)
        handler.send_header("Location", "ftp://example.com/x")
        handler.end_headers()

    @staticmethod
    def loop(handler):
        handler.send_response(302)
        handler.send_header("Location", "/loop")
        handler.end_headers()

    @staticmethod
    def referer(handler):
        body = (handler.headers.get("Referer") or "").encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)


@unittest.skipUnless(HAVE_PIL, "Pillow needed")
class FetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Handler.routes = {"/ok": Handler.ok, "/big": Handler.big, "/redir": Handler.redir,
                          "/toftp": Handler.toftp, "/loop": Handler.loop, "/referer": Handler.referer}
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.real_getaddrinfo = socket.getaddrinfo

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.hits.clear()

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def fake_resolver(self, host, port, *args, **kwargs):
        if host == "pinned.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        return self.real_getaddrinfo(host, port, *args, **kwargs)

    def test_private_refused_by_default(self):
        with self.assertRaises(ImageError):
            images.fetch_bytes(self.url("/ok"))
        self.assertEqual(Handler.hits, [])   # nothing was connected to

    def test_local_server_when_allowed(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            data, ctype = images.fetch_bytes(self.url("/ok"))
        self.assertEqual(data, b"ok-bytes")
        self.assertEqual(ctype, "text/plain")

    def test_connect_uses_pinned_ip(self):
        url = "http://pinned.test:%d/ok" % self.port
        with patch("socket.getaddrinfo", side_effect=self.fake_resolver):
            with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
                data, _ = images.fetch_bytes(url)   # Host is pinned.test, the socket went to 127.0.0.1
            self.assertEqual(data, b"ok-bytes")
            with self.assertRaises(ImageError):
                images.fetch_bytes(url)             # same resolution, now refused
        self.assertEqual(Handler.hits, ["/ok"])

    def test_redirect_followed(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            data, _ = images.fetch_bytes(self.url("/redir"))
        self.assertEqual(data, b"ok-bytes")
        self.assertEqual(Handler.hits, ["/redir", "/ok"])

    def test_redirect_scheme_revalidated(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            with self.assertRaises(ImageError):
                images.fetch_bytes(self.url("/toftp"))

    def test_redirect_limit(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            with self.assertRaises(ImageError):
                images.fetch_bytes(self.url("/loop"))
        self.assertEqual(len(Handler.hits), images.MAX_REDIRECTS + 1)

    def test_byte_cap(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            with self.assertRaises(ImageError):
                images.fetch_bytes(self.url("/big"), max_bytes=1000)

    def test_referer_header(self):
        with patch.object(images, "ALLOW_PRIVATE_FOR_TESTS", True):
            data, _ = images.fetch_bytes(self.url("/referer"), referer="https://example.com/page")
        self.assertEqual(data, b"https://example.com/page")

    def test_bad_scheme(self):
        with self.assertRaises(ImageError):
            images.fetch_bytes("ftp://example.com/x")


@unittest.skipUnless(HAVE_PIL, "Pillow needed")
class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="fridgeimg-")

    def test_non_image_rejected(self):
        with self.assertRaises(ImageError):
            images.store_image(b"not an image", self.dir, "recipes", "x")

    def test_tiny_image_rejected(self):
        with self.assertRaises(ImageError):
            images.store_image(image_bytes(size=(40, 40)), self.dir, "recipes", "x")

    def test_extreme_ratio_rejected(self):
        with self.assertRaises(ImageError):
            images.store_image(image_bytes(size=(400, 50)), self.dir, "recipes", "x")

    def test_path_safety(self):
        data = image_bytes()
        for subdir, name in (("../evil", "x"), ("recipes", "../x"), ("recipes", ".."), ("recipes", "a/b")):
            with self.assertRaises(ValueError):
                images.store_image(data, self.dir, subdir, name)

    def test_store_jpeg_thumb_and_metadata(self):
        exif = Image.Exif()
        exif[0x0112] = 6   # rotate 90 on display
        result = images.store_image(image_bytes(size=(100, 200), exif=exif), self.dir, "recipes", "dish")
        self.assertEqual((result["width"], result["height"]), (200, 100))   # EXIF rotation applied
        self.assertEqual(result["url"], "/img/recipes/dish.jpg")
        self.assertEqual(result["thumb"], "/img/recipes/dish.t.jpg")
        main = pathlib.Path(self.dir) / "images/recipes/dish.jpg"
        self.assertTrue(main.is_file())
        self.assertTrue((pathlib.Path(self.dir) / "images/recipes/dish.t.jpg").is_file())
        with Image.open(main) as saved:
            self.assertEqual(saved.size, (200, 100))
            self.assertEqual(dict(saved.getexif()), {})   # metadata stripped

    def test_transparent_png_becomes_webp(self):
        result = images.store_image(image_bytes("PNG", size=(200, 100), mode="RGBA"), self.dir, "recipes", "glass")
        self.assertTrue(result["url"].endswith(".webp"))
        self.assertTrue(result["thumb"].endswith(".t.webp"))
        with Image.open(pathlib.Path(self.dir) / "images/recipes/glass.webp") as saved:
            self.assertEqual(saved.format, "WEBP")

    def test_resize_to_max_px(self):
        result = images.store_image(image_bytes(size=(2000, 1000)), self.dir, "recipes", "wide")
        self.assertEqual((result["width"], result["height"]), (1200, 600))

    def test_from_upload_data_uri(self):
        b64 = "data:image/jpeg;base64," + base64.b64encode(image_bytes()).decode()
        result = images.from_upload(b64, self.dir, "products", "p1")
        self.assertEqual(result["url"], "/img/products/p1.jpg")

    def test_from_upload_bad(self):
        with self.assertRaises(ImageError):
            images.from_upload("!!!!", self.dir, "products", "p1")

    def test_int_name_is_a_safe_path_part(self):
        result = images.store_image(image_bytes(), self.dir, "recipes", 7)
        self.assertEqual(result["url"], "/img/recipes/7.jpg")

    def test_download_and_store_never_raises(self):
        with patch.object(images, "fetch_bytes", side_effect=ImageError("nope")):
            self.assertIsNone(images.download_and_store("https://example.com/x.jpg", self.dir, "recipes", "x"))


class CommonsTests(unittest.TestCase):
    PAYLOAD = {"query": {"pages": {
        "1": {"title": "File:Apple logo.svg", "imageinfo": [{
            "mime": "image/png", "width": 500, "height": 500, "url": "https://up/logo.png",
            "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
        "2": {"title": "File:Noncommercial.jpg", "imageinfo": [{
            "mime": "image/jpeg", "width": 800, "height": 600, "url": "https://up/nc.jpg",
            "extmetadata": {"LicenseShortName": {"value": "CC BY-NC 4.0"}}}]},
        "3": {"title": "File:Red apple.jpg", "imageinfo": [{
            "mime": "image/jpeg", "width": 2000, "height": 1500, "url": "https://up/red.jpg",
            "thumburl": "https://up/red-1000.jpg",
            "extmetadata": {"Artist": {"value": "<a href='#'>Jane Doe</a>"},
                            "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
    }}}

    def test_picks_largest_free_match(self):
        with patch.object(images, "_json_get", return_value=self.PAYLOAD):
            result = images.commons_image("red apple")
        self.assertEqual(result["url"], "https://up/red.jpg")
        self.assertEqual(result["thumb_url"], "https://up/red-1000.jpg")
        self.assertEqual(result["credit"], "Jane Doe, CC BY-SA 4.0 (Wikimedia Commons)")
        self.assertEqual(result["license"], "CC BY-SA 4.0")
        self.assertEqual(result["title"], "File:Red apple.jpg")

    def test_none_on_empty_or_error(self):
        self.assertIsNone(images.commons_image("  "))
        with patch.object(images, "_json_get", side_effect=OSError("down")):
            self.assertIsNone(images.commons_image("apple"))

    def test_public_domain_accepted(self):
        payload = {"query": {"pages": {"9": {"title": "File:Old.jpg", "imageinfo": [{
            "mime": "image/jpeg", "width": 900, "height": 900, "url": "https://up/old.jpg",
            "extmetadata": {"LicenseShortName": {"value": "Public domain"}},
        }]}}}}
        with patch.object(images, "_json_get", return_value=payload):
            result = images.commons_image("old")
        self.assertEqual(result["url"], "https://up/old.jpg")
        self.assertIn("Public domain", result["credit"])


class PageImageTests(unittest.TestCase):
    BASE = "https://example.com/recipes/stew"

    def test_og_image_relative(self):
        html = '<html><head><meta property="og:image" content="/img/hero.jpg"></head></html>'
        self.assertEqual(images.og_image(html, self.BASE), "https://example.com/img/hero.jpg")

    def test_twitter_fallback(self):
        html = '<meta name="twitter:image" content="https://cdn.example.com/t.png">'
        self.assertEqual(images.og_image(html, self.BASE), "https://cdn.example.com/t.png")

    def test_jsonld_fallback(self):
        html = ('<script type="application/ld+json">'
                '{"@context":"https://schema.org","@graph":[{"@type":"Article","image":[{"url":"/a.jpg"}]}]}'
                '</script>')
        self.assertEqual(images.og_image(html, self.BASE), "https://example.com/a.jpg")

    def test_og_image_none(self):
        self.assertIsNone(images.og_image("<html><body>nothing</body></html>", self.BASE))

    def test_article_images_largest_first_and_junk_skipped(self):
        html = """
        <article>
          <img src="/pixel.gif" width="1" height="1">
          <img src="/avatar.png" class="avatar" width="300" height="300">
          <img src="/small.jpg" width="120" height="90">
          <img src="/hero.jpg" width="800" height="600">
          <img src="data:image/png;base64,AAAA">
          <img src="/hero.jpg" width="800" height="600">
        </article>"""
        self.assertEqual(images.article_images(html, self.BASE),
                         ["https://example.com/hero.jpg", "https://example.com/small.jpg"])


if __name__ == "__main__":
    unittest.main()
