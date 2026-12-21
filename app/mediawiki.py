"""MediaWiki import: detect a wiki URL, talk to its API, and read recipe pages (Wikibooks Cookbook style).

Modelled on cardkit/cardkit/build/lore.py (mw_api, category_titles, wiki_text) but rewritten for recipes:
the API is the single source (parse text, categories, images, displaytitle) and the page is read as
Ingredients / Procedure sections. Every network call goes through mw_get, so tests monkeypatch it.
"""
import re, urllib.parse

from bs4 import BeautifulSoup

from . import scraper
from .ingredients import parse_ingredient

# Categories that describe the wiki's bookkeeping, not the food.
_MAINTENANCE = re.compile(r"(needing|without|stub|maintenance|cleanup|pages (with|using)|articles (with|using)|"
                          r"candidates for|requested|underconstruction|incomplete|imported|uncategorized)", re.I)
_SKIP_TITLE = re.compile(r"^(category:|cookbook:recipes\b|.*\blist of\b)", re.I)
_HEAD_ING = re.compile(r"^ingredients?\b", re.I)
_HEAD_STEPS = re.compile(r"^(procedure|directions?|method|instructions?|preparation|steps?)\b", re.I)
_HEAD_OTHER = re.compile(r"^(notes?|variations?|tips?|see also|references|external links|gallery|nutrition|"
                         r"equipment|tools|comments?|history)\b", re.I)
_SUMMARY_KEYS = {"servings", "time", "difficulty", "category"}


def is_wiki_url(url):
    u = urllib.parse.urlsplit(url or "")
    return u.scheme in ("http", "https") and "/wiki/" in u.path


def wiki_title(url):
    """'Cookbook:Banana_Bread' from a /wiki/ URL (unquoted, spaces kept as underscores)."""
    path = urllib.parse.urlsplit(url or "").path
    return urllib.parse.unquote(path.split("/wiki/", 1)[1]) if "/wiki/" in path else ""


def api_candidates(url):
    p = urllib.parse.urlsplit(url or "")
    base = "%s://%s" % (p.scheme, p.netloc)
    return [base + "/api.php", base + "/w/api.php"]


def page_url(api, title):
    """The /wiki/ URL of a page on the same site as an api.php URL."""
    p = urllib.parse.urlsplit(api)
    return urllib.parse.urlunsplit((p.scheme, p.netloc, "/wiki/" + urllib.parse.quote(title.replace(" ", "_"), safe=":_()/-"),
                                    "", ""))


def mw_get(api, params):
    """One API request (the single network door; tests monkeypatch this)."""
    params = dict(params)
    params.setdefault("format", "json")
    return scraper.fetch_json(api, params)


def site_info(api):
    """The siteinfo 'general' block, or None when the host is not a MediaWiki."""
    try:
        data = mw_get(api, {"action": "query", "meta": "siteinfo"})
    except Exception:  # any network/JSON problem just means "not a wiki we can read"
        return None
    return ((data or {}).get("query") or {}).get("general")


def detect(url):
    """(api, title) for a readable MediaWiki page URL, else (None, None). Tries /api.php then /w/api.php."""
    if not is_wiki_url(url):
        return None, None
    for api in api_candidates(url):
        if site_info(api):
            return api, wiki_title(url)
    return None, None


def page(api, title):
    """The parse result for a page: text, wikitext, categories, images, displaytitle."""
    data = mw_get(api, {"action": "parse", "page": title, "prop": "text|wikitext|categories|images|displaytitle",
                        "redirects": "1"})
    result = (data or {}).get("parse")
    if not result:
        raise ValueError("not a wiki page: %s" % title)
    return result


def page_image(api, title):
    """The lead image of a page (pageimages original, else thumbnail), absolute URL or None."""
    data = mw_get(api, {"action": "query", "prop": "pageimages", "piprop": "original|thumbnail",
                        "pithumbsize": "1000", "titles": title})
    for p in (((data or {}).get("query") or {}).get("pages") or {}).values():
        for key in ("original", "thumbnail"):
            src = (p.get(key) or {}).get("source")
            if src:
                return src
    return None


def category_titles(api, title, limit=25):
    """Member page titles of a Category: page, following cmcontinue, at most `limit`."""
    titles, cont = [], {}
    while len(titles) < limit:
        params = {"action": "query", "list": "categorymembers", "cmtitle": title, "cmlimit": "50", "cmtype": "page"}
        params.update(cont)
        data = mw_get(api, params) or {}
        for m in ((data.get("query") or {}).get("categorymembers") or []):
            t = m.get("title") or ""
            if not t or _SKIP_TITLE.match(t):
                continue
            titles.append(t)
            if len(titles) >= limit:
                break
        cont = {"cmcontinue": data["continue"]["cmcontinue"]} if data.get("continue") else {}
        if not cont:
            break
    return titles


def recipe(url, api=None, title=None):
    """A full draft from a wiki recipe page: parse via the API, categories, lead image, site name.
    Pass api/title when the caller already detected them (saves a siteinfo round trip)."""
    if not api:
        api, title = detect(url)
    if not api:
        raise ValueError("not a MediaWiki site: %s" % url)
    info = site_info(api) or {}
    parsed = page(api, title)
    lead = page_image(api, title)
    return from_parse(parsed, url=url, site_name=info.get("sitename") or urllib.parse.urlsplit(url).netloc,
                      lead_image=lead)


def from_parse(parsed, url="", site_name="", lead_image=None):
    """A recipe draft from one action=parse result (pure: no network)."""
    html = ((parsed.get("text") or {}).get("*") or "")
    title = _page_title(parsed)
    draft = parse_wiki_html(html, title=title, categories=parsed.get("categories"), lead_image=lead_image,
                            source_name=site_name, source_url=url)
    return draft


# ---------------------------------------------------------------- HTML reading

def _page_title(parsed):
    shown = parsed.get("displaytitle") or parsed.get("title") or ""
    text = BeautifulSoup(shown, "lxml").get_text(" ", strip=True) or shown
    return _strip_namespace(text) or "Untitled"


def _strip_namespace(title):
    return re.sub(r"^(cookbook|recipes?|recipe)\s*:\s*", "", title or "", flags=re.I).strip()


def _wiki_clean(text):
    text = re.sub(r"\[\s*(edit|\d+)\s*\]", "", text or "")
    return re.sub(r"\s+", " ", text.replace("\u200b", "")).strip()


def _head_text(head):
    return _wiki_clean(head.get_text(" ", strip=True))


def _section_kind(text):
    if _HEAD_ING.match(text):
        return "ing"
    if _HEAD_STEPS.match(text):
        return "steps"
    if _HEAD_OTHER.match(text):
        return "other"
    return None


def _lines(node):
    """Text lines of one content block: list items, definition terms, paragraphs or preformatted text."""
    if node.name in ("ul", "ol"):
        return [_wiki_clean(li.get_text(" ", strip=True)) for li in node.find_all("li")]
    if node.name == "dl":
        return [_wiki_clean(x.get_text(" ", strip=True)) for x in node.find_all(["dt", "dd"])]
    if node.name == "pre":
        return [_wiki_clean(l) for l in node.get_text("\n").splitlines()]
    if node.name in ("p", "div", "table"):
        items = [_wiki_clean(li.get_text(" ", strip=True)) for li in node.find_all("li")]
        return items or [_wiki_clean(node.get_text(" ", strip=True))]
    return []


def _sections(soup):
    """[(kind, [(group, line), ...])] for each Ingredients / Procedure section of a wiki page."""
    out = []
    for head in soup.find_all(re.compile(r"^h[1-6]$")):
        kind = _section_kind(_head_text(head))
        if kind not in ("ing", "steps"):   # notes, variations, references... are not ingredients or steps
            continue
        rows, group = [], ""
        for sib in head.find_next_siblings():
            if sib.name and re.fullmatch(r"h[1-6]", sib.name):
                if sib.name in ("h1", "h2") or _section_kind(_head_text(sib)):
                    break
                group = _wiki_clean(sib.get_text(" ", strip=True)).rstrip(":")  # "For the sauce" inside a section
                continue
            for line in _lines(sib):
                if line:
                    rows.append((group, line))
        if rows:
            out.append((kind, rows))
    return out


def _table_pairs(table):
    """Key/value rows of a wiki table, or a header row zipped with the row under it."""
    rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])] for tr in table.find_all("tr")]
    rows = [r for r in rows if r]
    pairs = {}
    for r in rows:
        if len(r) >= 2:
            pairs.setdefault(r[0].lower().rstrip(":"), r[1])
    if not pairs and rows and rows[0] and len(rows) > 1:
        pairs = {h.lower().rstrip(":"): v for h, v in zip(rows[0], rows[1]) if v}
    return pairs


def _summary(soup):
    """Servings / time / difficulty / category from the recipe summary table (or infobox)."""
    out = {}
    for table in soup.find_all("table"):
        for key, value in _table_pairs(table).items():
            if key in _SUMMARY_KEYS:
                out.setdefault(key, value)
    return out


def _image_candidates(html, base_url, lead):
    """Lead image first, then the page's own content images (largest first)."""
    out = []
    if lead:
        out.append(("mediawiki", lead, ""))
    try:
        from . import images
        for url in images.article_images(html, base_url):
            if not any(url == u for _, u, _ in out):
                out.append(("article", url, ""))
    except Exception:  # images is another lane's module; a missing/broken one never fails an import
        pass
    return out


def parse_wiki_html(html, title="", categories=None, lead_image=None, source_name="", source_url=""):
    """Wiki page HTML -> recipe draft. Reads the Ingredients / Procedure sections and the summary table."""
    soup = BeautifulSoup(html or "", "lxml")
    for junk in soup.select("script,style,.mw-editsection,.toc,.navbox,.metadata,#toc,.reference"):
        junk.decompose()
    ingredients, steps = [], []
    for kind, rows in _sections(soup):
        for group, line in rows:
            if kind == "ing":
                p = parse_ingredient(line)
                if p["name"]:
                    ingredients.append({"qty": p["qty"], "unit": p["unit"], "name": p["name"], "note": p["note"],
                                        "raw": p["raw"], "group": group})
            else:
                steps.append(line)
    summary = _summary(soup)
    cats = wiki_categories(categories)
    if summary.get("category"):
        cats += wiki_categories([{"category": summary["category"]}])
    rec = {"title": _strip_namespace(title), "ingredients": ingredients, "steps": steps,
           "servings": scraper.parse_yield(summary.get("servings")), "yield_text": summary.get("servings") or "",
           "total_min": scraper.parse_duration(summary.get("time")), "categories": cats,
           "source_name": source_name, "source_url": source_url}
    draft = scraper.finish_draft(rec, url=source_url)
    draft["method"] = "mediawiki"
    draft["_candidates"] = _image_candidates(html, source_url, lead_image)
    return draft


def wiki_categories(raw):
    """API categories -> display names: hidden/maintenance ones dropped, namespace and 'recipes' suffix removed."""
    out = []
    for c in raw or []:
        if isinstance(c, dict):
            if "hidden" in c:
                continue
            name = c.get("category") or ""
        else:
            name = str(c)
        name = name.split(":", 1)[-1]
        if _MAINTENANCE.search(name) or name.lower() == "recipes":
            continue
        name = re.sub(r"\s+recipes?$", "", name, flags=re.I).strip()
        if name:
            out.append(name)
    return scraper.normalize_categories(out)
