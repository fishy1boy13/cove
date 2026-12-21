"""Optional: back one person's "My to-do" with an external to-do script (for example a spreadsheet).

Enabled by cfg TODO_SHEET_CMD (path to a script with `list`, `add "title"`, `done ID`) and
TODO_SHEET_USER (the Tailscale login whose personal list it replaces). Everyone else keeps the
built-in list. The script owns the data: this module only lists, adds and ticks through it, and
caches the listing for a few seconds so tab switches stay quick.
"""
import re, subprocess, sys, time

TTL = 20          # seconds a listing stays fresh
RUN_TIMEOUT = 45  # a slow or logged-out backend must not hang the page
WRITE_TIMEOUT = 150  # a write cut off halfway is worse than a slow one
_cache = {}       # cmd -> (time, items)
_LINE = re.compile(r"^(\d+)\. \[open\] (.+)$")


def applies(cfg, user):
    return bool(cfg.get("TODO_SHEET_CMD") and cfg.get("TODO_SHEET_USER")
                and (user or {}).get("name") == cfg["TODO_SHEET_USER"])


def _run(cfg, *args, timeout=RUN_TIMEOUT):
    r = subprocess.run([sys.executable, "-I", cfg["TODO_SHEET_CMD"], *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:200] or "to-do script failed")
    return r.stdout


def list_open(cfg, fresh=False):
    """-> ([{id, content, due}], note). note is '' or a short warning (stale cache / unreachable)."""
    key = cfg["TODO_SHEET_CMD"]
    hit = _cache.get(key)
    if hit and not fresh and time.time() - hit[0] < TTL:
        return hit[1], hit[2]
    out = _run(cfg, "list")
    note = "Google unreachable" if "Google unreachable" in out.split("\n", 1)[0] else ""
    items = []
    for line in out.splitlines()[1:]:
        m = _LINE.match(line.strip())
        if m:
            items.append({"id": m.group(1), "content": m.group(2), "due": None})
    _cache[key] = (time.time(), items, note)
    return items, note


def add(cfg, title):
    out = _run(cfg, "add", title, timeout=WRITE_TIMEOUT)
    _cache.pop(cfg["TODO_SHEET_CMD"], None)
    m = re.match(r"added (\d+)", out.strip())
    return {"id": m.group(1) if m else "", "content": title, "due": None, "queued": not m}


def close(cfg, tid):
    _run(cfg, "done", str(tid), timeout=WRITE_TIMEOUT)
    _cache.pop(cfg["TODO_SHEET_CMD"], None)
