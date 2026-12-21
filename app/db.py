"""SQLite schema + connection helper. One connection per request (WAL)."""
import sqlite3, pathlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS locations(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, is_freezer INTEGER DEFAULT 0, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS aisles(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, sort INTEGER DEFAULT 0, keywords TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, barcode TEXT, location_id INTEGER REFERENCES locations(id),
  unit TEXT DEFAULT '', min_stock REAL DEFAULT 0, default_best_before_days INTEGER, aisle_id INTEGER REFERENCES aisles(id),
  aliases TEXT DEFAULT '', notes TEXT DEFAULT '', image_url TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP,
  item TEXT DEFAULT '', brand TEXT DEFAULT '', size_text TEXT DEFAULT '', image_credit TEXT DEFAULT '', serving_size TEXT DEFAULT '', nutrition TEXT DEFAULT '{}', details_ok INTEGER DEFAULT 0, enriched_at TEXT DEFAULT '');  -- item = generic name (Milk), brand = Horizon; type = aisles row via aisle_id
CREATE INDEX IF NOT EXISTS products_item ON products(item);
CREATE INDEX IF NOT EXISTS products_barcode ON products(barcode);
CREATE TABLE IF NOT EXISTS stock(
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE, qty REAL NOT NULL,
  best_before TEXT, location_id INTEGER REFERENCES locations(id), opened INTEGER DEFAULT 0, purchased TEXT, price REAL,
  task_id INTEGER);  -- the shopping item whose tick added this batch, so undoing the tick can take it back
CREATE TABLE IF NOT EXISTS stock_log(
  id INTEGER PRIMARY KEY, product_id INTEGER, action TEXT NOT NULL, qty REAL, ts TEXT DEFAULT CURRENT_TIMESTAMP, note TEXT DEFAULT '', ref TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS recipes(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT DEFAULT '', servings REAL DEFAULT 4,
  prep_min INTEGER, cook_min INTEGER, total_min INTEGER, source_url TEXT DEFAULT '', image_url TEXT DEFAULT '',
  steps TEXT DEFAULT '[]', ingredients TEXT DEFAULT '[]', tags TEXT DEFAULT '[]', categories TEXT DEFAULT '[]',
  rating REAL DEFAULT 0, favorite INTEGER DEFAULT 0, notes TEXT DEFAULT '', nutrition TEXT DEFAULT '{}',
  author TEXT DEFAULT '', cuisine TEXT DEFAULT '', yield_text TEXT DEFAULT '', diet TEXT DEFAULT '[]', source_name TEXT DEFAULT '', image_credit TEXT DEFAULT '',
  created TEXT DEFAULT CURRENT_TIMESTAMP, updated TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS meal_plan(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, slot TEXT DEFAULT 'dinner', recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
  title TEXT DEFAULT '', servings REAL, note TEXT DEFAULT '', done INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS plan_date ON meal_plan(date);
CREATE TABLE IF NOT EXISTS chores(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, interval_days INTEGER DEFAULT 7, assignee TEXT DEFAULT '',
  last_done TEXT, next_due TEXT, notes TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS chore_log(id INTEGER PRIMARY KEY, chore_id INTEGER, by TEXT DEFAULT '', ts TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS tasks(  -- local backend only
  id INTEGER PRIMARY KEY, list TEXT NOT NULL, content TEXT NOT NULL, due TEXT, done INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP,
  done_at TEXT);  -- UTC, 2026-12-21T19:05:00Z
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS pinboards(id INTEGER PRIMARY KEY, url TEXT NOT NULL, user TEXT NOT NULL, board TEXT NOT NULL, name TEXT DEFAULT '', last_sync TEXT DEFAULT '', last_new INTEGER DEFAULT 0, last_error TEXT DEFAULT '', total_imported INTEGER DEFAULT 0, UNIQUE(user, board));
CREATE TABLE IF NOT EXISTS expenses(  -- money tracking; people are display names (user names when accounts exist)
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, description TEXT NOT NULL, amount REAL NOT NULL, paid_by TEXT NOT NULL, category TEXT DEFAULT '',
  split TEXT DEFAULT 'equal', shares TEXT DEFAULT '{}', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settlements(id INTEGER PRIMARY KEY, date TEXT NOT NULL, from_name TEXT NOT NULL, to_name TEXT NOT NULL, amount REAL NOT NULL, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS batteries(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT DEFAULT '', location TEXT DEFAULT '', last_charged TEXT, charge_cycles INTEGER DEFAULT 0,
  interval_days INTEGER, notes TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS battery_log(id INTEGER PRIMARY KEY, battery_id INTEGER, ts TEXT DEFAULT CURRENT_TIMESTAMP, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS equipment(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, location TEXT DEFAULT '', model TEXT DEFAULT '', serial TEXT DEFAULT '', purchased TEXT,
  warranty_until TEXT, notes TEXT DEFAULT '', manual_url TEXT DEFAULT '', file TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS userfields(  -- custom fields on products, recipes, chores, equipment, batteries
  id INTEGER PRIMARY KEY, entity TEXT NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL, type TEXT DEFAULT 'text', options TEXT DEFAULT '[]', sort INTEGER DEFAULT 0,
  UNIQUE(entity, name));
CREATE TABLE IF NOT EXISTS userfield_values(entity TEXT NOT NULL, entity_id INTEGER NOT NULL, field_id INTEGER NOT NULL REFERENCES userfields(id) ON DELETE CASCADE, value TEXT, PRIMARY KEY(entity, entity_id, field_id));
"""

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, pass_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT DEFAULT 'member', default_household TEXT DEFAULT 'home', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created TEXT DEFAULT CURRENT_TIMESTAMP, last_seen TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS households(id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS memberships(user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, household_id TEXT NOT NULL REFERENCES households(id) ON DELETE CASCADE, role TEXT DEFAULT 'member', PRIMARY KEY(user_id, household_id));
"""

DEFAULT_LOCATIONS = [("Fridge", 0), ("Freezer", 1), ("Pantry", 0), ("Spice rack", 0)]
DEFAULT_AISLES = [  # name, keywords (comma separated, matched against normalized item names). These are the product "types" and the store sections.
 ("Produce", "apple,banana,lettuce,romaine,arugula,spinach,tomato,onion,scallion,shallot,leek,garlic,potato,sweet potato,carrot,pepper,jalapeno,cucumber,lemon,lime,avocado,mushroom,broccoli,cauliflower,asparagus,brussels,green bean,brussel,radish,beet,eggplant,pumpkin,celery,herb,basil,cilantro,parsley,ginger,berry,strawberry,blueberry,grape,orange,peach,pear,melon,watermelon,pineapple,mango,zucchini,squash,cabbage,kale,corn,fruit,vegetable"),
 ("Meat & seafood", "chicken,beef,pork,bacon,sausage,steak,ground,turkey,ham,fish,salmon,shrimp,tuna,lamb,meat,hotdog,hot dog,roast,chop,rib,brisket,wing,thigh,drumstick,loin,tenderloin,venison,pepperoni,salami,crab,cod,tilapia,scallop,deli"),
 ("Dairy & eggs", "milk,cheese,cheddar,mozzarella,parmesan,swiss,provolone,gouda,brie,feta,ricotta,mascarpone,butter,yogurt,cream,half and half,egg,sour cream,cottage,margarine,creamer,kefir"),
 ("Bakery", "bread,bun,roll,bagel,tortilla,pita,cake,muffin,croissant,donut"),
 ("Frozen", "frozen,ice cream,pizza,popsicle,waffle"),
 ("Canned & jarred", "can,canned,beans,soup,broth,stock,tomato sauce,salsa,pickle,olive,jar,tuna,chili,coconut milk"),
 ("Pasta, rice & grains", "pasta,rice,noodle,spaghetti,macaroni,penne,lasagna,fettuccine,ramen,quinoa,couscous,oats,oatmeal,cereal,granola,grain,barley,stuffing"),
 ("Baking & spices", "flour,sugar,baking,yeast,vanilla,cocoa,chocolate chip,spice,salt,pepper,cinnamon,paprika,cumin,oregano,seasoning,extract"),
 ("Oils & condiments", "oil,vinegar,sauce,ketchup,mustard,mayo,mayonnaise,dressing,soy,honey,syrup,jam,jelly,peanut butter,hot sauce,bbq"),
 ("Snacks", "chip,cracker,cookie,popcorn,pretzel,candy,bar,nut,trail mix,snack,jerky"),
 ("Drinks", "water,juice,soda,coffee,tea,beer,wine,drink,lemonade,sparkling"),
 ("Household", "paper,soap,detergent,trash,foil,wrap,sponge,toilet,towel,bag,cleaner,dish"),
 ("Personal care", "shampoo,toothpaste,deodorant,lotion,razor,tissue,floss,sunscreen,vitamin"),
 ("Other", ""),
]

AISLE_KW_VERSION = 2   # bump when DEFAULT_AISLES gains keywords that existing installs should pick up once

def _grow_aisle_keywords(c):
    """One-time: add newly shipped default keywords to the aisles an install already has. Never removes or reorders
    anything, and runs once per version so keywords a person later deletes stay deleted."""
    if c.execute("PRAGMA user_version").fetchone()[0] >= AISLE_KW_VERSION:
        return
    for name, kws in DEFAULT_AISLES:
        cur = c.execute("SELECT id, keywords FROM aisles WHERE name=?", (name,)).fetchone()
        if cur is None or not kws:
            continue
        have = [k.strip() for k in (cur["keywords"] or "").split(",") if k.strip()]
        add = [k for k in kws.split(",") if k not in have]
        if add:
            c.execute("UPDATE aisles SET keywords=? WHERE id=?", (",".join(have + add), cur["id"]))
    c.execute("PRAGMA user_version=%d" % AISLE_KW_VERSION)

def connect(path):
    c = sqlite3.connect(str(path), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

def init(path):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    c = connect(path)
    c.executescript(SCHEMA)
    have = {r["name"] for r in c.execute("PRAGMA table_info(products)")}   # databases made before these columns existed
    for col, ddl in (("serving_size", "TEXT DEFAULT ''"), ("nutrition", "TEXT DEFAULT '{}'"), ("details_ok", "INTEGER DEFAULT 0"), ("enriched_at", "TEXT DEFAULT ''")):
        if col not in have: c.execute("ALTER TABLE products ADD COLUMN %s %s" % (col, ddl))
    if "task_id" not in {r["name"] for r in c.execute("PRAGMA table_info(stock)")}:
        c.execute("ALTER TABLE stock ADD COLUMN task_id INTEGER")
    if "done_at" not in {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}:
        c.execute("ALTER TABLE tasks ADD COLUMN done_at TEXT")
    if not c.execute("SELECT 1 FROM locations").fetchone():
        c.executemany("INSERT INTO locations(name,is_freezer,sort) VALUES(?,?,?)", [(n, f, i) for i, (n, f) in enumerate(DEFAULT_LOCATIONS)])
    if not c.execute("SELECT 1 FROM aisles").fetchone():
        c.executemany("INSERT INTO aisles(name,sort,keywords) VALUES(?,?,?)", [(n, i, k) for i, (n, k) in enumerate(DEFAULT_AISLES)])
    _grow_aisle_keywords(c)
    c.commit()
    return c

def init_auth(path):
    """Global DB (users, sessions, households). The 'home' household always exists; it uses DATA_DIR/fridgepad.db."""
    c = connect(path); c.executescript(AUTH_SCHEMA)
    if not c.execute("SELECT 1 FROM households WHERE id='home'").fetchone():
        c.execute("INSERT INTO households(id,name) VALUES('home','Home')")
    c.commit(); return c
