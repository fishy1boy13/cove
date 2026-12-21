# Cove

A self-hosted household app: shared shopping list, to-do lists (one per person plus a shared one), weekly dinner menu, recipes, pantry inventory with barcode scanning, chores, expense splitting, and a home page for batteries, equipment and custom fields. Several households can live in one install.

Python standard library server + SQLite, vanilla-JS installable PWA, no build step and no outside accounts. Linux and Android are the supported targets (any modern browser works).

## Highlights
- Recipes from a URL (JSON-LD, microdata, MediaWiki, plain text), Pinterest pins and followed public boards (daily auto-import), optional LLM fallback for story-heavy pages. Android share target.
- Pantry sorted by type, item and brand, with real product photos, package and serving size and nutrition from Open Food Facts; scan barcodes with the phone camera.
- Recipe-to-shopping-list, pantry-aware, shopping ticks can stock the pantry.
- Identity from Tailscale headers: no PINs or logins. Everything is shared inside a household except each person's own to-do.

## Run
    cp .env.example .env
    python3 -I app/server.py        # http://127.0.0.1:8452

Dependencies: Python 3, `beautifulsoup4`, `lxml`, `Pillow` (see requirements.txt). Deploying on a tailnet: see deploy/README.md.

## Optional configuration (.env)
- `LLM_BASE`, `LLM_MODEL` (comma separated, first usable answer wins), `LLM_KEY`: any OpenAI-compatible endpoint for recipe extraction.
- `TODO_SHEET_CMD`, `TODO_SHEET_USER`: back one person's personal to-do with an external script (see app/sheettodo.py).
- `NO_AUTO_ENRICH=1`: no outbound product lookups (used by tests).

## Develop
See AGENTS.md for the module layout and rules, API.md for the route contract and FEATURES.md for the feature list.

    for t in tests/test_*.py tests/smoke.py; do python3 -I $t; done
    NODE_PATH=<dir with playwright> node tests/ui_lists.mjs     # UI suites: tests/ui_*.mjs

## License
AGPL-3.0-only. See LICENSE and NOTICE.md.
