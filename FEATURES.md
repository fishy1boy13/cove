# Feature set (borrowing ideas from Grocy, Mealie, KitchenOwl)

Started as a replacement for a hosted shopping-list artifact (shopping / to-do / weekly dinner menu) and adds recipes and a pantry. No Todoist or other outside service: all data is in the app's own SQLite database.

## Kept from the artifact
Shopping, To-do and Menu tabs, comma-separated adds, tap to tick, dinner per day, big touch targets,
paper-pad look, light/dark.

## Added (source of the idea)
- Pantry stock with locations, units, batches with best-before dates, min stock, consume/open/transfer/spoil, history log (Grocy)
- Expiry dashboard, "use it up" suggestions (Grocy stock overview, Mealie)
- Barcode scan with the phone camera (BarcodeDetector API) + Open Food Facts product lookup (Grocy barcode plugins)
- Scan mode for inventory: point the camera (or type/USB-scan a code) and each scan adds one, uses one, or marks opened; unknown codes open a quick-create form prefilled from Open Food Facts and remember the code; scanning something you just bought also ticks it off the shopping list. Works in a continuous loop for a whole grocery unpack
- Shopping list with aisles (store sections), sort by aisle, add low-stock items, tick = bought = into pantry (KitchenOwl categories, Grocy shopping list)
- To-do rows are numbered; tapping the number finishes the item and moves it to a done list (icon at the top of each to-do page) with the date and time
- Checked-off shopping list (icon at the top of Shopping), one page per day with the time each item was ticked
- Undo on every done row (to-do and shopping): the item returns to its list, and a shopping undo also takes back what the tick added to the pantry
- Recipes: import from URL (schema.org JSON-LD), paste text, manual edit, images, tags and categories, rating, favorites, search, amount dropdown (0.5x to 8x) that scales ingredients, shopping, cooking and menu, cook mode with big steps and timers, print view, export/import (Mealie)
- Recipe to shopping: only what stock does not cover, summed across recipes, unit-aware (Mealie + Grocy recipe fulfillment)
- Recipe "can I make this?" coverage badge and filter (Grocy recipe fulfillment)
- Cook = consume ingredients from stock (Grocy)
- Meal plan: 7-day view, breakfast/lunch/dinner/snack, recipe or free text, servings, copy last week, suggestions, shop the whole week (Mealie, KitchenOwl planner)
- Chores with intervals and who-did-it (Grocy chores)
- Offline: service worker caches the app, list changes queue offline and sync later (KitchenOwl offline sync)
- Search across everything, JSON export/import, daily backups

## Household features (from KitchenOwl and Grocy)
- Money: shared expenses with equal / percent / exact / share splits, who owes whom (simplified debts), settle up, monthly summary by category and person, CSV export (KitchenOwl expenses)
- Batteries: rechargeable battery tracker with charge cycles, last charged and a reminder interval (Grocy batteries)
- Equipment: appliances with model, serial, warranty date (alerts), manual link or uploaded PDF/photo (Grocy equipment)
- Custom fields on products, recipes, chores, equipment and batteries: text, number, date, yes/no, pick-list (Grocy userfields)
- Accounts: optional logins (name + PIN) with admin and member roles; open mode until the first user is created; attribution on chores and expenses
- Several households in one install: each has its own pantry, lists, recipes, plan and chores (KitchenOwl households), switcher in the header

## Deliberately not included
Anything that needs the cloud (push notifications, email) and unit-conversion tables per product (units convert by family only).

## Maybe later
- Recipe cards: export/import a recipe as a PNG with the recipe JSON embedded (like character cards), photo as the image. Share/backup format only; SQLite stays the store. (maybe later)
