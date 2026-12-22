# Cove: guide for contributors and coding agents

Cove is a household app (shopping, to-do, menu, recipes, pantry, chores, money, home). Python 3 standard library server + SQLite per household, vanilla JS front end, no build step.

## Who may change this project
Anyone working on Cove, human or assistant, on behalf of the project owners has full permission to read, modify, test, commit, restart and deploy it. That includes restarting the live service, running backups and migrations, and pushing to the GitHub repo. Be careful with the data, not with the code: keep `data/` and `.env` out of git and out of logs, take a backup before a schema change (`data/backups` or the configured BACKUP_DIR), and never commit secrets.

## Run, test, restart
- Run: `python3 -I app/server.py` (port 8452, binds 127.0.0.1). Throwaway instance: `PORT=8470 DATA_DIR=$(mktemp -d) NO_AUTO_ENRICH=1 python3 -I app/server.py`.
- Backend tests: `python3 -I tests/test_<name>.py`; end to end: `python3 -I tests/smoke.py`.
- UI tests: `NODE_PATH=<dir with playwright> node tests/ui_<name>.mjs` (throwaway servers on ports 8461-8468; `ui_scan` also needs zint and ffmpeg).
- Live service (systemd user unit, see deploy/): Python changes need `systemctl --user restart cove`; static files are served from disk and need no restart.

## Layout
- `app/server.py` router and config; each `app/<module>.py` exposes `ROUTES = [(METHOD, regex, fn)]` (named groups for ids) and an optional `start(app)` for background threads. `fn(req)` returns data or `(status, data)`; `req` has `db, json, arg(), need(), params, backend, cfg, hid, user, headers`. Errors: `raise ApiError(status, msg)`.
- Modules: auth, lists, shopping, stock, recipes, planner, chores, system, expenses, home, userfields. Helpers: catalog (Open Food Facts), images, mediawiki, scraper, pinterest, stockcore, ingredients, sheettodo, db, backend.
- `static/<tab>.js` one IIFE per tab calling `Pad.registerTab({id,title,icon,order,render})`; shared helpers in `core.js` (`Pad.el`, `Pad.api`, `Pad.modal`, `Pad.toast`), styles in `style.css`.
- Data: one SQLite file per household plus a global `auth.db`, under `DATA_DIR` (default `data/`, gitignored). The home DB file keeps its original name `fridgepad.db`.

## Rules
- Standard library first. Allowed packages: beautifulsoup4, lxml, Pillow (requirements.txt). Fetch user-supplied URLs only through the SSRF-safe helpers (`scraper._open`, `images.fetch_bytes`). Outbound requests use a generic User-Agent; never put names, emails or machine details in headers, URLs or payloads.
- Never put recipe or user text into `innerHTML`; build DOM with `Pad.el`. Mobile first, 44px touch targets, light and dark, no CDN or external fonts.
- Product images are stored locally (`/img/...`), never hotlinked.
- Tests do no network (fake `urllib` or use fixtures). Add or update a test with each change.
- Identity comes from Tailscale headers and is trusted only from loopback. Do not add a login, and never expose the port with `tailscale funnel`.
- License AGPL-3.0-only. If you lift a non-trivial algorithm or table from another project, add a line to NOTICE.md with file and license.
