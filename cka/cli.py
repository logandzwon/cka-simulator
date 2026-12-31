from __future__ import annotations
import argparse, secrets, sys, subprocess, time, fcntl
from contextlib import contextmanager
from . import lab, session
from .questions import make, setup
from . import bank_v3, history_v2

@contextmanager
def lock():
    lab.STATE.mkdir(mode=0o700,exist_ok=True)
    with open(lab.STATE/"lifecycle.lock","a") as f:
        try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError("Another simulator lifecycle/exam command is active.")
        yield

def ui(sid):
    from .ui import ExamApp
    result=ExamApp(sid).run()
    if result: print(result)

def show_review(id=None):
    s=session.read(id)
    if s["status"]!="submitted":
        raise RuntimeError(f"Session {s['id']} is {s['status']}; no completed review available.")
    results=s["results"]
    score,domains,errors=session.summary(results)
    label="PROVISIONAL — grader errors" if errors else "PASS" if score>=66 else "NOT PASS"
    print(f"Session {s['id']} | seed {s['seed']} | {score}/100 | {label}")
    for domain,(earned,total) in domains.items(): print(f"  {domain:18} {earned:2}/{total}")
    # New reviews use immutable result snapshots; old sessions use original bank.
    if s.get("plan") and all("prompt" in r and "solution" in r for r in results):
        for r in results:
            print(f"\n{r['id']} | {r['context']} | {r['earned']}/{r['possible']}\n{r['prompt']}")
            for c in r["checks"]:
                print(f"  {c['earned']}/{c['possible']} {c['description']}"+(f" [grader error: {c['error']}]" if c["error"] else ""))
            print("Solution:",r["solution"])
        return
    tasks=session.tasks_for(s)
    for t,r in zip(tasks,results):
        print(f"\n{t.id} | {t.context} | {r['earned']}/{r['possible']}\n{t.prompt}")
        for c in r["checks"]:
            print(f"  {c['earned']}/{c['possible']} {c['description']}"+(f" [grader error: {c['error']}]" if c["error"] else ""))
        print("Solution:",t.solution)

def main(argv=None):
    p=argparse.ArgumentParser(description="Independent local CKA practice simulator")
    sub=p.add_subparsers(dest="cmd",required=True)
    for c in ("doctor","provision","resume","shell","status","history"):
        sub.add_parser(c)
    for c in ("reset","destroy"):
        a=sub.add_parser(c); a.add_argument("--yes",action="store_true")
    a=sub.add_parser("cache")
    cache_sub=a.add_subparsers(dest="cache_cmd",required=True)
    cache_sub.add_parser("status")
    cache_sub.add_parser("warm")
    clear=cache_sub.add_parser("clear")
    clear.add_argument("--yes",action="store_true")
    a=sub.add_parser("start")
    a.add_argument("--mode",choices=["study","practice","exam"],default="exam")
    a.add_argument("--seed",type=int)
    a.add_argument("--legacy",action="store_true",help="Use original 17-question exam")
    a.add_argument("--profile",choices=["standard","full","v2"],default="standard",help="full enables experimental live addons and control-plane faults")
    a.add_argument("--focus",help="Include stable objective ID in study/practice (not exam)")
    a.add_argument("--minutes",type=int,help="Practice mode only; exam is always 120 minutes")
    a=sub.add_parser("review"); a.add_argument("--id",type=int)
    a=sub.add_parser("questions"); a.add_argument("--seed",type=int,default=42)
    a.add_argument("--legacy",action="store_true")
    a.add_argument("--profile",choices=["standard","full","v2"],default="standard")
    sub.add_parser("bank",help="Display objective counts without spoilers")
    sub.add_parser("question-history",help="Progress by objective (no answers)")
    args=p.parse_args(argv)
    try:
        if args.cmd=="doctor": lab.doctor()
        elif args.cmd=="questions":
            print("Preview only: do not use this seed for a blind exam.")
            tasks=make(args.seed)[0] if args.legacy else bank_v3.tasks_for(args.seed,bank_v3.plan(args.seed,profile=args.profile))
            for t in tasks: print(f"\n{t.id} | {t.context} | {t.points} points\n{t.prompt}")
        elif args.cmd=="bank":
            bank,_=bank_v3.build(42)
            standard=sum(not getattr(s,"experimental",False) for s in bank.values())
            print(f"Bank v{bank_v3.VERSION}: {len(bank)} objectives ({standard} standard; {len(bank)-standard} full-profile only); 17 sampled per 100-point exam")
            for d,w in bank_v3.DOMAINS.items():
                print(f"  {d:18} {sum(x.task.domain==d for x in bank.values()):3} objectives | {w} points")
        elif args.cmd=="question-history":
            history_v2.show(session.list_sessions())
        elif args.cmd=="shell":
            s=session.read()
            if s["status"]!="running" or session.remaining(s)==0: raise RuntimeError("No active exam shell session.")
            lab.shell()
        elif args.cmd=="review": show_review(args.id)
        elif args.cmd=="history":
            for s in session.list_sessions():
                result=s["results"]
                score=session.summary(__import__("json").loads(result))[0] if result and s["status"]=="submitted" else "-"
                print(f"{s['id']:4} {s['mode']:8} {s['status']:10} seed={s['seed']} score={score}")
        elif args.cmd=="status":
            s=session.read()
            print(f"Session {s['id']} | {s['mode']} | {s['status']} | seed {s['seed']} | remaining seconds: {session.remaining(s)}")
        else:
            with lock():
                if args.cmd=="cache":
                    from . import imagecache
                    if args.cache_cmd=="status":
                        imagecache.status()
                    elif args.cache_cmd=="warm":
                        imagecache.prepare(populate_only=True)
                    elif args.cache_cmd=="clear":
                        if args.yes or input("Delete ONLY local image cache archives? [y/N] ").lower()=="y":
                            imagecache.clear()
                elif args.cmd=="provision": lab.provision()
                elif args.cmd in ("reset","destroy"):
                    if not args.yes and input("Delete ONLY the five simulator VMs and abandon any active session? [y/N] ").lower()!="y": return 0
                    session.abandon()
                    lab.destroy()
                    if args.cmd=="reset": lab.provision()
                elif args.cmd=="start":
                    import textual  # Fail before changing the lab if the UI dependency is absent.
                    if args.minutes is not None and (args.mode!="practice" or args.minutes<1):
                        p.error("--minutes must be positive and is permitted only in practice mode")
                    seed=args.seed if args.seed is not None else secrets.randbelow(2**31)
                    if not -(2**63)<=seed<2**63: p.error("seed outside SQLite integer range")
                    if any(x["status"] in ("running","grading") for x in session.list_sessions()):
                        raise RuntimeError("An active session exists. Resume or reset first.")
                    if args.legacy and args.focus: raise RuntimeError("--focus cannot be combined with --legacy")
                    selected=None if args.legacy else bank_v3.plan(seed,args.mode,history_v2.stats(session.list_sessions()) if args.mode=="study" else None,profile=args.profile,focus=args.focus)
                    if selected is not None:
                        bank_v3.tasks_for(seed,selected)
                    lab.mark_dirty()
                    if selected is None:
                        setup(seed)
                    else:
                        bank_v3.setup(seed,selected)
                    sid=session.create(seed,args.mode,120 if args.mode=="exam" else args.minutes,plan=selected)
                    print("Open a second terminal and run cka shell (via docker compose exec simulator on Linux).")
                    ui(sid)
                elif args.cmd=="resume":
                    s=session.read()
                    if s["status"]!="running": raise RuntimeError(f"Session is {s['status']}; run cka review or reset.")
                    if session.remaining(s)==0:
                        session.expire(s["id"])
                        raise RuntimeError("Timer expired while panel was closed. No score recorded; reset to retry.")
                    ui(s["id"])
        return 0
    except (RuntimeError,FileNotFoundError,subprocess.CalledProcessError,subprocess.TimeoutExpired,KeyboardInterrupt) as e:
        print(f"cka: {e}",file=sys.stderr)
        if isinstance(e,subprocess.CalledProcessError) and e.stderr: print(e.stderr,file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
