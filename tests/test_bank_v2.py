import json
import sqlite3
import subprocess
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch, MagicMock

import yaml
from cka import bank_v2 as b, history_v2 as h, session, lab

class BankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank,_=b.build(42)

    def test_distinct_objectives(self):
        bank=self.bank
        self.assertGreaterEqual(len(bank),100)
        self.assertEqual(len({s.title for s in bank.values()}),len(bank))
        self.assertEqual(len({s.task.prompt for s in bank.values()}),len(bank))
        self.assertEqual(sum(bool(s.legacy) for s in bank.values()),17)
        for k,s in bank.items():
            self.assertGreaterEqual(len(s.task.checks),2,k)
            self.assertTrue(s.task.prompt and s.task.hint and s.task.solution,k)
            self.assertIn(s.task.context,("exam-a","exam-b"))
            for node,args in s.actions:
                self.assertIn(node,lab.MACHINES)
            for m in s.task.manifests:
                self.assertEqual(m,yaml.safe_load(yaml.safe_dump(m)),k)

    def test_distribution_and_determinism(self):
        exposed=set()
        for seed in range(120):
            p=b.plan(seed)
            if seed<3: self.assertEqual(p,b.plan(seed))
            tasks,_=b.materialize(seed,p)
            domain=Counter()
            groups=Counter(s.group for s in tasks if s.group)
            self.assertTrue(all(x==1 for x in groups.values()))
            self.assertEqual(len(tasks),17)
            self.assertEqual(len({s.key for s in tasks}),17)
            for s in tasks:
                exposed.add(s.key)
                domain[s.task.domain]+=s.task.points
                self.assertTrue(all(c.points>0 for c in s.task.checks))
            self.assertEqual(dict(domain),b.DOMAINS)
        self.assertEqual(exposed,set(self.bank))

    def test_exam_unbiased_study_prioritizes_weak(self):
        weak="L03"
        hist={k:{"attempts":3,"mean":1,"last":1} for k in self.bank}
        hist[weak]={"attempts":3,"mean":0,"last":0}
        hits=[0,0]
        for seed in range(70):
            p=b.plan(seed,"exam",hist)
            self.assertEqual(p,b.plan(seed,"exam"))
            q=b.plan(seed,"study",hist)
            hits[0]+=weak in [x["key"] for x in p["selection"]]
            hits[1]+=weak in [x["key"] for x in q["selection"]]
        self.assertGreater(hits[1],hits[0]*2)

    def test_subset_exact_and_missing(self):
        self.assertTrue(b.subset({"a":[{"x":2,"extra":1},{"x":1}]},{"a":[{"x":1},{"x":2}]}))
        self.assertFalse(b.subset([{"x":1}],[{"x":1},{"x":1}]))
        self.assertFalse(b.exact([{"x":1},{"x":2}],[{"x":1}]))
        self.assertTrue(b.exact([{"x":1},{"x":2}],[{"x":2},{"x":1}]))
        check=b.fieldcheck("pod","task","test","spec.dnsPolicy","ClusterFirst")[1]
        reader=MagicMock(); reader.resource.return_value={}
        self.assertFalse(check(reader))

    def test_security_criterion_not_overbroad(self):
        s=self.bank["N09"]
        # Exact policy permits DNS only; extra rule must fail.
        r=MagicMock()
        spec={"egress":[{"to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"kube-system"}},"podSelector":{"matchLabels":{"k8s-app":"kube-dns"}}}],"ports":[{"port":53,"protocol":"TCP"},{"port":53,"protocol":"UDP"}]}]}
        r.spec.return_value=spec
        c=s.task.checks[-1]
        self.assertTrue(c.test(r))
        spec["egress"].append({})
        self.assertFalse(c.test(r))

    def test_partial_points_and_infra_error(self):
        t=b.Task("Q01","storage","exam-a","p","h","s",[
            b.Check(2,"good",lambda r:True),b.Check(1,"wrong",lambda r:False),
            b.Check(2,"offline",lambda r:(_ for _ in ()).throw(subprocess.CalledProcessError(1,"kubectl",stderr="connection refused")))])
        t.bank_key="S01"
        result=b.grade(t)
        self.assertEqual(result["earned"],2)
        self.assertEqual(result["bank_key"],"S01")
        self.assertIn("connection refused",result["checks"][2]["error"])
        self.assertEqual(result["prompt"],"p")

    def test_fault_setup_only_selected_and_cache(self):
        # Simulate one task and prove no legacy global worker fault or pull.
        s=self.bank["T23"]
        with patch.object(b,"materialize",return_value=([s],"masked")),patch("cka.imagecache.ensure_images") as cache,patch.object(lab,"output",return_value="/home/student"),patch.object(lab,"apply") as apply,patch.object(lab,"guest") as guest,patch.object(b,"_inject_legacy_fault") as fault:
            b.setup(42,{"unused":True})
            cache.assert_called_once_with({b.NGINX:lab.NODES,b.BUSY:lab.NODES})
            apply.assert_not_called(); fault.assert_not_called()
            guest.assert_called_once()
            self.assertEqual(guest.call_args.args[0],"b-cp")

    def test_gateway_manifest_guard(self):
        with self.assertRaises(RuntimeError): b.validate_gateway([{"kind":"Deployment","metadata":{"name":"unexpected"}}])
        docs=[{"kind":"CustomResourceDefinition","metadata":{"name":x+".gateway.networking.k8s.io"}} for x in ("gatewayclasses","gateways","httproutes")]
        b.validate_gateway(docs)

class HistoryTests(unittest.TestCase):
    def test_legacy_and_provisional(self):
        r={"id":"Q03","domain":"architecture","earned":0,"possible":6,"checks":[]}
        bad=dict(r,earned=6,checks=[{"error":"offline"}])
        rows=[{"status":"submitted","results":json.dumps([bad])},{"status":"submitted","results":json.dumps([r])}]
        hist=h.stats(rows)
        self.assertEqual(hist["L03"]["attempts"],1)
        self.assertEqual(hist["L03"]["last"],0)

    def test_sqlite_migration_and_saved_study_selection(self):
        with tempfile.TemporaryDirectory() as d,patch.object(session,"STATE",Path(d)),patch.object(session,"DB",Path(d)/"results.sqlite3"):
            # Recreate legacy schema and row without a session_plans table.
            db=sqlite3.connect(session.DB)
            db.executescript("""CREATE TABLE sessions (id INTEGER PRIMARY KEY, seed INTEGER NOT NULL, mode TEXT NOT NULL,
              started REAL NOT NULL, deadline REAL, status TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '{}', results TEXT, finished REAL);
              INSERT INTO sessions(id,seed,mode,started,status,results) VALUES(1,42,'exam',0,'submitted','[]');""")
            db.close()
            self.assertIsNone(session.read(1)["plan"])
            self.assertEqual(len(session.tasks_for(session.read(1))),17)
            selection=b.plan(812,"study",{"L03":{"attempts":1,"mean":0,"last":0}})
            sid=session.create(812,"study",None,plan=selection)
            self.assertEqual(session.read(sid)["plan"],selection)
            keys=[t.bank_key for t in session.tasks_for(session.read(sid))]
            with patch("cka.bank_v2.grade",side_effect=lambda t:{"id":t.id,"bank_key":t.bank_key,"domain":t.domain,"earned":t.points,"possible":t.points,"checks":[],"prompt":t.prompt,"solution":t.solution,"context":t.context}):
                results=session.submit(sid)
            self.assertEqual([r["bank_key"] for r in results],keys)
            self.assertEqual(session.summary(results)[0],100)
            self.assertEqual(session.read(1)["results"],[])
            self.assertEqual(session.read(sid)["status"],"submitted")
