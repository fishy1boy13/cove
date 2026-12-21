"""Task backend for the two lists: shop and todo. Stored in the household's own SQLite `tasks` table.
Interface: list_tasks(which)->[{id,content,due}], add_task(which,content,due=None)->{id,content,due}, close_task(which,id,at=None), list_done(which)->[{id,content,due,done_at}], record_done(which,content,at=None), reopen_task(which,id), forget_done(which,id), name.
`which` is 'shop' | 'todo'. Ids are strings. done_at is UTC (2026-12-21T19:05:00Z)."""
from datetime import datetime, timezone

def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

class LocalBackend:
    name = "local"
    def __init__(self, dbfactory): self.dbf = dbfactory
    def list_tasks(self, which):
        db = self.dbf()
        try:
            rows = db.execute("SELECT id,content,due FROM tasks WHERE list=? AND done=0 ORDER BY id", (which,)).fetchall()
            return [{"id": str(r["id"]), "content": r["content"], "due": r["due"]} for r in rows]
        finally: db.close()
    def add_task(self, which, content, due=None):
        db = self.dbf()
        try:
            cur = db.execute("INSERT INTO tasks(list,content,due) VALUES(?,?,?)", (which, content, due)); db.commit()
            return {"id": str(cur.lastrowid), "content": content, "due": due}
        finally: db.close()
    def close_task(self, which, tid, at=None):
        db = self.dbf()
        try:  # done=0: a repeated tick keeps the first finish time
            db.execute("UPDATE tasks SET done=1, done_at=? WHERE id=? AND list=? AND done=0", (at or utcnow(), int(tid), which)); db.commit()
        finally: db.close()
    def list_done(self, which):
        db = self.dbf()
        try:
            rows = db.execute("SELECT id,content,due,done_at FROM tasks WHERE list=? AND done=1 ORDER BY done_at DESC, id DESC", (which,)).fetchall()
            return [{"id": str(r["id"]), "content": r["content"], "due": r["due"], "done_at": r["done_at"]} for r in rows]
        finally: db.close()
    def record_done(self, which, content, at=None):
        """Log a finished item whose open copy lives elsewhere (the sheet-backed list)."""
        db = self.dbf()
        try: db.execute("INSERT INTO tasks(list,content,done,done_at) VALUES(?,?,1,?)", (which, content, at or utcnow())); db.commit()
        finally: db.close()
    def reopen_task(self, which, tid):
        db = self.dbf()
        try: db.execute("UPDATE tasks SET done=0, done_at=NULL WHERE id=? AND list=?", (int(tid), which)); db.commit()
        finally: db.close()
    def forget_done(self, which, tid):
        """Drop a done entry whose open copy went back to where it lives (the sheet-backed list)."""
        db = self.dbf()
        try: db.execute("DELETE FROM tasks WHERE id=? AND list=? AND done=1", (int(tid), which)); db.commit()
        finally: db.close()

def make(cfg, dbfactory):
    return LocalBackend(dbfactory)
