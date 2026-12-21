"""Recipe scraping: safe fetching, schema.org / microdata / WordPress-plugin / text parsing, categories,
lead photos and the optional LLM fallback.

Everything fetched here is untrusted: it is parsed as data only, never executed or fed to a shell.
Fetching stays in tiny functions (_open, fetch_url, fetch_json) so tests can monkeypatch them (no network).
The parser entry point is parse_html(html, url, cfg) -> draft dict (recipe fields + method, warnings, photo).
"""
import codecs, hashlib, html as htmlmod, ipaddress, json, pathlib, re, socket, urllib.parse, urllib.request
from bs4 import BeautifulSoup
from bs4.element import NavigableString

from . import ingredients as ing

MAX_PAGE = 5 * 1024 * 1024
MAX_IMAGE = 3 * 1024 * 1024
TIMEOUT = 15
UA = "Mozilla/5.0 cove"

# ---------------------------------------------------------------- fetching

def check_url(url):
    """Vet an outbound URL: http(s) only, host must resolve to public addresses. Raises ValueError, returns split URL."""
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("http", "https"):
        raise ValueError("only http(s) urls are allowed")
    host = u.hostname
    if not host:
        raise ValueError("url has no host")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError("cannot resolve host: %s" % host)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        # is_global is false for private, loopback, link-local, reserved, multicast and unspecified
        if not ip.is_global:
            raise ValueError("refusing to fetch a private address: %s" % host)
    return u

class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)  # never follow a redirect into the local network
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def _open(url, accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"):
    check_url(url)
    opener = urllib.request.build_opener(_SafeRedirect())
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    return opener.open(req, timeout=TIMEOUT)

def _charset(ctype, head):
    m = re.search(r"charset=[\"']?([\w.-]+)", ctype or "", re.I)
    if not m and head:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w.-]+)", head, re.I)
        if m: return m.group(1).decode("ascii", "ignore")
    name = m.group(1) if m else "utf-8"
    try:
        codecs.lookup(name); return name
    except LookupError:
        return "utf-8"

def _read_capped(r):
    raw = r.read(MAX_PAGE + 1)
    if len(raw) > MAX_PAGE:
        raise ValueError("page is larger than 5 MB")
    return raw

def fetch_url(url):
    """GET a recipe page (15 s timeout, 5 MB cap). Raises ValueError for unsafe URLs or oversized pages."""
    with _open(url) as r:
        ctype = r.headers.get("Content-Type") or ""
        raw = _read_capped(r)
    return raw.decode(_charset(ctype, raw[:2048]), "replace")

def fetch_json(url, params=None):
    """GET a JSON API (MediaWiki, Open Food Facts style). Same safety and size cap as fetch_url."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    with _open(url, accept="application/json,text/javascript;q=0.9,*/*;q=0.8") as r:
        ctype = r.headers.get("Content-Type") or ""
        raw = _read_capped(r)
    return json.loads(raw.decode(_charset(ctype, raw[:2048]), "replace"))

# ---------------------------------------------------------------- legacy image saver

def download_image(url, data_dir, recipe_id):
    """Save a recipe image under DATA_DIR/images. Returns '/img/<file>' or None (jpg/png/webp only, 3 MB cap)."""
    try:
        check_url(url)
    except ValueError:
        return None
    try:
        with _open(url, accept="image/*") as r:
            raw = r.read(MAX_IMAGE + 1)
    except (OSError, ValueError):
        return None
    if len(raw) > MAX_IMAGE:
        return None
    ext = _image_ext(raw)
    if not ext:
        return None
    key = re.sub(r"[^A-Za-z0-9_-]", "", str(recipe_id)) or "recipe"
    name = "%s-%s.%s" % (key, hashlib.md5(raw).hexdigest()[:8], ext)
    folder = pathlib.Path(data_dir) / "images"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(raw)
    return "/img/" + name

def _image_ext(raw):
    if raw.startswith(b"\xff\xd8\xff"): return "jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"): return "png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP": return "webp"
    return None

# ---------------------------------------------------------------- text extraction

_BLOCK = {"address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "fieldset", "figcaption", "figure",
          "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
          "section", "table", "td", "th", "tr", "ul"}

def _text(node, skip=()):
    """Visible text of a soup node with block elements turned into line breaks."""
    parts = []
    def walk(x):
        for c in getattr(x, "children", []):
            if type(c) is NavigableString:   # plain text only: comments, doctype and declarations are not content
                parts.append(c)
            elif not isinstance(c, str) and c.name not in skip:
                if c.name in _BLOCK: parts.append("\n")
                walk(c)
                if c.name in _BLOCK: parts.append("\n")
    walk(node)
    t = "".join(parts)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()

def _page_text(soup):
    """The page's readable text: chrome, scripts and forms dropped (the LLM fallback and text heuristic use it)."""
    return _text(soup, skip=("script", "style", "noscript", "template", "nav", "footer", "aside", "form", "svg"))

# ---------------------------------------------------------------- shared cleaning

_TAG_RE = re.compile(r"<[^>]*>")

def _clean(v, keep_lines=False):
    """Plain text from a schema value: tags stripped, entities decoded, whitespace tidied."""
    if v is None: return ""
    if isinstance(v, (int, float)): return str(v)
    if isinstance(v, dict): return _clean(v.get("text") or v.get("name") or v.get("value") or "", keep_lines)
    if isinstance(v, list): return " ".join(x for x in (_clean(i, keep_lines) for i in v) if x)
    s = str(v)
    if keep_lines:
        s = re.sub(r"(?i)<br\s*/?>|</p\s*>|</li\s*>|</div\s*>|</h[1-6]\s*>", "\n", s)
    s = htmlmod.unescape(_TAG_RE.sub(" ", s))
    if keep_lines:
        s = re.sub(r"[ \t]+", " ", s)
        s = re.sub(r" *\n *", "\n", s)
        return "\n".join(x for x in (l.strip() for l in s.splitlines()) if x)
    return re.sub(r"\s+", " ", s).strip()

def _as_list(v):
    if v is None: return []
    return v if isinstance(v, list) else [v]

def _absolute(base_url, src):
    url = urllib.parse.urljoin(base_url or "", (src or "").strip())
    return url if urllib.parse.urlsplit(url).scheme in ("http", "https") else None

# ---------------------------------------------------------------- schema values

def parse_duration(v):
    """'PT1H15M' / '1 hour 15 min' / 30 -> minutes (int), None when there is no usable time."""
    if v is None: return None
    if isinstance(v, (int, float)): return int(v) if v > 0 else None
    s = str(v).strip()
    if not s: return None
    m = re.match(r"^P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$", s, re.I)
    if m:
        days, hours, mins, secs = (float(x) if x else 0.0 for x in m.groups())
        total = days * 1440 + hours * 60 + mins + secs / 60
        return int(round(total)) if total > 0 else None
    found = re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", s, re.I)
    if found:
        total = sum(float(n) * (60 if u.lower().startswith("h") else 1) for n, u in found)
        return int(round(total)) if total > 0 else None
    m = re.search(r"\d+(?:\.\d+)?", s)
    return int(float(m.group())) if m else None

def parse_yield(v):
    """recipeYield: 4, '4 servings', ['6 servings'] -> 4.0 / 6.0. None when empty."""
    if v is None: return None
    if isinstance(v, (int, float)): return float(v) if v > 0 else None
    if isinstance(v, list):
        for x in v:
            n = parse_yield(x)
            if n: return n
        return None
    m = re.search(r"\d+(?:\.\d+)?", _clean(v))
    return float(m.group()) if m else None

def _number(v):
    m = re.search(r"-?\d+(?:\.\d+)?", str(v if v is not None else ""))
    return float(m.group()) if m else None

def _is_recipe_type(t):
    for x in _as_list(t):
        if str(x).rstrip("/").rsplit("/", 1)[-1].lower() == "recipe": return True
    return False

def _walk_json(obj):
    if isinstance(obj, list):
        for x in obj: yield from _walk_json(x)
    elif isinstance(obj, dict):
        yield obj
        for v in obj.values():
            if isinstance(v, (dict, list)): yield from _walk_json(v)

def _jsonld_recipe(soup):
    """The first schema.org Recipe object in the page's JSON-LD (handles @graph, arrays and @type lists)."""
    for n in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = (n.string or n.get_text() or "").strip()
        if not raw: continue
        try: obj = json.loads(raw)
        except ValueError: continue  # broken markup on real pages is common; just move on
        for d in _walk_json(obj):
            if _is_recipe_type(d.get("@type")): return d
    return None

def _image_list(v):
    """All image urls of a schema image value, largest first when width/height are given."""
    found = []
    def walk(x, area):
        if isinstance(x, str):
            u = x.strip()
            if u and u not in [f[1] for f in found]: found.append((area, u))
        elif isinstance(x, list):
            for i in x: walk(i, area)
        elif isinstance(x, dict):
            w, h = _number(x.get("width")), _number(x.get("height"))
            walk(x.get("url") or x.get("contentUrl") or x.get("image"), (w or 0) * (h or 0))
    walk(v, 0)
    found.sort(key=lambda f: -f[0])  # stable: equal areas keep the order the page gave
    return [u for _, u in found]

def _names(v):
    out = []
    for x in _as_list(v):
        for part in re.split(r"[,;|]", _clean(x)):
            part = part.strip()
            if part and part not in out: out.append(part)
    return out

def _nutrition(v):
    if not isinstance(v, dict): return {}
    out = {}
    for k, val in v.items():
        if str(k).startswith("@"): continue
        s = _clean(val)
        if s: out[str(k).lower()] = s
    return out

def _author(v):
    if isinstance(v, dict): return _clean(v.get("name") or v.get("@id"))
    if isinstance(v, list): return ", ".join(x for x in (_author(i) for i in v) if x)
    return re.sub(r"^by\s+", "", _clean(v), flags=re.I)

def _diet(v):
    out = []
    for x in _as_list(v):
        s = re.sub(r"Diet$", "", _clean(x).rsplit("/", 1)[-1]).strip()
        if s and s not in out: out.append(s)
    return out

def _ingredient(x):
    p = ing.parse_ingredient(_clean(x))
    return {"qty": p["qty"], "unit": p["unit"], "name": p["name"], "note": p["note"], "raw": p["raw"], "group": ""}

def _split_steps(text):
    lines = [l.strip() for l in str(text).splitlines() if l.strip()]
    return lines or [str(text).strip()]

def _instructions(v):
    out = []
    def walk(x):
        if x is None: return
        if isinstance(x, str):
            out.extend(_split_steps(_clean(x, keep_lines=True)))
        elif isinstance(x, list):
            for y in x: walk(y)
        elif isinstance(x, dict):
            typ = x.get("@type"); types = typ if isinstance(typ, list) else [typ]
            items = x.get("itemListElement")
            if items is not None and ("HowToSection" in types or not x.get("text")):
                name = _clean(x.get("name"))
                if name: out.append(name)
                for y in _as_list(items): walk(y)
            else:
                text = _clean(x.get("text") or x.get("name"), keep_lines=True)
                if text: out.extend(_split_steps(text))
                elif items is not None:
                    for y in _as_list(items): walk(y)
    walk(v)
    return [s for s in out if s]

def _from_schema(d):
    """A schema.org Recipe (JSON-LD or microdata) -> our recipe fields."""
    d = d or {}
    images = _image_list(d.get("image"))
    prep, cook = parse_duration(d.get("prepTime")), parse_duration(d.get("cookTime"))
    total = parse_duration(d.get("totalTime"))
    if total is None and (prep is not None or cook is not None):
        total = (prep or 0) + (cook or 0)
    rating = _number((d.get("aggregateRating") or {}).get("ratingValue")) if isinstance(d.get("aggregateRating"), dict) else None
    return {
        "title": _clean(d.get("name")),
        "description": _clean(d.get("description")),
        "servings": parse_yield(d.get("recipeYield")),
        "yield_text": _clean(d.get("recipeYield")),
        "prep_min": prep, "cook_min": cook, "total_min": total,
        "image_url": images[0] if images else "", "_images": images,
        "ingredients": [_ingredient(x) for x in _as_list(d.get("recipeIngredient")) if _clean(x)],
        "steps": _instructions(d.get("recipeInstructions")),
        "tags": _names(d.get("keywords")),
        "categories": _names(d.get("recipeCategory")) + _names(d.get("recipeCuisine")),
        "nutrition": _nutrition(d.get("nutrition")),
        "author": _author(d.get("author")),
        "cuisine": ", ".join(_names(d.get("recipeCuisine"))),
        "diet": _diet(d.get("suitableForDiet")),
        "rating": max(0.0, min(5.0, rating)) if rating is not None else 0,
    }

# ---------------------------------------------------------------- microdata

def _microdata_recipe(soup):
    """itemprop metadata of the first itemscope Recipe block, shaped like a schema.org dict."""
    scope = soup.find(attrs={"itemscope": True, "itemtype": re.compile(r"recipe", re.I)})
    if scope is None: return None
    def props(name):
        found = []
        for n in scope.find_all(attrs={"itemprop": True}):
            if name not in [p.lower() for p in (n.get("itemprop") or "").split()]: continue
            p, nested = n.parent, False
            while p is not None and p is not scope:  # a container and its children both carry the itemprop
                if name in [x.lower() for x in (p.get("itemprop") or "").split()]: nested = True; break
                p = p.parent
            if not nested: found.append(n)
        return found
    def val(n):
        if n.name == "meta": return n.get("content") or ""
        if n.name in ("img", "audio", "video", "source"): return n.get("src") or ""
        if n.name in ("a", "link"): return n.get("href") or n.get_text(" ", strip=True)
        if n.name == "time": return n.get("datetime") or n.get_text(" ", strip=True)
        return _text(n)
    def first(name):
        ns = props(name)
        return val(ns[0]) if ns else None
    return {"name": first("name"), "description": first("description"), "image": first("image"),
            "recipeYield": first("recipeyield"), "prepTime": first("preptime"), "cookTime": first("cooktime"),
            "totalTime": first("totaltime"), "recipeIngredient": [val(n) for n in props("recipeingredient")],
            "recipeInstructions": [val(n) for n in props("recipeinstructions")], "keywords": first("keywords"),
            "recipeCategory": first("recipecategory"), "recipeCuisine": first("recipecuisine")}

# ---------------------------------------------------------------- WordPress recipe plugins and microformats

_PLUGINS = [
    {"container": ".wprm-recipe-container", "title": ".wprm-recipe-name", "ing": ".wprm-recipe-ingredient", "split_ing": True,
     "steps": ".wprm-recipe-instruction-text", "servings": ".wprm-recipe-servings", "image": ".wprm-recipe-image img",
     "prep": ".wprm-recipe-prep-time", "cook": ".wprm-recipe-cook-time", "total": ".wprm-recipe-total-time",
     "category": ".wprm-recipe-category", "cuisine": ".wprm-recipe-cuisine", "author": ".wprm-recipe-author"},
    {"container": ".tasty-recipes", "title": ".tasty-recipes-title", "ing": ".tasty-recipes-ingredients li",
     "steps": ".tasty-recipes-instructions li", "servings": ".tasty-recipes-yield", "image": ".tasty-recipes-image img",
     "prep": ".tasty-recipes-prep-time", "cook": ".tasty-recipes-cook-time", "total": ".tasty-recipes-total-time",
     "category": ".tasty-recipes-category", "cuisine": ".tasty-recipes-cuisine"},
    {"container": ".mv-create-card, .mv-create", "title": ".mv-create-title", "ing": ".mv-create-ingredients li",
     "steps": ".mv-create-instructions li", "servings": ".mv-create-servings", "image": ".mv-create-image img",
     "prep": ".mv-create-time-prep", "cook": ".mv-create-time-active", "total": ".mv-create-time-total",
     "category": ".mv-create-category"},
]

def _sel_text(node, sel):
    if not sel: return ""
    found = node.select_one(sel)
    return found.get_text(" ", strip=True) if found else ""

def _after_label(text):
    """'Category: Dessert' -> 'Dessert' (plugin markup prefixes its labels)."""
    return re.sub(r"^\s*[A-Za-z ]{2,20}:\s*", "", text or "").strip()

def _wprm_raw(li):
    parts = []
    for cls in ("wprm-recipe-ingredient-amount", "wprm-recipe-ingredient-unit", "wprm-recipe-ingredient-name"):
        el = li.select_one("." + cls)
        if el: parts.append(el.get_text(" ", strip=True))
    return " ".join(p for p in parts if p) or li.get_text(" ", strip=True)

def _plugin_recipe(soup):
    """WPRM / Tasty / Mediavine Create / .recipe-* markup -> recipe fields (None when the page has none)."""
    for spec in _PLUGINS:
        box = soup.select_one(spec["container"])
        if box is None: continue
        ings = [_wprm_raw(li) if spec.get("split_ing") else li.get_text(" ", strip=True) for li in box.select(spec["ing"])]
        rec = {"title": _sel_text(box, spec.get("title")),
               "ingredients": [i for i in (_ingredient_raw(x) for x in ings if x.strip()) if i],
               "steps": [s for s in (_clean(x) for x in (e.get_text(" ", strip=True) for e in box.select(spec["steps"]))) if s],
               "servings": parse_yield(_sel_text(box, spec.get("servings"))),
               "yield_text": _sel_text(box, spec.get("servings")),
               "prep_min": parse_duration(_sel_text(box, spec.get("prep"))),
               "cook_min": parse_duration(_sel_text(box, spec.get("cook"))),
               "total_min": parse_duration(_sel_text(box, spec.get("total"))),
               "categories": [_after_label(_sel_text(box, spec.get("category")))],
               "cuisine": _after_label(_sel_text(box, spec.get("cuisine"))),
               "author": _after_label(_sel_text(box, spec.get("author"))),
               "_images": [img for img in [_image_src(box.select_one(spec["image"])) if spec.get("image") else None] if img]}
        if rec["title"] or rec["ingredients"] or rec["steps"]:
            return rec
    if soup.select_one(".recipe-ingredients, .recipe-instructions, .hrecipe"):
        rec = {"title": _sel_text(soup, ".recipe-title, .recipe-name, h1.fn"),
               "ingredients": [i for i in (_ingredient_raw(li.get_text(" ", strip=True)) for li in soup.select(".recipe-ingredients li")) if i],
               "steps": [s for s in (_clean(li.get_text(" ", strip=True)) for li in soup.select(".recipe-instructions li")) if s],
               "categories": [_clean(x.get_text(" ", strip=True)) for x in soup.select(".recipe-category, .category")][:4],
               "servings": parse_yield(_sel_text(soup, ".recipe-yield, .yield")),
               "_images": [img for img in [_image_src(soup.select_one(".recipe-image img, img.photo"))] if img]}
        if rec["title"] or rec["ingredients"] or rec["steps"]:
            return rec
    return None

def _ingredient_raw(text):
    p = ing.parse_ingredient(text)
    if not p["name"]: return None
    return {"qty": p["qty"], "unit": p["unit"], "name": p["name"], "note": p["note"], "raw": p["raw"], "group": ""}

def _image_src(tag):
    if tag is None: return None
    for key in ("src", "data-src", "data-lazy-src"):
        if tag.get(key): return tag[key]
    return None

# ---------------------------------------------------------------- plain text heuristic

_ING_HEAD = re.compile(r"^(?:ingredients?|you.?ll need|what you.?ll need|shopping list)\b\s*[:\-]?\s*(.*)$", re.I)
_STEP_HEAD = re.compile(r"^(?:instructions?|method|directions?|steps?|preparation|how to (?:make|cook))\b\s*[:\-]?\s*(.*)$", re.I)
_SERVES = re.compile(r"^(?:serves|servings?|yield)\s*[:\-]?\s*(\d+(?:\.\d+)?)\b", re.I)
_TIME = re.compile(r"^(prep(?:aration)?|cook(?:ing)?|total)(?:\s*time)?\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.I)
_BULLET = re.compile(r"^(?:\d+[.)]|[-*•·])\s*(.*)$")

def _add_ing(out, text, group=""):
    i = _ingredient_raw(text)
    if i:
        i["group"] = group
        out.append(i)

def parse_text(text):
    """Pasted recipe text -> recipe draft. Reads Ingredients / Instructions sections, or guesses line by line."""
    title, section, group = "", None, ""
    ingredients, steps, body = [], [], []
    servings = prep = cook = total = None
    cur = ""
    def flush():
        nonlocal cur
        if cur.strip(): steps.append(cur.strip())
        cur = ""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            if section == "steps": flush()
            continue
        if section is None:
            m = _TIME.match(line)
            if m:
                n = float(m.group(2)) * (60 if m.group(3).lower().startswith("h") else 1)
                key = m.group(1).lower()
                if key.startswith("prep"): prep = int(n)
                elif key.startswith("cook"): cook = int(n)
                else: total = int(n)
                continue
            m = _SERVES.match(line)
            if m: servings = float(m.group(1)); continue
        m = _ING_HEAD.match(line)
        if m:
            section, group = "ing", ""
            if m.group(1).strip(): _add_ing(ingredients, m.group(1), group)
            continue
        m = _STEP_HEAD.match(line)
        if m:
            flush(); section = "steps"
            if m.group(1).strip(): cur = m.group(1).strip()
            continue
        if not title and section is None:
            title = re.sub(r"^#+\s*", "", line).strip()
            continue
        if section == "ing":
            m = _BULLET.match(line)
            if not m and line.endswith(":"):
                group = line.rstrip(":").strip(); continue
            _add_ing(ingredients, m.group(1) if m else line, group)
        elif section == "steps":
            m = _BULLET.match(line)
            if m:
                flush(); cur = m.group(1).strip()
            elif cur:
                # a wrapped line continues the step; a finished sentence starts the next one
                if cur.endswith((".", "!", "?")): flush(); cur = line
                else: cur += " " + line
            else:
                cur = line
        else:
            body.append(line)
    flush()
    if not ingredients and not steps:
        for line in body:
            if ing.parse_ingredient(line)["qty"] is not None: _add_ing(ingredients, line)
            else: steps.append(line)
    if total is None and (prep is not None or cook is not None): total = (prep or 0) + (cook or 0)
    return finish_draft({"title": title, "servings": servings, "prep_min": prep, "cook_min": cook, "total_min": total,
                         "ingredients": ingredients, "steps": steps}, infer=False)

# ---------------------------------------------------------------- categories

_SYNONYMS = {
    "main course": "Dinner", "main dish": "Dinner", "entree": "Dinner", "entrée": "Dinner", "supper": "Dinner",
    "dessert": "Dessert", "desserts": "Dessert", "sweets": "Dessert", "sweet": "Dessert",
    "appetizer": "Appetizer", "appetizers": "Appetizer", "starter": "Appetizer", "starters": "Appetizer",
    "side dish": "Side", "sides": "Side", "side": "Side",
    "brunch": "Breakfast", "beverage": "Drink", "beverages": "Drink", "cocktail": "Drink", "cocktails": "Drink",
    "under 30 minutes": "Under 30 minutes",
}
_GENERIC_CRUMB = re.compile(r"^(home|recipes?|all recipes|blog|index|food|kitchen|menu|main|content)$", re.I)

def _title_case(s):
    return " ".join(w[:1].upper() + w[1:] for w in str(s or "").split())

def normalize_categories(values):
    """Title-case, synonym-map and dedupe category names ('main course' -> 'Dinner', 'sweets' -> 'Dessert')."""
    out = []
    if isinstance(values, str): values = [values]
    for v in values or []:
        for part in re.split(r"[,;|]", str(v or "")):
            name = re.sub(r"\s+", " ", part).strip()
            if not name or len(name) > 60: continue
            name = _SYNONYMS.get(name.lower()) or _title_case(name)
            if name.lower() not in [o.lower() for o in out]: out.append(name)
    return out

_MEAT_FISH = ("chicken", "beef", "pork", "bacon", "sausage", "ham", "turkey", "lamb", "fish", "salmon", "tuna",
              "shrimp", "prawn", "anchovy", "gelatin", "meat", "steak", "clam", "mussel", "oyster", "crab", "lobster",
              "duck", "venison", "prosciutto", "chorizo", "pepperoni", "bone broth")
_EGG_DAIRY = ("egg", "eggs", "milk", "butter", "cheese", "cream", "yogurt", "honey", "mayonnaise", "mayo", "parmesan",
              "mozzarella", "feta", "ghee", "buttermilk")
_CUISINES = {
    "Italian": ("italian", "pasta", "spaghetti", "lasagna", "risotto", "marinara", "parmesan", "mozzarella", "basil",
                "oregano", "gnocchi", "pesto", "prosciutto"),
    "Mexican": ("mexican", "tortilla", "taco", "salsa", "jalapeno", "jalapeño", "enchilada", "tamale", "quesadilla",
                "cilantro", "lime", "black beans"),
    "Chinese": ("chinese", "soy sauce", "sesame", "wok", "dumpling", "hoisin", "szechuan", "bok choy"),
    "Indian": ("indian", "curry powder", "garam masala", "turmeric", "paneer", "naan", "dal", "masala", "cardamom"),
    "Thai": ("thai", "fish sauce", "coconut milk", "lemongrass", "peanut sauce", "red curry"),
    "Japanese": ("japanese", "miso", "mirin", "teriyaki", "sushi", "wasabi", "sake", "nori"),
    "Mediterranean": ("mediterranean", "feta", "chickpea", "hummus", "tahini", "tzatziki", "greek", "olives"),
    "American": ("american", "bbq", "burger", "mac and cheese", "cornbread", "hot dog", "ranch", "marshmallow"),
    "French": ("french", "baguette", "croissant", "dijon", "bechamel", "ratatouille", "quiche", "creme fraiche"),
}
_MEALS = [
    ("Salad", r"\bsalads?\b"),
    ("Soup", r"\b(soup|stew|chowder|bisque|broth)\b"),
    ("Dessert", r"\b(cakes?|cookies?|brownies?|pies?|tarts?|pudding|custard|ice cream|dessert|sorbet|candy|fudge|cupcakes?)\b"),
    ("Breakfast", r"\b(breakfast|pancakes?|waffles?|omelets?|omelettes?|french toast|granola|porridge|oatmeal|muffins?)\b"),
    ("Bread", r"\b(bread|buns?|bagels?|biscuits?|dough|focaccia|sourdough)\b"),
    ("Sauce", r"\b(sauce|dressing|gravy|dip|marinade|pesto|salsa)\b"),
    ("Drink", r"\b(drink|cocktail|smoothie|juice|lemonade|sangria|milkshake)\b"),
    ("Snack", r"\b(snack|popcorn|trail mix|hummus|chips?)\b"),
    ("Appetizer", r"\b(appetizers?|starters?)\b"),
]

def _hay(rec):
    parts = [rec.get("title") or ""]
    for i in rec.get("ingredients") or []:
        if isinstance(i, dict): parts += [i.get("name") or "", i.get("raw") or ""]
        else: parts.append(str(i))
    return " " + " ".join(parts).lower() + " "

def _has(hay, word):
    return re.search(r"\b%s\b" % re.escape(word), hay) is not None

def infer_diet(rec):
    """['Vegetarian'] when nothing meaty is listed, plus 'Vegan' when no egg or dairy either."""
    hay = _hay(rec)
    if any(_has(hay, w) for w in _MEAT_FISH): return []
    if any(_has(hay, w) for w in _EGG_DAIRY): return ["Vegetarian"]
    return ["Vegetarian", "Vegan"]

def infer_categories(rec):
    """Rules classifier: meal type, then cuisine by keyword score, then a quick time tag."""
    hay = _hay(rec)
    out = []
    for name, pattern in _MEALS:
        if re.search(pattern, hay): out.append(name); break
    else:
        out.append("Dinner")
    scores = {c: sum(1 for w in words if _has(hay, w)) for c, words in _CUISINES.items()}
    best = max(scores, key=scores.get) if scores else None
    if best and scores[best] >= 2: out.append(best)
    total = rec.get("total_min")
    if total and total <= 30: out.append("Under 30 minutes")
    return normalize_categories(out)

def _category_hints(soup):
    """Categories hinted by rel=tag links and breadcrumbs (page chrome is filtered out)."""
    names = []
    for a in soup.select("a[rel~=tag]"):
        names.append(a.get_text(" ", strip=True))
    for a in soup.select("nav[aria-label*=breadcrumb i] a, .breadcrumb a, .breadcrumbs a, [class*=breadcrumb] a, "
                         "ol[itemtype*=BreadcrumbList] a, [itemprop=itemListElement] a"):
        names.append(a.get_text(" ", strip=True))
    return normalize_categories([n for n in names if not _GENERIC_CRUMB.match(n)])[:6]

# ---------------------------------------------------------------- page hints

def _meta_content(soup, names):
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"): return tag["content"]
    return ""

def _page_title(text):
    """'Best Banana Bread | Example Kitchen' -> 'Best Banana Bread'."""
    for sep in (" | ", " – ", " — ", " - ", " · ", " :: "):
        if sep in text:
            first = text.split(sep, 1)[0].strip()
            if first: return first
    return text.strip()

def _chrome_title(soup):
    """The page's own heading: h1 when there is one, else the <title> without its site suffix."""
    h1 = soup.find("h1")
    if h1:
        t = _clean(h1.get_text(" ", strip=True))
        if t: return t
    return _page_title(_clean(soup.title.get_text(" ", strip=True))) if soup.title else ""

def _host(url):
    return re.sub(r"^www\.", "", urllib.parse.urlsplit(url or "").hostname or "")

def _hints(soup, rec, url):
    """Fill title/description/site name/category hints from the page chrome (only where still empty)."""
    if not rec.get("title") and soup.title:
        rec["title"] = _page_title(_clean(soup.title.get_text(" ", strip=True)))
    if not rec.get("description"):
        rec["description"] = _clean(_meta_content(soup, ("description", "og:description", "twitter:description")))
    if not rec.get("source_name"):
        rec["source_name"] = _clean(_meta_content(soup, ("og:site_name",))) or _host(url)
    if not rec.get("categories"):
        rec["categories"] = _category_hints(soup)

# ---------------------------------------------------------------- photos

def image_candidates(html, url="", schema_images=None):
    """Lead image candidates in contract order: JSON-LD, og:image, twitter:image, then article images.
    Returns [(source, absolute url, credit)]."""
    soup = BeautifulSoup(html or "", "lxml")
    out = []
    def add(source, src):
        u = _absolute(url, src)
        if u and u not in [x[1] for x in out]: out.append((source, u, ""))
    for u in schema_images or []: add("jsonld", u)
    add("og", _meta_content(soup, ("og:image", "og:image:url", "og:image:secure_url")))
    add("twitter", _meta_content(soup, ("twitter:image", "twitter:image:src")))
    try:
        from . import images  # another lane owns it; imported here so this module loads without it
        for u in images.article_images(html, url): add("article", u)
    except Exception:
        pass
    return out

def save_photo(draft, data_dir, name):
    """Download the best lead image locally (never a hotlink) and record it on the draft.
    Order: the draft's candidates, then Wikimedia Commons for the title. -> True when one was stored."""
    from . import images
    draft.setdefault("photo", False)
    for source, url, credit in draft.pop("_candidates", None) or []:
        res = images.download_and_store(url, data_dir, "recipes", name)
        if res:
            draft["image_url"] = res["url"]
            draft["photo"] = True
            if credit: draft["image_credit"] = credit
            return True
    found = images.commons_image(draft.get("title") or "")
    if found:
        res = images.download_and_store(found["url"], data_dir, "recipes", name)
        if res:
            draft["image_url"] = res["url"]
            draft["image_credit"] = found.get("credit") or ""
            draft["photo"] = True
            return True
    draft.setdefault("warnings", []).append("no photo could be saved")
    return False

# ---------------------------------------------------------------- optional LLM fallback

_LLM_SYSTEM = ("You read a web page and return the recipe it contains. Answer with ONE JSON object and nothing else: "
               '{"title": str, "description": str, "servings": number|null, "prep_min": int|null, "cook_min": int|null, '
               '"total_min": int|null, "ingredients": [str], "steps": [str], "tags": [str], "categories": [str], '
               '"cuisine": str, "author": str, "nutrition": {str: str}}. Use null or [] when unknown. '
               'The page often has a long story before the recipe: skip it, keep only the recipe. Copy ingredient lines and steps as written. '
               'If the page contains no recipe, answer with an empty ingredients list. The page title is given first; use it as the title when the recipe text has none.')

def _strip_fence(text):
    text = (text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text

def _post_json(url, payload, key="", timeout=None):
    """POST a JSON body. Kept separate so tests can stub the LLM call."""
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if key: headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as r:
        return json.loads(r.read(MAX_PAGE).decode("utf-8", "replace"))

def _recipe_window(text, limit=12000):
    """The part of the page text to send to the LLM: bloggers put a long story first, so start just before the
    first 'Ingredients' heading instead of at the top."""
    text = text or ""
    if len(text) <= limit: return text
    m = re.search(r"(?im)^\W*(?:ingredients?|what you.?ll need|you will need)\b", text)
    start = max(0, m.start() - 600) if m else 0
    return text[start:start + limit]


def llm_parse(markdown, cfg, title=""):
    """Optional last resort: ask an OpenAI-compatible endpoint for the recipe JSON. None when off or on any error.
    The endpoint is operator config (often a local address), so it is not run through check_url."""
    cfg = cfg or {}
    base, model = (cfg.get("LLM_BASE") or "").rstrip("/"), cfg.get("LLM_MODEL") or ""
    if not base or not model: return None
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    try: timeout = int(cfg.get("LLM_TIMEOUT") or 60)
    except ValueError: timeout = 60
    obj = None
    for m in [x.strip() for x in model.split(",") if x.strip()]:   # several models: the first usable answer wins
        payload = {"model": m, "temperature": 0,
                   "messages": [{"role": "system", "content": _LLM_SYSTEM},
                                {"role": "user", "content": ("Page title: %s\n\n" % title if title else "") + _recipe_window(markdown)}]}
        try:
            data = _post_json(url, payload, cfg.get("LLM_KEY") or "", timeout)
            cand = json.loads(_strip_fence(data["choices"][0]["message"]["content"]))
        except Exception:   # off by default; any problem (no key, no server, junk answer) tries the next model
            continue
        if isinstance(cand, dict) and _as_list(cand.get("ingredients")):
            obj = cand
            break
    if obj is None: return None
    if not _clean(obj.get("title")): obj["title"] = title
    if not isinstance(obj, dict): return None
    rec = {"title": _clean(obj.get("title")), "description": _clean(obj.get("description")),
           "servings": parse_yield(obj.get("servings")), "prep_min": parse_duration(obj.get("prep_min")),
           "cook_min": parse_duration(obj.get("cook_min")), "total_min": parse_duration(obj.get("total_min")),
           "ingredients": [_ingredient(x) for x in _as_list(obj.get("ingredients")) if _clean(x)],
           "steps": [_clean(x) for x in _as_list(obj.get("steps")) if _clean(x)],
           "tags": [_clean(x) for x in _as_list(obj.get("tags")) if _clean(x)],
           "categories": [_clean(x) for x in _as_list(obj.get("categories")) if _clean(x)],
           "cuisine": _clean(obj.get("cuisine")), "author": _clean(obj.get("author")),
           "nutrition": _nutrition(obj.get("nutrition"))}
    return rec

# ---------------------------------------------------------------- finishing

_DEFAULTS = {"title": "", "description": "", "servings": 4, "prep_min": None, "cook_min": None, "total_min": None,
             "source_url": "", "image_url": "", "steps": [], "ingredients": [], "tags": [], "categories": [],
             "rating": 0, "favorite": 0, "notes": "", "nutrition": {}, "author": "", "cuisine": "", "yield_text": "",
             "diet": [], "source_name": "", "image_credit": "", "method": "", "warnings": [], "photo": False}

def _finish(rec):
    out = dict(_DEFAULTS)
    out["warnings"] = list((rec or {}).get("warnings") or [])
    for k, v in (rec or {}).items():
        if k in out and v not in (None, "", []): out[k] = v
    if not out["servings"]: out["servings"] = 4
    if not out["total_min"] and (out["prep_min"] or out["cook_min"]):
        out["total_min"] = (out["prep_min"] or 0) + (out["cook_min"] or 0)
    out["steps"] = [s for s in out["steps"] if s]
    out["ingredients"] = [i for i in out["ingredients"] if i.get("name")]
    return out

def finish_draft(rec, url="", infer=True):
    """Full draft: defaults, source url, normalized categories, inferred diet and warnings."""
    rec = dict(rec or {})
    if url: rec["source_url"] = url
    cuisines = normalize_categories(re.split(r"[,;|]", rec.get("cuisine") or ""))
    rec["categories"] = normalize_categories((rec.get("categories") or []) + cuisines)
    rec["ingredients"] = [i if isinstance(i, dict) else _ingredient_raw(str(i)) for i in rec.get("ingredients") or []]
    rec["ingredients"] = [i for i in rec["ingredients"] if i]
    if not rec.get("diet"): rec["diet"] = infer_diet(rec)
    out = _finish(rec)
    if not out["title"]: out["warnings"].append("no title found on the page")
    if not out["ingredients"]: out["warnings"].append("no ingredients found")
    if not out["steps"]: out["warnings"].append("no instructions found")
    if infer and not out["categories"]:
        out["categories"] = infer_categories(out)
        if out["categories"]: out["warnings"].append("categories inferred from the recipe")
    return out

def _merge(rec, extra):
    """Fill rec's empty keys from extra (earlier parsers win)."""
    if not rec: return dict(extra or {})
    for k, v in (extra or {}).items():
        if not rec.get(k): rec[k] = v
    return rec

def _complete(rec):
    return bool(rec and rec.get("title") and (rec.get("ingredients") or rec.get("steps")))

# ---------------------------------------------------------------- entry point

def parse_html(html_text, url="", cfg=None):
    """Page HTML -> recipe draft. Order: JSON-LD, microdata, WordPress plugins, text heuristic, optional LLM."""
    soup = BeautifulSoup(html_text or "", "lxml")
    rec, method = {}, ""
    data = _jsonld_recipe(soup)
    if data:
        rec, method = _from_schema(data), "jsonld"
    if not _complete(rec):
        data = _microdata_recipe(soup)
        if data:
            part = _from_schema(data)
            if not rec.get("title") and part.get("title"): method = method or "microdata"
            rec = _merge(rec, part)
    if not _complete(rec):
        part = _plugin_recipe(soup)
        if part:
            if not rec.get("title") and part.get("title"): method = method or "plugin"
            rec = _merge(rec, part)
    if not _complete(rec):
        part = parse_text(_page_text(soup))
        chrome = _chrome_title(soup)
        if chrome: part["title"] = chrome   # the heading beats a line of page chrome the heuristic mistook for a title
        if not rec.get("title") and part.get("title"): method = method or "text"
        rec = _merge(rec, part)
    _hints(soup, rec, url)
    structured = method in ("jsonld", "microdata", "plugin") and len(rec.get("ingredients") or []) >= 2 and rec.get("steps")
    text = _page_text(soup) if cfg and cfg.get("LLM_BASE") else ""
    if cfg and text and not structured and re.search(r"(?i)ingredient", text):   # weak parse of a page that does look like a recipe
        part = llm_parse(text, cfg, _chrome_title(soup) or "")
        if part:
            for k, v in part.items():   # the LLM read is the only real recipe; it wins over the weak heuristic
                if v not in (None, "", []): rec[k] = v
            method = "llm"
    candidates = image_candidates(html_text, url, rec.get("_images"))
    if url and rec.get("image_url"):
        rec["image_url"] = urllib.parse.urljoin(url, rec["image_url"])  # relative microdata src -> absolute draft hint
    draft = finish_draft(rec, url=url)
    draft["method"] = method or "text"
    draft["_candidates"] = candidates
    return draft
