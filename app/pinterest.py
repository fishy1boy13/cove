"""Pinterest pins and boards as recipe sources. A pin is only a pointer: its source link is the recipe page,
so importing a pin resolves it (widgets.pinterest.com, public, no login) and hands the source page to the
normal scraper. A pin with no usable source falls back to Pinterest's own recipe metadata. Boards list their pins
so you can pick which to import."""
import json, re, urllib.parse
from . import scraper

PIDGETS = "https://widgets.pinterest.com/v3/pidgets/"
_HOST = re.compile(r"(^|\.)pinterest\.[a-z.]+$", re.I)
_PIN = re.compile(r"/pin/(?:[^/?#]*--)?(\d{6,})")
BOARD_LIMIT = 50


def _get(url):
    try: return scraper.fetch_json(url)
    except (ValueError, OSError, json.JSONDecodeError): return None


def classify(url):
    """-> ("pin", id) | ("board", user, board) | None. Short pin.it links are resolved first."""
    url = (url or "").strip()
    if re.fullmatch(r"\d{12,}", url): return ("pin", url)
    try: u = urllib.parse.urlsplit(url)
    except ValueError: return None
    host = (u.hostname or "").lower()
    if host in ("pin.it", "www.pin.it"):
        try:
            with scraper._open(url) as r: final = r.geturl()
        except (ValueError, OSError): return None
        return classify(final) if final != url and "pin.it" not in final else None
    if not _HOST.search(host): return None
    m = _PIN.search(u.path)
    if m: return ("pin", m.group(1))
    parts = [p for p in u.path.split("/") if p]
    if len(parts) >= 2 and parts[0] not in ("pin", "search", "ideas", "today", "business", "_"):
        return ("board", urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1].removesuffix(".rss")))
    return None


def is_pinterest(url):
    try: return bool(_HOST.search((urllib.parse.urlsplit(url).hostname or "").lower())) or "pin.it" in (url or "")[:25]
    except ValueError: return False


def pin_info(pid):
    d = _get(PIDGETS + "pins/info/?pin_ids=" + urllib.parse.quote(str(pid)))
    rows = (d or {}).get("data") or []
    return rows[0] if rows else None


def _image(pin):
    imgs = pin.get("images") or {}
    for k in ("orig", "564x", "474x", "237x", "236x"):
        if imgs.get(k, {}).get("url"): return imgs[k]["url"]
    return ""


def _thumb(pin):
    imgs = pin.get("images") or {}
    for k in ("236x", "237x", "474x", "564x"):
        if imgs.get(k, {}).get("url"): return imgs[k]["url"]
    return ""


def board_pins(user, board, limit=BOARD_LIMIT):
    d = _get(PIDGETS + "boards/%s/%s/pins/" % (urllib.parse.quote(user), urllib.parse.quote(board)))
    pins = ((d or {}).get("data") or {}).get("pins") or []
    out = []
    for p in pins[:limit]:
        meta = p.get("rich_metadata") or {}
        title = (meta.get("title") or (p.get("description") or "").strip().split("\n")[0])[:120]
        out.append({"id": str(p.get("id")), "title": title, "link": p.get("link") or "", "domain": p.get("domain") or "",
                    "thumb": _thumb(p), "recipe": bool(meta.get("recipe")),
                    "url": p.get("link") or "https://www.pinterest.com/pin/%s/" % p.get("id")})
    return out


def fallback_draft(pin):
    """A recipe draft from the pin's own metadata, for pins whose source page cannot be read."""
    meta = pin.get("rich_metadata") or {}
    rec = meta.get("recipe") or {}
    title = (rec.get("name") or meta.get("title") or "").strip()
    if not title: return None
    ings = []
    for g in rec.get("categorized_ingredients") or []:
        for i in g.get("ingredients") or []:
            ings.append(i.get("name") or i.get("text") or "")
    ings = ings or [i if isinstance(i, str) else (i.get("name") or "") for i in rec.get("ingredients") or []]
    steps = [s if isinstance(s, str) else (s.get("text") or "") for s in rec.get("steps") or []]
    times = rec.get("cook_times") or {}
    serves = ((rec.get("servings_summary") or {}).get("serves") or "")
    draft = {"title": title, "description": (pin.get("description") or "").strip()[:600],
             "ingredients": [i for i in ings if i], "steps": [s for s in steps if s],
             "image_url": _image(pin), "image_credit": "Pinterest", "method": "pinterest",
             "source_url": pin.get("link") or "", "source_name": pin.get("domain") or "Pinterest"}
    for key, field in (("prep", "prep_min"), ("cook", "cook_min"), ("total", "total_min")):
        m = (times.get(key) or {}).get("m")
        if m: draft[field] = int(m)
    try: draft["servings"] = float(serves)
    except (TypeError, ValueError): pass
    return draft
