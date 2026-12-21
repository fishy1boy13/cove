"""Task backend for the two lists: shop and todo. Stored in the household's own SQLite `tasks` table.
Interface: list_tasks(which)->[{id,content,due}], add_task(which,content,due=None)->{id,content,due}, close_task(which,id), name.
`which` is 'shop' | 'todo'. Ids are strings."""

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
    def close_task(self, which, tid):
        db = self.dbf()
        try: db.execute("UPDATE tasks SET done=1 WHERE id=? AND list=?", (int(tid), which)); db.commit()
        finally: db.close()

def make(cfg, dbfactory):
    return LocalBackend(dbfactory)
