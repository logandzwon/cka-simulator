"""Persistent exam lifecycle and scores, on the Mac (never in candidate VMs)."""
from __future__ import annotations
import json, sqlite3, time
from contextlib import contextmanager
from .lab import STATE
from .questions import make, grade_task
from . import bank_v2

DB=STATE/"results.sqlite3"

@contextmanager
def connect():
    STATE.mkdir(mode=0o700,exist_ok=True)
    con=sqlite3.connect(DB,timeout=30)
    con.row_factory=sqlite3.Row
    try:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY, seed INTEGER NOT NULL, mode TEXT NOT NULL,
            started REAL NOT NULL, deadline REAL, status TEXT NOT NULL,
            progress TEXT NOT NULL DEFAULT '{}', results TEXT, finished REAL
        );
        """)
        con.execute("CREATE TABLE IF NOT EXISTS session_plans (session_id INTEGER PRIMARY KEY, plan TEXT NOT NULL)")
        with con: yield con
    finally: con.close()

def create(seed,mode,minutes,now=None,*,plan=None):
    now=time.time() if now is None else now
    with connect() as db:
        if db.execute("SELECT 1 FROM sessions WHERE status IN ('running','grading')").fetchone():
            raise RuntimeError("An active exam exists. Resume it or reset the lab.")
        cur=db.execute("INSERT INTO sessions(seed,mode,started,deadline,status) VALUES(?,?,?,?,?)",
                       (seed,mode,now,now+minutes*60 if minutes else None,"running"))
        if plan is not None:
            bank_v2.tasks_for(seed,plan)  # validate before persisting
            db.execute("INSERT INTO session_plans(session_id,plan) VALUES (?,?)",(cur.lastrowid,json.dumps(plan)))
        return cur.lastrowid

def read(id=None):
    with connect() as db:
        row=db.execute("SELECT * FROM sessions WHERE id=?",(id,)).fetchone() if id is not None else db.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
        if row is None: raise RuntimeError("No sessions found. Run cka start.")
        s=dict(row)
        s["progress"]=json.loads(s["progress"])
        s["results"]=json.loads(s["results"]) if s["results"] else None
        plan_row=db.execute("SELECT plan FROM session_plans WHERE session_id=?",(s["id"],)).fetchone()
        s["plan"]=json.loads(plan_row["plan"]) if plan_row else None
        return s

def tasks_for(s):
    return bank_v2.tasks_for(s["seed"],s["plan"]) if s.get("plan") else make(s["seed"])[0]

def remaining(s,now=None):
    return None if s["deadline"] is None else max(0,int(__import__("math").ceil(s["deadline"]-(time.time() if now is None else now))))

def progress(id,qid,key):
    if key not in ("flag","done"): raise ValueError(key)
    with connect() as db:
        row=db.execute("SELECT progress,status FROM sessions WHERE id=?",(id,)).fetchone()
        if row["status"]!="running": return
        p=json.loads(row["progress"])
        info=p.setdefault(qid,{})
        info[key]=not info.get(key,False)
        db.execute("UPDATE sessions SET progress=? WHERE id=?",(json.dumps(p),id))

def expire(id):
    with connect() as db:
        db.execute("UPDATE sessions SET status='expired',finished=? WHERE id=? AND status='running'",(time.time(),id))

def abandon():
    with connect() as db:
        db.execute("UPDATE sessions SET status='abandoned',finished=? WHERE status IN ('running','grading')",(time.time(),))

def submit(id, *, auto=False, callback=None):
    # Claim the session exactly once, before running any remote checks.
    now=time.time()
    with connect() as db:
        row=db.execute("SELECT * FROM sessions WHERE id=?",(id,)).fetchone()
        if row is None or row["status"]!="running": raise RuntimeError("Session is not running.")
        if row["deadline"] is not None and now>row["deadline"]+(5 if auto else 0):
            db.execute("UPDATE sessions SET status='expired',finished=? WHERE id=?",(now,id))
            expired=True
        else:
            expired=False
            if db.execute("UPDATE sessions SET status='grading' WHERE id=? AND status='running'",(id,)).rowcount!=1:
                raise RuntimeError("Session was already submitted.")
    if expired: raise RuntimeError("Timer expired while simulator was closed. No trustworthy score; reset and try again.")
    current=read(id)
    tasks=tasks_for(current)
    results=[]
    for i,t in enumerate(tasks,1):
        if callback: callback(i,len(tasks),t.id)
        results.append(bank_v2.grade(t) if current.get("plan") else grade_task(t))
        # Persist intermediate results; interrupted grading is explicitly incomplete.
        with connect() as db:
            db.execute("UPDATE sessions SET results=? WHERE id=? AND status='grading'",(json.dumps(results),id))
    with connect() as db:
        if db.execute("UPDATE sessions SET status='submitted',finished=? WHERE id=? AND status='grading'",(time.time(),id)).rowcount!=1:
            raise RuntimeError("Session changed during grading.")
    return results

def list_sessions():
    with connect() as db:
        return [dict(x) for x in db.execute("SELECT id,seed,mode,started,status,results FROM sessions ORDER BY id DESC")]

def summary(results):
    domains={}
    for r in results:
        d=domains.setdefault(r["domain"],[0,0])
        d[0]+=r["earned"]; d[1]+=r["possible"]
    errors=sum(1 for r in results for c in r["checks"] if c["error"])
    return sum(r["earned"] for r in results),domains,errors
