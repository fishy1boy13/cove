"""Images helper: safe fetching, local storage, Commons search, page image scraping.

Every URL here is untrusted (recipes, uploads, product pages), so fetches are pinned to the
resolved public IP and capped in size, and every stored image is decoded by Pillow before it
touches the data dir. No network is used at import time; tests monkeypatch the fetch functions.

fetch_bytes(url, max_bytes=8_000_000, timeout=15, referer=None) -> (bytes, content_type)
store_image(data, data_dir, subdir, name, max_px=1200, thumb_px=360) -> {url,thumb,width,height}
download_and_store(url, data_dir, subdir, name, referer=None) -> same dict, or None (never raises)
commons_image(query) -> {url,thumb_url,credit,license,title} | None
og_image(html, base_url) -> absolute url | None
article_images(html, base_url) -> [absolute urls], largest first
from_upload(base64_str, data_dir, subdir, name) -> store_image result
"""
import base64, http.client, io, ipaddress, json, os, pathlib, re, socket, ssl, subprocess, tempfile, urllib.parse

from bs4 import BeautifulSoup

try:
    from PIL import Image, ImageOps
    _HAS_PIL = True
except ImportError:  # Pillow is in requirements, but the magick fallback keeps this module usable
    Image = ImageOps = None
    _HAS_PIL = False

# Tests flip this to reach a local http.server on 127.0.0.1. It must stay False in production.
ALLOW_PRIVATE_FOR_TESTS = False

UA = "Mozilla/5.0 cove/1.0"
MAX_REDIRECTS = 3
_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}
_SAFE_PART = re.compile(r"[A-Za-z0-9._-]+$")
_MIN_SIDE = 80
_MAX_RATIO = 4.0


class ImageError(Exception):
    """Any problem with an image URL, download or image data."""


# ---------------------------------------------------------------- fetching

def _is_public(addr):
    # is_global already excludes loopback, private, link-local, CGNAT, multicast and reserved.
    return addr.is_global and not addr.is_multicast


def _connect(host, port, timeout):
    """Resolve once, vet every address, then connect to one pinned IP (no second DNS lookup)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise ImageError("cannot resolve %s: %s" % (host, e)) from e
    targets = []
    for family, socktype, proto, _, sockaddr in infos:
        ip = str(sockaddr[0]).split("%", 1)[0]   # drop an IPv6 zone id
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if not ALLOW_PRIVATE_FOR_TESTS and not _is_public(addr):
            raise ImageError("image URL must use a public address")
        targets.append((family, socktype, proto, sockaddr))
    if not targets:
        raise ImageError("unknown image host: %s" % host)
    family, socktype, proto, sockaddr = targets[0]
    sock = socket.socket(family, socktype, proto)
    try:
        sock.settimeout(timeout)
        sock.connect(sockaddr)
    except OSError:
        sock.close()
        raise
    return sock


def _open(url, timeout, referer=None):
    """Open one hop: http(s) only, connect to the pinned IP, keep Host and SNI the real hostname."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError as e:
        raise ImageError("bad image URL") from e
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ImageError("only http(s) image URLs are allowed")
    host = u.hostname
    sock = _connect(host, port, timeout)
    if u.scheme == "https":
        try:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        except Exception:
            sock.close()
            raise
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.sock = sock   # skip HTTPConnection.connect(): we already have the pinned socket
    path = urllib.parse.urlunsplit(("", "", u.path or "/", u.query, ""))
    headers = {"User-Agent": UA, "Accept": "image/*,*/*;q=0.8"}
    if referer:
        headers["Referer"] = referer
    try:
        conn.request("GET", path, headers=headers)
    except Exception:
        conn.close()
        raise
    return conn


def fetch_bytes(url, max_bytes=8_000_000, timeout=15, referer=None):
    """Download a url with redirects re-validated at every hop and a hard streaming byte cap."""
    current = url
    for hop in range(MAX_REDIRECTS + 1):
        conn = None
        try:
            conn = _open(current, timeout, referer)
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                location = resp.getheader("Location")
                resp.read(65536)   # bounded: a redirect body is never ours to keep
                if not location:
                    raise ImageError("redirect without a Location")
                if hop == MAX_REDIRECTS:
                    raise ImageError("too many redirects")
                current = urllib.parse.urljoin(current, location)
                continue
            if resp.status != 200:
                raise ImageError("image download failed: HTTP %s" % resp.status)
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise ImageError("image is larger than %d bytes" % max_bytes)
            chunks, total = [], 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ImageError("image is larger than %d bytes" % max_bytes)
                chunks.append(chunk)
            return b"".join(chunks), (resp.getheader("Content-Type") or "")
        except ImageError:
            raise
        except Exception as e:   # sockets, ssl, http.client and odd header encodings all become ImageError
            raise ImageError("image download failed: %s" % e) from e
        finally:
            if conn is not None:
                conn.close()
    raise ImageError("too many redirects")


def _json_get(url, timeout=15):
    data, _ = fetch_bytes(url, max_bytes=2_000_000, timeout=timeout)
    return json.loads(data.decode("utf-8", "replace"))


# ---------------------------------------------------------------- storing

def _safe_part(value, what):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)   # ids are often ints; they are safe as a path part
    if not isinstance(value, str) or not _SAFE_PART.fullmatch(value) or value in (".", "..") or ".." in value:
        raise ValueError("%s must be a plain name made of letters, digits, '.', '_' or '-' (got %r)" % (what, value))
    return value


def _check_dimensions(w, h):
    if w < _MIN_SIDE or h < _MIN_SIDE:
        raise ImageError("image is too small (%dx%d)" % (w, h))
    ratio = w / float(h)
    if ratio > _MAX_RATIO or ratio < 1.0 / _MAX_RATIO:
        raise ImageError("image aspect ratio is too extreme (%dx%d)" % (w, h))


def _decode(data):
    """Pillow verify + reopen; returns a loaded first-frame image with EXIF rotation applied."""
    try:
        probe = Image.open(io.BytesIO(data))
        try:
            if probe.format not in _ALLOWED_FORMATS:
                raise ImageError("unsupported image format: %s" % probe.format)
            probe.verify()
        finally:
            probe.close()
    except ImageError:
        raise
    except Exception as e:
        raise ImageError("not an image: %s" % e) from e
    try:
        im = Image.open(io.BytesIO(data))
        im.seek(0)   # GIFs: first frame only
        im.load()
        im = ImageOps.exif_transpose(im)
        has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        if im.mode == "P":
            im = im.convert("RGBA" if "transparency" in im.info else "RGB")
        elif im.mode in ("LA", "PA"):
            im = im.convert("RGBA")
        elif im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if has_alpha else "RGB")
        # Rebuild from pixels so EXIF/ICC/text metadata cannot survive into the saved file.
        return Image.frombytes(im.mode, im.size, im.tobytes())
    except ImageError:
        raise
    except Exception as e:
        raise ImageError("image could not be decoded: %s" % e) from e


def _save(im, path, quality=85):
    if im.mode == "RGBA":
        im.save(path, "WEBP", quality=quality, method=4)
    else:
        im.save(path, "JPEG", quality=quality, optimize=True)


def store_image(data, data_dir, subdir, name, max_px=1200, thumb_px=360):
    """Verify, rotate, strip, resize and save an image plus a thumbnail. Returns local urls and size."""
    subdir = _safe_part(subdir, "subdir")
    name = _safe_part(name, "name")
    folder = pathlib.Path(data_dir) / "images" / subdir
    if not _HAS_PIL:
        return _store_with_magick(data, folder, subdir, name, max_px, thumb_px)
    im = _decode(data)
    _check_dimensions(*im.size)
    im.thumbnail((max_px, max_px), Image.LANCZOS)
    ext = "webp" if im.mode == "RGBA" else "jpg"
    folder.mkdir(parents=True, exist_ok=True)
    main, thumb = folder / (name + "." + ext), folder / (name + ".t." + ext)
    _save(im, main)
    small = im.copy()
    small.thumbnail((thumb_px, thumb_px), Image.LANCZOS)
    _save(small, thumb, quality=80)
    return {"url": "/img/%s/%s.%s" % (subdir, name, ext), "thumb": "/img/%s/%s.t.%s" % (subdir, name, ext),
            "width": im.size[0], "height": im.size[1]}


def _store_with_magick(data, folder, subdir, name, max_px, thumb_px):
    """Fallback when Pillow is unavailable: normalise through ImageMagick, same checks by hand."""
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False) as fh:
        fh.write(data)
        src = fh.name
    try:
        def magick(*args):
            r = subprocess.run(["magick", *args], capture_output=True, timeout=60)
            if r.returncode:
                raise ImageError("image could not be decoded")
            return r.stdout.decode("utf-8", "replace").strip()
        dims = magick(src + "[0]", "-format", "%w %h", "info:")
        w, h = (int(x) for x in dims.split()[:2])
        _check_dimensions(w, h)
        alpha = magick(src + "[0]", "-format", "%A", "info:").lower() == "true"
        ext = "webp" if alpha else "jpg"
        main, thumb = folder / (name + "." + ext), folder / (name + ".t." + ext)
        for out, px in ((main, max_px), (thumb, thumb_px)):
            magick(src + "[0]", "-auto-orient", "-strip", "-resize", "%dx%d>" % (px, px), str(out))
        w, h = (int(x) for x in magick(str(main), "-format", "%w %h", "info:").split()[:2])
        return {"url": "/img/%s/%s.%s" % (subdir, name, ext), "thumb": "/img/%s/%s.t.%s" % (subdir, name, ext),
                "width": w, "height": h}
    finally:
        os.unlink(src)


def download_and_store(url, data_dir, subdir, name, referer=None):
    """Fetch and store; any failure returns None so callers never have to guard imports."""
    try:
        data, _ = fetch_bytes(url, referer=referer)
        return store_image(data, data_dir, subdir, name)
    except Exception:
        return None


def from_upload(base64_str, data_dir, subdir, name):
    """Phone photo upload: data URI or bare base64, 10 MB cap, then the normal store checks."""
    if not isinstance(base64_str, str):
        raise ImageError("upload must be base64 text")
    text = base64_str.strip()
    if text.startswith("data:"):
        text = text.split(",", 1)[1] if "," in text else ""
    try:
        data = base64.b64decode(text)
    except Exception as e:
        raise ImageError("bad base64 upload: %s" % e) from e
    if not data:
        raise ImageError("empty upload")
    if len(data) > 10_000_000:
        raise ImageError("upload is larger than 10 MB")
    return store_image(data, data_dir, subdir, name)


# ---------------------------------------------------------------- Wikimedia Commons

_COMMONS_API = "https://commons.wikimedia.org/w/api.php"
_COMMONS_SKIP = ("logo", "diagram", "map", "flag", "icon")
_LICENCE_OK = re.compile(r"^(cc[- ]by([- ]sa)?([- ]\d+(\.\d+)?)?|cc0([- ]\d+(\.\d+)?)?|pd\b.*|public domain.*)$", re.I)


def _meta(meta, key):
    value = (meta.get(key) or {}).get("value")
    return BeautifulSoup(str(value), "lxml").get_text(" ", strip=True) if value else ""


def commons_image(query):
    """Search Commons for a free photo of `query`; None when nothing suitable is found."""
    query = (query or "").strip()
    if not query:
        return None
    params = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": "6",
              "gsrsearch": query, "gsrlimit": "10", "prop": "imageinfo",
              "iiprop": "url|extmetadata|size|mime", "iiurlwidth": "1000"}
    try:
        payload = _json_get(_COMMONS_API + "?" + urllib.parse.urlencode(params))
    except Exception:
        return None
    pages = ((payload or {}).get("query") or {}).get("pages") or {}
    best = None
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        title = page.get("title") or ""
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if any(word in title.lower() for word in _COMMONS_SKIP):
            continue
        meta = info.get("extmetadata") or {}
        licence = _meta(meta, "LicenseShortName")
        if not _LICENCE_OK.match(licence):
            continue
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        if w < 240 or h < 240 or w / float(max(h, 1)) > _MAX_RATIO or h / float(max(w, 1)) > _MAX_RATIO:
            continue
        if not info.get("url"):
            continue
        score = w * h
        if best is None or score > best[0]:
            artist = _meta(meta, "Artist") or "Unknown"
            best = (score, {"url": info["url"], "thumb_url": info.get("thumburl") or info["url"],
                            "credit": "%s, %s (Wikimedia Commons)" % (artist, licence),
                            "license": licence, "title": title})
    return best[1] if best else None


# ---------------------------------------------------------------- page images

_IMG_JUNK = re.compile(r"(sprite|avatar|tracking|pixel|beacon|spacer|placeholder|doubleclick|analytics|(^|[\s/_.-])ads?([\s/_.-]|$))", re.I)


def _absolute(base_url, src):
    url = urllib.parse.urljoin(base_url or "", (src or "").strip())
    return url if urllib.parse.urlsplit(url).scheme in ("http", "https") else None


def _jsonld_image(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        for item in value:
            found = _jsonld_image(item)
            if found:
                return found
    if isinstance(value, dict):
        for key in ("url", "contentUrl", "@id"):
            if isinstance(value.get(key), str):
                return value[key]
    return None


def _jsonld_walk(obj):
    if isinstance(obj, list):
        for item in obj:
            found = _jsonld_walk(item)
            if found:
                return found
    elif isinstance(obj, dict):
        if "image" in obj:
            found = _jsonld_image(obj["image"])
            if found:
                return found
        for item in obj.values():
            found = _jsonld_walk(item)
            if found:
                return found
    return None


def og_image(html, base_url):
    """Social/JSON-LD lead image of a page, as an absolute url (og:image, twitter:image, then JSON-LD)."""
    soup = BeautifulSoup(html or "", "lxml")
    for key in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            url = _absolute(base_url, tag["content"])
            if url:
                return url
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            obj = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        url = _absolute(base_url, _jsonld_walk(obj))
        if url:
            return url
    return None


def article_images(html, base_url):
    """All plausible content images of a page as absolute urls, largest (by width/height attrs) first."""
    soup = BeautifulSoup(html or "", "lxml")
    seen, found = set(), []
    for order, img in enumerate(soup.find_all("img")):
        src = img.get("src") or img.get("data-src") or img.get("data-original")
        url = _absolute(base_url, src)
        if not url or url in seen:
            continue
        try:
            w = int(float(img.get("width") or 0))
            h = int(float(img.get("height") or 0))
        except ValueError:
            w = h = 0
        if w <= 1 or h <= 1 or (w and h and (w < 80 or h < 80)):
            continue
        hint = " ".join(str(img.get(k) or "") for k in ("src", "class", "id", "alt"))
        if _IMG_JUNK.search(hint):
            continue
        seen.add(url)
        found.append((w * h, order, url))
    found.sort(key=lambda row: (-row[0], row[1]))
    return [url for _, _, url in found]
