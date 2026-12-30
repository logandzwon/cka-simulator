"""Read-only interpretation of submitted session results, including legacy rows."""
from __future__ import annotations
import json
from . import bank_v2

def stats(rows):
    result={}
    # list_sessions returns newest first, so process oldest first for last score.
    for row in reversed(rows):
        if row["status"]!="submitted" or not row["results"]: continue
        items=json.loads(row["results"]) if isinstance(row["results"],str) else row["results"]
        # Never learn from a provisional/infrastructure-failed exam.
        if any(c.get("error") for item in items for c in item.get("checks",[])): continue
        for r in items:
            if not r.get("possible"): continue
            key=r.get("bank_key") or ("L"+r["id"][1:] if r["id"].startswith("Q") else r["id"])
            frac=r["earned"]/r["possible"]
            for k in (key,"domain:"+r["domain"]):
                h=result.setdefault(k,{"attempts":0,"mean":0.0,"last":0.0,"best":0.0})
                h["mean"]=(h["mean"]*h["attempts"]+frac)/(h["attempts"]+1)
                h["attempts"]+=1
                h["last"]=frac
                h["best"]=max(h["best"],frac)
    return result

def show(rows):
    history=stats(rows)
    bank,_=bank_v2.build(42)
    for domain in bank_v2.DOMAINS:
        entries=[(k,s) for k,s in bank.items() if s.task.domain==domain]
        seen=sum(k in history for k,_ in entries)
        mastered=sum(history.get(k,{}).get("last",0)==1 for k,_ in entries)
        print(f"\n{domain.upper()}: {seen}/{len(entries)} encountered; {mastered} last scored full credit")
        for k,s in entries:
            h=history.get(k)
            if h: print(f"  {k}  {h['attempts']:3} attempts  last {h['last']:5.0%}  avg {h['mean']:5.0%}  {s.title}")
    print("\nOnly completed, non-provisional submissions counted; unseen question titles hidden.")
