"""Textual question panel; candidate commands run in a separate Ubuntu shell."""
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Header, Footer, Static, Button, ListView, ListItem, Label
from textual.binding import Binding
from rich.text import Text
from . import session
from .questions import make, grade_task

class ExamApp(App):
    CSS = """
    #top { height: 3; padding: 0 1; background: $panel; }
    #nav { width: 23; border-right: solid $primary; }
    #body { width: 1fr; padding: 1 2; }
    #prompt { height: auto; margin-bottom: 1; }
    #detail { height: auto; }
    #controls { height: auto; padding: 0 1; }
    Button { min-width: 8; margin-right: 1; }
    """
    BINDINGS=[
        Binding("c","copy_question","Copy question"),Binding("n","next","Next"),Binding("p","previous","Previous"),
        Binding("f","flag","Flag"),Binding("d","done","Mark done"),
        Binding("h","hint","Hint"),Binding("g","grade","Check"),
        Binding("s","submit","Submit"),Binding("q","quit","Exit / resume"),
    ]
    def __init__(self,id):
        super().__init__()
        self.sid=id
        self.exam_state=session.read(id)
        self.tasks=session.tasks_for(self.exam_state)
        self.index=0
        self.busy=False
        self.confirming=False
        self.title="Local CKA simulator"

    def compose(self)->ComposeResult:
        yield Header()
        yield Static("",id="top")
        with Horizontal():
            with Vertical(id="nav"):
                yield ListView(*[ListItem(Label(t.id),id="item-"+t.id) for t in self.tasks],id="questions")
            with VerticalScroll(id="body"):
                yield Static("",id="prompt")
                yield Static("",id="detail")
        with Horizontal(id="controls"):
            yield Button("Previous",id="previous")
            yield Button("Next",id="next")
            yield Button("Flag",id="flag")
            yield Button("Done",id="done")
            if self.exam_state["mode"]!="exam":
                yield Button("Hint",id="hint")
                yield Button("Check",id="grade")
            yield Button("Submit",id="submit",variant="primary")
        yield Footer()

    def on_mount(self):
        self.query_one("#questions").index=0
        self.refresh_question()
        self.set_interval(1,self.tick)
        self.tick()

    def tick(self):
        remain=session.remaining(self.exam_state)
        clock="Untimed" if remain is None else f"{remain//3600:02}:{remain%3600//60:02}:{remain%60:02}"
        done=sum(bool(v.get("done")) for v in self.exam_state["progress"].values())
        self.query_one("#top",Static).update(Text(f"{self.exam_state['mode'].upper()}  |  {clock}  |  Marked done {done}/{len(self.tasks)}  |  Second terminal: cka shell (Compose exec on Linux)"))
        if remain==0 and not self.busy:
            self.begin_submit(auto=True)

    def refresh_question(self):
        self.exam_state=session.read(self.sid)
        t=self.tasks[self.index]
        flags=self.exam_state["progress"]
        for x in self.tasks:
            v=flags.get(x.id,{})
            self.query_one("#item-"+x.id+" Label",Label).update(Text(f"{x.id}  {'✓' if v.get('done') else '·'} {'⚑' if v.get('flag') else ' '}  {x.points:2} pts"))
        self.query_one("#prompt",Static).update(Text(f"{t.id} — {t.domain.title()} — {t.points} points\n\nContext: {t.context}\n\n{t.prompt}\n\nBefore working: kubectl config use-context {t.context}"))
        self.query_one("#detail",Static).update("")
        self.confirming=False

    def on_list_view_highlighted(self,event):
        if event.item is None or self.busy: return
        n=self.query_one("#questions",ListView).index
        if n is not None and 0<=n<len(self.tasks):
            self.index=n
            self.refresh_question()

    def on_button_pressed(self,event):
        if hasattr(self,"action_"+event.button.id):
            getattr(self,"action_"+event.button.id)()

    def move(self,offset):
        if not self.busy:
            self.index=max(0,min(len(self.tasks)-1,self.index+offset))
            self.query_one("#questions",ListView).index=self.index
            self.refresh_question()
    def action_next(self): self.move(1)
    def action_previous(self): self.move(-1)
    def action_flag(self):
        if not self.busy:
            session.progress(self.sid,self.tasks[self.index].id,"flag")
            self.refresh_question()
    def action_done(self):
        if not self.busy:
            session.progress(self.sid,self.tasks[self.index].id,"done")
            self.refresh_question()
    def action_copy_question(self):
        import subprocess
        t = self.tasks[self.index]
        subprocess.run(
            ["pbcopy"],
            input=f"{t.id} | {t.context}\n\n{t.prompt}",
            text=True,
            check=True
        )
        self.notify("Question copied to clipboard.")

    def action_hint(self):
        if not self.busy and self.exam_state["mode"]!="exam":
            t=self.tasks[self.index]
            msg=t.hint+("\n\nSolution:\n"+t.solution if self.exam_state["mode"]=="study" else "")
            self.query_one("#detail",Static).update(Text(msg))
    def action_grade(self):
        if self.busy or self.exam_state["mode"]=="exam": return
        if session.remaining(self.exam_state)==0: return self.begin_submit(auto=True)
        self.busy=True
        t=self.tasks[self.index]
        self.query_one("#detail",Static).update("Checking task...")
        def worker():
            result=grade_task(t)
            lines=[f"{result['earned']}/{result['possible']} points"]
            lines.extend(f"{c['earned']}/{c['possible']} {c['description']}"+(f" (error: {c['error']})" if c['error'] else "") for c in result["checks"])
            if self.exam_state["mode"]=="practice": lines.extend(["","Solution:",t.solution])
            self.call_from_thread(self.checked,"\n".join(lines))
        self.run_worker(worker,thread=True)
    def checked(self,msg):
        self.busy=False
        self.query_one("#detail",Static).update(Text(msg))
        self.tick()
    def action_submit(self):
        if self.busy: return
        if self.confirming: self.begin_submit(auto=False)
        else:
            self.confirming=True
            self.query_one("#detail",Static).update("Press Submit again to finalize. Stop making changes in the exam shell.")
    def begin_submit(self,auto):
        if self.busy: return
        self.busy=True
        self.query_one("#detail",Static).update("Time is up. Grading..." if auto else "Grading...")
        def worker():
            try:
                results=session.submit(self.sid,auto=auto,callback=lambda i,n,q:self.call_from_thread(self.show_grading,i,n,q))
                score,_,errors=session.summary(results)
                self.call_from_thread(self.exit,f"Score: {score}/100"+(" (grader errors; provisional)" if errors else "")+". Run cka review.")
            except Exception as exc:
                self.call_from_thread(self.exit,"Submission failed: "+str(exc))
        self.run_worker(worker,thread=True)
    def show_grading(self,i,n,q):
        self.query_one("#detail",Static).update(Text(f"Grading {q} ({i}/{n}) — stop making changes."))
    def action_quit(self):
        if not self.busy:
            self.exit("Session saved; timer continues. Run cka resume.")
