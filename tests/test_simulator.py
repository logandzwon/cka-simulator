import json
from collections import Counter
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess
import yaml

from cka import lab, session
from cka.questions import make, grade_task, DOMAINS, Task, Check

class BankTests(unittest.TestCase):
    def test_distribution_and_determinism(self):
        for seed in range(30):
            tasks,fault=make(seed)
            self.assertEqual(len(tasks),17)
            self.assertEqual(len({t.id for t in tasks}),17)
            counter=Counter()
            for t in tasks:
                counter[t.domain]+=t.points
                self.assertIn(t.context,["exam-a","exam-b"])
                self.assertTrue(t.prompt and t.solution and t.hint)
                for m in t.manifests:
                    self.assertEqual(m,yaml.safe_load(yaml.safe_dump(m)))
            self.assertEqual(dict(counter),DOMAINS)
            self.assertEqual([t.prompt for t in tasks],[t.prompt for t in make(seed)[0]])
        self.assertGreater(len({make(i)[1] for i in range(30)}),1)
        self.assertNotEqual(make(42)[0][0].prompt,make(43)[0][0].prompt)

    def test_partial_credit_and_error(self):
        def missing(_):
            raise subprocess.CalledProcessError(1,"kubectl",stderr="Error from server (NotFound): pod not found")
        def offline(_):
            raise subprocess.CalledProcessError(1,"kubectl",stderr="connection refused")
        t=Task("test","storage","exam-a","p","h","s",[
            Check(2,"success",lambda _:True),Check(3,"missing",missing),
            Check(5,"offline",offline)])
        g=grade_task(t)
        self.assertEqual(g["earned"],2)
        self.assertIsNone(g["checks"][1]["error"])
        self.assertIn("connection refused",g["checks"][2]["error"])
        self.assertEqual(session.summary([g]),(2,{"storage":[2,10]},1))

    @patch("cka.questions.lab.get")
    @patch("cka.questions.lab.kubectl")
    def test_service_grader(self,kubectl,get):
        task=make(42)[0][7]
        import re
        port=int(re.search(r"service port (\d+)",task.prompt).group(1))
        get.side_effect=[{"spec":{"type":"ClusterIP","selector":{"app":"web"},"ports":[{"port":port,"targetPort":80}]}},
                         {"items":[{"endpoints":[{"conditions":{"ready":True},"addresses":["10.244.0.7"]}]}]}]
        self.assertEqual(grade_task(task)["earned"],5)

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.dir=Path(self.temp.name)
        self.p1=patch.object(session,"STATE",self.dir)
        self.p2=patch.object(session,"DB",self.dir/"db.sqlite3")
        self.p1.start(); self.p2.start()
        self.addCleanup(self.temp.cleanup); self.addCleanup(self.p1.stop); self.addCleanup(self.p2.stop)

    def test_timer_progress_and_submit(self):
        now=time.time()
        sid=session.create(42,"exam",120,now)
        self.assertEqual(session.remaining(session.read(sid),now),7200)
        self.assertEqual(session.remaining(session.read(sid),now+7201),0)
        session.progress(sid,"Q01","flag")
        session.progress(sid,"Q01","done")
        self.assertEqual(session.read(sid)["progress"]["Q01"],{"flag":True,"done":True})
        with self.assertRaises(RuntimeError): session.create(2,"exam",120)
        with patch("cka.session.grade_task",side_effect=lambda t:{"id":t.id,"domain":t.domain,"possible":t.points,"earned":t.points,"checks":[]}):
            result=session.submit(sid)
        self.assertEqual(session.read(sid)["status"],"submitted")
        self.assertEqual(session.summary(result)[0],100)
        with self.assertRaises(RuntimeError): session.submit(sid)

    def test_expired_session(self):
        sid=session.create(42,"exam",120,time.time()-7300)
        with self.assertRaises(RuntimeError): session.submit(sid)
        self.assertEqual(session.read(sid)["status"],"expired")

    def test_untimed_and_abandon(self):
        sid=session.create(8,"study",None)
        self.assertIsNone(session.remaining(session.read(sid)))
        session.abandon()
        self.assertEqual(session.read(sid)["status"],"abandoned")

class IsolationTests(unittest.TestCase):
    def test_private_lima_home(self):
        with patch("cka.lab.run") as run:
            lab.lima("list")
            self.assertEqual(run.call_args.kwargs["env"]["LIMA_HOME"], str(lab.LIMA))
            self.assertNotIn("KUBECONFIG",run.call_args.kwargs["env"])
        with self.assertRaises(ValueError): lab.name("my-production-vm")
        with self.assertRaises(ValueError): lab.kubectl("prod","get","nodes")
        cfg=lab.machine_config("a-cp",yaml.safe_load(lab.CONFIG.read_text()))
        self.assertEqual(cfg["mounts"],[])
        self.assertEqual(cfg["vmType"],"vz")
        self.assertEqual(cfg["arch"],"aarch64")
        self.assertFalse(cfg["ssh"]["loadDotSSHPubKeys"])
        self.assertFalse(cfg["ssh"]["forwardAgent"])
    def test_playbook_shape(self):
        plays=yaml.safe_load((lab.ROOT/"ansible/prepare.yml").read_text())
        self.assertEqual([p["hosts"] for p in plays],["all","nodes","localhost","control_planes","workers","control_planes"])

if __name__=="__main__": unittest.main()
