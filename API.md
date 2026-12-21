# API contract (JSON, all under /api, POST/PUT bodies are application/json)
Errors: `{error: "..."}` with 4xx/5xx. Ids in URLs are integers except task ids (strings). Dates are `YYYY-MM-DD`.

## Lists (app/lists.py, app/shopping.py)  which = shop | todo
- GET  /api/lists/{which} -> {backend:"local", items:[{id,content,due,aisle,aisle_sort}]}  (aisle only for shop; ordered by aisle_sort then content; due-ordered for todo)
- POST /api/lists/{which} {names:["milk","eggs"]} or {content:"x", due?:"2026-12-25"} -> {added:[item,...]}  (shop: names are split by caller; each name becomes one task; skip blanks)
- POST /api/lists/{which}/{id}/close {stock?:bool} -> {ok:true, stocked?:{product_id,name,qty,unit}}  (stock=true on shop parses the text and adds it to stock via stockcore.quick_add)
- GET  /api/aisles -> [{id,name,sort,keywords}] ; PUT /api/aisles [{id?,name,sort,keywords}] replaces the set (keep ids, never delete an aisle that products use: reassign to "Other")
- POST /api/shopping/low -> {added:[...], skipped:[...]}  add products below min_stock (stockcore.low_products) to the shopping list, skipping ones already on it
- POST /api/shopping/add {groups:[{ingredients:[{qty,unit,name}], factor?}], only_missing?:true, source?} -> shopping.add_missing result

## Stock (app/stock.py; data layer is app/stockcore.py)
- GET/POST /api/locations ; PUT/DELETE /api/locations/{id}
- GET /api/products?q=&location=<id>&low=1&expiring=1 -> [{id,name,unit,location_id,location,qty,min_stock,low,next_expiry,expired,expiring_soon,entries,barcode,aisle_id,image_url}]
- POST /api/products {name,unit?,location_id?,min_stock?,default_best_before_days?,aisle_id?,aliases?,barcode?,notes?,image_url?,qty?,best_before?} -> product (qty>0 also purchases)
- GET/PUT/DELETE /api/products/{id}  (GET adds `entries:[{id,qty,best_before,location_id,opened,purchased,price}]` and `log:[...last 30]`)
- GET /api/products/by-barcode/{code} -> {found:true,source:"local",product:{...}} | {found:true,source:"off",draft:{name,image_url,unit?,barcode}} | {found:false}  (OFF = world.openfoodfacts.org, 6 s timeout, any failure -> found:false)
- POST /api/products/{id}/purchase {qty,best_before?,location_id?,price?} ; /consume {qty,spoiled?} ; /open {qty?} ; /transfer {qty,location_id} ; /adjust {qty}  -> product
- POST /api/stock/scan {code, mode:"in"|"out"|"open"|"lookup", qty?:1, best_before?, location_id?} -> one call per scanned barcode, built for rapid-fire scanning.
  Known product: in = purchase (and, if an open shop-list item matches the product by names_match, close it: result has `ticked:true`), out = consume 1 (or qty), open = mark opened; returns {result:"done",action,product,ticked?}.
  `out` with nothing in stock -> {result:"empty",product}. Unknown code -> {result:"unknown",draft:{barcode,name?,image_url?,unit?}} (Open Food Facts fill when reachable). lookup never changes stock.
  Linking: PUT /api/products/{id} {barcode} attaches a code to an existing product, so the next scan is known.
- POST /api/stock/quick-add {text,best_before?,location_id?} -> stockcore.quick_add result
- GET /api/stock/expiring?days=7 -> [{product_id,name,qty,unit,best_before,days_left,location}] (includes already expired, sorted by best_before)
- GET /api/stock/log?product_id=&limit=100 -> [{id,product_id,name,action,qty,ts,note}]

## Recipes (app/recipes.py, app/scraper.py)
Recipe = {id,title,description,servings,prep_min,cook_min,total_min,source_url,image_url,steps:[str],ingredients:[{qty,unit,name,note,raw,group}],tags:[str],categories:[str],rating,favorite,notes,nutrition:{},created,updated}
- GET /api/recipes?q=&tag=&category=&favorite=1&can_make=1&sort=title|recent|rating|time -> [summary: id,title,image_url,tags,categories,rating,favorite,total_min,servings,have,total]  (have/total = ingredients covered by stock; can_make=1 keeps only have==total)
- POST /api/recipes {recipe fields; ingredients may be strings (parsed) or dicts} -> recipe ; GET/PUT/DELETE /api/recipes/{id}
- POST /api/recipes/import {url, save?:bool} -> recipe draft (or saved recipe if save). Fetch with a 15 s timeout, 5 MB cap, only http(s), refuse private/loopback hosts. Parse schema.org Recipe JSON-LD (also inside @graph and arrays), microdata fallback, then a plain-text heuristic. Download the image into DATA_DIR/images and set image_url "/img/<file>".
- POST /api/recipes/import-text {text, save?} -> draft from pasted text (title line, "Ingredients" and "Instructions/Method/Directions" sections, or heuristics)
- GET /api/recipes/{id}/check?servings= -> {servings,factor,have,total,ingredients:[stockcore.check_ingredient result + raw]}
- POST /api/recipes/{id}/shop {servings?,only_missing?:true} -> shopping.add_missing result
- POST /api/recipes/{id}/cook {servings?,meal_plan_id?} -> {used:[...],short:[...],unknown:[...]} consumes stock via stockcore.consume_ingredient; marks the meal_plan row done if given
- POST /api/recipes/{id}/rate {rating:0-5} ; POST /api/recipes/{id}/favorite {favorite:bool} -> recipe
- GET /api/recipes/tags -> {tags:[{name,count}],categories:[{name,count}]}
- GET /api/recipes/export -> {recipes:[...]} ; POST /api/recipes/bulk-import {recipes:[...]} -> {added,skipped}
- Python helpers other modules use: `recipes.get(db, id) -> dict|None`, `recipes.cook(db, id, servings=None, ref="") -> dict`

- All lists (`shop`, `todo` shared, `mine` = the caller's own to-do): close also takes `{at?: ISO time}` (when it was ticked; default now, future times ignored). GET /api/lists/{which}/done -> {items:[{id,content,due,done_at}]}, newest first, done_at in UTC.
- POST /api/lists/{which}/{id}/reopen -> {ok, unstocked?:{product_id,name,qty,unit}}: undo a finish mark. For shop it also removes what is left of the pantry batch that tick added (stock.task_id). 404 when the item is not on the done list.

## Shopping helper (app/shopping.py, Python only, used by recipes, planner, lists)
`add_missing(db, backend, groups, only_missing=True, source="") -> {added:[{content,id,name}], covered:[name], skipped:[name], unknown:[name]}`
groups = [(ingredient_list, factor), ...]. Sum the same ingredient across groups (same name via names_match and same unit family, add in base units), subtract stock
(stockcore.check_ingredient on the SUMMED need), skip items already open on the shop list (names_match), write each remaining item as one task whose content is
`ingredients.fmt_qty(qty, unit, name)`. unknown = stock exists but the unit family differs: still added, listed in `unknown`. When only_missing is false, add everything.

## Meal plan (app/planner.py)
Meal = {id,date,slot:"breakfast|lunch|dinner|snack",recipe_id,title,servings,note,done,recipe?:{id,title,image_url,total_min}}
- GET /api/plan?start=YYYY-MM-DD&days=7 -> {start,days:[{date,meals:[Meal]}]}
- POST /api/plan {date,slot?,recipe_id?,title?,servings?,note?} -> Meal ; PUT/DELETE /api/plan/{id}. One dinner per date: a second dinner on the same date replaces the first; other slots allow several meals.
- POST /api/plan/{id}/done -> cooks the recipe (recipes.cook) if it has one, sets done ; returns cook result
- POST /api/plan/shop {start,days?:7,only_missing?:true} -> add_missing across every planned recipe in range (each with its meal servings/recipe servings factor)
- POST /api/plan/copy-week {from,to} (both are week start dates; copies meals, not done flags) -> {copied:n}
- GET /api/plan/suggest?date=&limit=5 -> [{recipe:{...summary},score,reason}] recipes you can make now, boosted when they use ingredients expiring within 5 days, and not cooked in the last 7 days

## Chores (app/chores.py)
Chore = {id,name,interval_days,assignee,last_done,next_due,notes,overdue,days_until}
- GET /api/chores?due=1 (due=1 keeps next_due <= today+1) ; POST /api/chores {name,interval_days,assignee?,notes?,next_due?} ; PUT/DELETE /api/chores/{id}
- POST /api/chores/{id}/done {by?} -> chore (last_done=today, next_due=today+interval_days, row in chore_log) ; GET /api/chores/{id}/log

## System (app/system.py)
- GET /api/health -> {ok:true,backend,modules:[...],version}
- GET /api/config -> {backend,features:{barcode:true,...}} ; GET/PUT /api/settings {key:value,...} (stored in settings table, string values)
- GET /api/export -> full JSON dump (recipes, products, stock, stock_log, meal_plan, chores, aisles, locations, settings, local tasks) ; POST /api/import {dump} replaces them (confirm flag required: {dump, replace:true})
- POST /api/backup -> {path} writes a dated copy of the SQLite file (sqlite backup API) into cfg BACKUP_DIR and keeps the newest 30; a daily background thread does the same
- GET /api/search?q= -> {recipes:[...],products:[...],tasks:[...]} (max 8 each)

## Accounts and households (app/auth.py)
Data: global DATA_DIR/auth.db (tables users, sessions, households, memberships; see db.AUTH_SCHEMA). Each household has its own SQLite file and its own task backend
(home = DATA_DIR/fridgepad.db; others = DATA_DIR/households/<id>.db).
`req.hid` is the household for this request (header X-Household, else cookie pad_household, else user default, else "home"). All other modules just use req.db / req.backend.
**Open mode:** while the users table is empty nobody has to log in (today's tailnet behaviour). After the first user exists every /api route except /api/auth/* and /api/health needs a session.
- GET  /api/auth/state -> {open:bool, user:{id,name,role,default_household}|null, households:[{id,name}] (those the caller may use; all when open), current:hid}
- POST /api/auth/setup {name,pin} -> only while open; creates an admin, logs in (Set-Cookie pad_session), returns state
- POST /api/auth/login {name,pin} ; POST /api/auth/logout . Cookie: pad_session, HttpOnly, SameSite=Lax, Path=/, Max-Age 90 days. 5 failures per (name, client ip) in 5 minutes -> 429.
- GET/POST /api/users ; PUT/DELETE /api/users/{id} {name?,pin?,role?,default_household?} (admin only; cannot delete or demote the last admin; changing a pin ends that user's sessions) ; PUT /api/users/{id}/households {ids:[...]} sets memberships
- GET /api/households (visible to caller) ; POST /api/households {id (a-z0-9_-), name} admin ; PUT /api/households/{id} ; DELETE /api/households/{id} (never "home"; renames its db file to <id>.deleted-<ts>.db)
- POST /api/households/select {id} -> sets cookie pad_household (must be allowed for the user)
- PINs: min 4 chars, hashed with hashlib.scrypt + random salt, hmac.compare_digest. Tokens secrets.token_urlsafe(32). Hook installed in start(app): app.hooks.append(fn). Hook sets req.user (dict) and validates req.hid membership (admins may use any; otherwise 403).
- Attribution: other modules read `req.user["name"]` when present (chores done-by, expenses paid_by default).

## Money (app/expenses.py)
Expense = {id,date,description,amount,paid_by,category,split:"equal|percent|exact|shares",shares:{name:value},owed:{name:amount},created}
People = household members' user names when accounts exist in this household, else the comma list in settings key `people`, else distinct names already used.
- GET /api/expenses/people -> [name] ; PUT /api/expenses/people {names:[...]} (stores settings.people)
- GET /api/expenses?from=&to=&category=&q=&limit=200 -> {expenses:[...],total}
- POST /api/expenses {description,amount,paid_by?,date?,category?,split?:"equal",shares?:{name:value},participants?:[names]} -> expense. equal: split evenly across participants (default all people); percent: shares sum to 100; exact: shares sum to amount (1 cent tolerance); shares: ratio weights. Compute `owed` in cents with the remainder going to the first participant so sums are exact. Validate and 400 with a clear message.
- PUT/DELETE /api/expenses/{id}
- GET /api/expenses/balances -> {balances:{name:net_cents/100},debts:[{from,to,amount}]} net = paid - owed + settlements; debts simplified to the fewest transfers (greedy largest creditor/debtor)
- GET/POST /api/settlements {from_name,to_name,amount,date?,note?} ; DELETE /api/settlements/{id}
- GET /api/expenses/summary?month=YYYY-MM -> {total,by_category:[{category,total}],by_person:[{name,paid,owed}]}
- GET /api/expenses/export.csv -> text/csv (server: return bytes via the (status, bytes) path; module may return (200, bytes) with `req.out_headers.append(("Content-Type","text/csv"))` not needed: any bytes are sent as octet-stream, so name the download in the UI)

## Home: batteries and equipment (app/home.py)
Battery = {id,name,kind,location,last_charged,charge_cycles,interval_days,notes,days_since,due}   (due = interval_days set and days_since >= interval_days, or never charged with interval set)
- GET/POST /api/batteries ; PUT/DELETE /api/batteries/{id} ; POST /api/batteries/{id}/charge {note?} (last_charged=today, cycles+1, log) ; GET /api/batteries/{id}/log
Equipment = {id,name,location,model,serial,purchased,warranty_until,warranty_days_left,warranty_soon,notes,manual_url,file}   (warranty_soon = within 60 days, not expired)
- GET/POST /api/equipment ; PUT/DELETE /api/equipment/{id}
- POST /api/equipment/{id}/file {filename,data_base64} (10 MB cap, store at DATA_DIR/files/equipment/<id>-<safe-name>, pdf/png/jpg/webp/txt only, replace any previous file, sets `file` to "/files/equipment/<name>")
- GET /api/home/alerts -> {batteries_due:[Battery],warranties:[Equipment],chores_due:int,expiring_products:int,low_products:int,total:int}  (chores/stock counts use the same tables; all in one query pass, used for the header badge)

## Custom fields (app/userfields.py)
Entities: product, recipe, chore, equipment, battery. Types: text, number, date, bool, select (options list).
- GET /api/userfields?entity= -> [{id,entity,name,label,type,options,sort}] ; POST /api/userfields {entity,name,label,type,options?,sort?} (name = lowercase slug, unique per entity) ; PUT/DELETE /api/userfields/{id} (delete removes values)
- GET /api/userfields/values/{entity}/{id} -> {name:value} ; PUT /api/userfields/values/{entity}/{id} {name:value,...} (validate by type; empty string clears) ; GET /api/userfields/values/{entity} -> {"<id>":{name:value}} for list views

# Update: rich imports, photos, product catalog (lanes images, import, catalog)

## Images helper (app/images.py, Python only; ported from aquarium's helper/images.ts safety rules)
- `fetch_bytes(url, max_bytes=8_000_000, timeout=15, referer=None) -> (bytes, content_type)`: http(s) only; resolve the host and refuse loopback/private/link-local/CGNAT/multicast addresses (ipaddress module); connect to the resolved IP (pin it, send Host header, SNI for https) so DNS cannot change between check and fetch; follow at most 3 redirects and re-validate every hop; stream with a hard byte cap; generic User-Agent "Mozilla/5.0 fridgepad/1.0" (never include personal details); raise ImageError on any problem.
- `store_image(data, data_dir, subdir, name, max_px=1200, thumb_px=360) -> {"url","thumb","width","height"}`: verify it is really an image (Pillow `Image.open` + `verify`, formats JPEG/PNG/WEBP/GIF first frame only), apply EXIF rotation, strip metadata, reject under 80 px on a side or aspect ratio beyond 1:4, save JPEG q85 (WEBP if it has alpha) under DATA_DIR/images/<subdir>/<name>.jpg and a thumbnail <name>.t.jpg; urls look like "/img/<subdir>/<name>.jpg". Pillow is required; if import fails fall back to `magick` via subprocess the way aquarium does.
- `download_and_store(url, data_dir, subdir, name, referer=None)` = fetch_bytes + store_image, returns the same dict or None on failure (never raises).
- `commons_image(query) -> {"url","thumb_url","credit","license","title"} | None` via the Wikimedia Commons API (generator=search, namespace 6, prop=imageinfo with extmetadata and iiurlwidth=1000), jpg/png only, licence must be CC-BY, CC-BY-SA, CC0 or public domain, skip files whose title contains logo/diagram/map/flag/icon, prefer largest sensible match. credit = "Artist, License (Wikimedia Commons)".
- `og_image(html, base_url)` and `article_images(html, base_url)` helpers (BeautifulSoup + lxml): og:image / twitter:image / JSON-LD image first, then the largest `<img>` in the article by width/height attributes, skipping sprites, avatars, tracking pixels and ads.
- `from_upload(base64_str, data_dir, subdir, name)` for phone photo uploads (10 MB cap, same store_image checks).
Libraries allowed from here on (installed system-wide, documented in requirements.txt): beautifulsoup4, lxml, Pillow. Still no network access in tests: monkeypatch the fetch functions.

## Recipe import upgrades (lane import: app/mediawiki.py, app/scraper.py, app/recipes.py import routes)
Recipe gains: author, cuisine, yield_text, diet:[...], source_name (site, e.g. "Wikibooks"), image_credit. A draft/import response also has `method` ("jsonld"|"microdata"|"plugin"|"mediawiki"|"text"|"llm"), `warnings:[...]`, `photo:bool`.
- **Photo, always:** save the lead image locally via images.download_and_store(..., subdir="recipes", name=<id or slug>). Order: JSON-LD image (all candidates, biggest first) -> og:image -> twitter:image -> MediaWiki lead image (pageimages original) -> largest article image -> Wikimedia Commons search for the title (credit recorded in image_credit). Never store a hotlink as image_url.
- **Categories and the rest, always:** JSON-LD recipeCategory + recipeCuisine + keywords + suitableForDiet + author + totalTime/prepTime/cookTime + recipeYield + aggregateRating (stored as rating if none) + nutrition; WordPress recipe plugin markup (WPRM `wprm-recipe-*`, Tasty `tasty-recipes-*`, Mediavine Create `mv-create-*`, `.recipe-*` microformats) as fallback; rel=tag links and breadcrumbs as category hints; MediaWiki categories (hidden/maintenance categories dropped). If categories are still empty, infer them with a rules classifier in app/scraper.py: meal type (Breakfast, Lunch, Dinner, Dessert, Snack, Appetizer, Side, Soup, Salad, Drink, Bread, Sauce, Breakfast) from title and ingredients, cuisine from keywords/ingredients (Italian, Mexican, Chinese, Indian, Thai, Japanese, Mediterranean, American, French...), diet (Vegetarian/Vegan only when no meat/fish/egg/dairy words), plus time tags (Under 30 minutes). Normalize to Title Case, dedupe, map synonyms ("Main Course"/"Entree"/"Main dish" -> Dinner, "Dessert"/"Sweets" -> Dessert).
- If the page yields no usable recipe and cfg `LLM_BASE`+`LLM_MODEL` are set (OpenAI-compatible chat endpoint, key from `LLM_KEY`), send the page's cleaned markdown (max 12k chars) and ask for the recipe JSON; validate with the same parser and mark method "llm". Off by default; never required.
- **MediaWiki support (app/mediawiki.py, modelled on cardkit/cardkit/build/lore.py: mw_api, category_titles, wiki_text):** detect any URL with /wiki/ and confirm with `api.php?action=query&meta=siteinfo&format=json` (try /api.php then /w/api.php); fetch via `action=parse&page=<title>&prop=text|wikitext|categories|images|displaytitle&redirects=1`, lead image via `action=query&prop=pageimages&piprop=original|thumbnail&pithumbsize=1000`, categories via the parse result minus hidden ones. Wikibooks Cookbook pages: ingredients and procedure from the Ingredients / Procedure (or Directions/Method) sections' lists, `{{Recipe summary}}`-style metadata (servings, time, difficulty, category) and the `[[Category:...]]` links. Generic wiki recipe pages: same section heuristics on the HTML lists. Reuse the same politeness and safety as images.fetch_bytes (public hosts only, 15 s timeout, 5 MB cap, no personal data in the User-Agent).
- `POST /api/recipes/import {url, save?}` routes by URL: MediaWiki -> mediawiki, else generic page. `POST /api/recipes/import-category {url, limit?:25}` (MediaWiki `Category:` page, e.g. Wikibooks "Category:Recipes"; follows cmcontinue; at most limit pages, skipping titles that are themselves categories or lists) and `POST /api/recipes/import-urls {urls:[...]}` both start a background job and return `{job_id}`; `GET /api/recipes/import-jobs/{id}` -> `{state:"running|done|error",done,total,saved:[recipe ids],errors:[{url,error}]}`; one request per 1.5 s per host. Dedupe on source_url.
- `POST /api/recipes/{id}/photo {data_base64}|{url}` replaces the photo; `GET /api/recipes/{id}/photo-candidates` -> [{source,url,thumb,credit}] from page images + Commons for the title; `POST /api/recipes/{id}/reimport` refetches source_url and fills EMPTY fields only (photo, categories, author, times, nutrition), never overwriting user edits.

## Product catalog: type > item > brand, and real photos (lane catalog: app/catalog.py, edits to app/stock.py)
Product gains: `item` (generic name: "Milk"), `brand` ("Horizon Organic"), `size_text` ("1 gal"), `type` / `type_id` (the aisles row, so Type = store section), `image_url` (local /img/products/...), `image_credit`, `thumb_url`. `name` stays the display name ("Horizon Organic 2% Milk"). Recipes match on item, so stock of every brand of an item adds up (stockcore already does this).
- GET /api/products?sort=type|item|brand|name|expiry|qty&dir=asc|desc&group=type|item|brand|location|none ; each row includes the new fields. Sorting by type orders by the aisle sort then item then brand.
- GET /api/products/tree?location=&q=&low=1&expiring=1 -> `{types:[{type_id,type,count,items:[{item,qty,unit,low,next_expiry,products:[product rows]}]}]}`: Type > Item > Brand view; item qty adds brands whose units convert (otherwise lists a separate qty per unit).
- Type classification `catalog.classify(name, item, categories=[]) -> aisle row`: product match first, then OFF category tags (en:dairies, en:beverages, en:canned-foods, en:snacks, en:frozen-foods, en:breads, en:meats, en:fruits-and-vegetables, en:condiments, en:cereals-and-potatoes, en:sweeteners, ...) mapped to our types, then the aisle keyword lists, else "Other".
- Barcode and text lookups use Open Food Facts: by code `.../api/v2/product/<code>.json`, by text `https://world.openfoodfacts.org/cgi/search.pl?search_terms=<q>&search_simple=1&action=process&json=1&page_size=10&fields=code,product_name,generic_name,brands,quantity,categories_tags,image_front_url,image_front_small_url` (at most 1 search per 6 s, generic User-Agent, 6 s timeout, failures return nothing, never raise). `by-barcode` and `scan` drafts now include item, brand, size_text, type_id and a photo candidate; creating the product downloads the image locally (images.download_and_store subdir "products", name = product id).
- GET /api/catalog/suggest?q= -> [{item,brand,type,type_id,size_text,barcode,image_url,source:"local"|"off"}] (local products and brands first, then OFF) for the add-product form autocomplete.
- POST /api/products/{id}/photo {data_base64}|{url} ; DELETE /api/products/{id}/photo ; GET /api/products/{id}/photo-candidates -> [{source:"off"|"commons",url,thumb,credit}] (barcode -> OFF front image, brand+item OFF search images, item on Wikimedia Commons); choosing one is POST photo {url}.
- POST /api/catalog/enrich {limit?:50, overwrite?:false} -> {job_id}; GET /api/catalog/jobs/{id} -> {state,done,total,filled:{photo,brand,type,item}} fills missing photo/brand/type/item for existing products (barcode first, else search by name), never overwrites values the user set, throttled to the OFF limits.
- Splitting a typed name: `catalog.split_name("Horizon Organic 2% Milk 1 gal")` -> {brand?, item, size_text} using known brands (from local products + OFF brand list in settings key `brands`), unit-size regex, and the aisle keywords for the item; it is only a suggestion, the form always lets the user edit.
