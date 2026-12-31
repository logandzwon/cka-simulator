import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch, MagicMock
import yaml
from cka import bank_v3 as b, bank_v2 as v2, session, history_v2

class RealismBankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank,_=b.build(42)
    def test_count_and_original_bank_unchanged(self):
        old,_=v2.build(42)
        self.assertEqual(len(old),108)
        self.assertEqual(len(self.bank),143)
        self.assertEqual(len({s.title for s in self.bank.values()}),143)
        self.assertEqual(len({s.task.prompt for s in self.bank.values()}),143)
        for key,val in old.items():
            self.assertEqual(self.bank[key].task.prompt,val.task.prompt)
        for key,s in self.bank.items():
            self.assertGreaterEqual(len(s.task.checks),2,key)
            for m in s.task.manifests:
                self.assertEqual(m,yaml.safe_load(yaml.safe_dump(m)))
    def test_profile_weights_determinism_and_fault_isolation(self):
        for profile in ("standard","full"):
            for seed in range(28):
                p=b.plan(seed,profile=profile)
                if seed==0: self.assertEqual(p,b.plan(seed,profile=profile))
                entries,_=b.materialize(seed,p)
                self.assertEqual(len(entries),17)
                self.assertEqual(sum(s.task.points for s in entries),100)
                self.assertEqual(sum(s.key.startswith("X") for s in entries),5)
                self.assertEqual(sum(bool(s.legacy) for s in entries),4)
                totals=Counter()
                for s in entries: totals[s.task.domain]+=s.task.points
                self.assertEqual(dict(totals),b.DOMAINS)
                self.assertEqual(len({s.key for s in entries}),17)
                if profile=="standard": self.assertFalse(any(getattr(s,"experimental",False) for s in entries))
                if any(s.group=="b-exclusive" for s in entries):
                    self.assertEqual(sum(s.task.context=="exam-b" for s in entries),1)
    def test_exclusive_fault_rejected_both_orders(self):
        bad=self.bank["XT01"]; other=self.bank["A17"]
        self.assertFalse(b.compatible(bad,[other]))
        self.assertFalse(b.compatible(other,[bad]))
    def test_focus_and_addon_budget(self):
        p=b.plan(43,"study",profile="full",focus="XT01")
        entries,_=b.materialize(43,p)
        self.assertIn("XT01",[s.key for s in entries])
        self.assertEqual(sum(s.task.context=="exam-b" for s in entries),1)
        self.assertLessEqual(len({s.addon for s in entries if getattr(s,"addon",None)}),1)
        self.assertFalse(b.compatible(self.bank["XN03"],[self.bank["XW04"]]))
        with self.assertRaises(RuntimeError): b.plan(42,focus="XW02")
        with self.assertRaises(RuntimeError): b.plan(42,"study",focus="XT01")
        self.assertIn("XW02",[x["key"] for x in b.plan(42,"practice",focus="XW02")["selection"]])
    def test_v2_saved_plan_exact(self):
        p=v2.plan(12)
        old=v2.tasks_for(12,p); new=b.tasks_for(12,p)
        self.assertEqual([(t.bank_key,t.prompt,t.points) for t in old],[(t.bank_key,t.prompt,t.points) for t in new])
        self.assertEqual(b.plan(12,profile="v2"),p)
    def test_history_roundtrip_and_weighted_partial_credit(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(session,"STATE",Path(tmp)),patch.object(session,"DB",Path(tmp)/"results.sqlite3"):
            old=v2.plan(42)
            sid=session.create(42,"practice",None,plan=old)
            session.abandon()
            p=b.plan(43,"study",history={"XA01":{"attempts":1,"mean":0,"last":0}})
            sid2=session.create(43,"study",None,plan=p)
            self.assertEqual(session.read(sid)["plan"],old)
            self.assertEqual(session.read(sid2)["plan"],p)
            keys=[t.bank_key for t in session.tasks_for(session.read(sid2))]
            def grade(t):return {"id":t.id,"domain":t.domain,"context":t.context,"prompt":t.prompt,"solution":t.solution,"bank_key":t.bank_key,"possible":t.points,"earned":t.points-1,"checks":[]}
            with patch.object(v2,"grade",side_effect=grade): results=session.submit(sid2)
            self.assertEqual(session.summary(results)[0],83)
            self.assertEqual([r["bank_key"] for r in results],keys)
            self.assertEqual(history_v2.stats(session.list_sessions())[keys[0]]["attempts"],1)
    def test_quantity_and_calculated_request(self):
        self.assertEqual(b.quantity("2000m","cpu"),2000)
        self.assertEqual(b.quantity("2","cpu"),2000)
        self.assertEqual(b.quantity("2097152Ki","memory"),2048)
        r=MagicMock()
        r.resource.return_value={"spec":{"template":{"spec":{"containers":[{"resources":{"requests":{"cpu":"100m","memory":"80Mi"},"limits":{"cpu":"200m","memory":"160Mi"}}}]}}}}
        with patch.object(b.lab,"get",return_value={"status":{"allocatable":{"cpu":"2","memory":"2097152Ki"}}}):
            self.assertTrue(b.resource_budget_ok(r,"x",15,False))
            self.assertTrue(b.resource_budget_ok(r,"x",15,True))
            self.assertFalse(b.resource_budget_ok(r,"x",20,False))
    def test_addon_setup_precedes_fixtures_and_no_unselected(self):
        s=self.bank["XW04"]
        calls=[]
        with patch("cka.imagecache.ensure_images"),patch.object(b,"addon",side_effect=lambda n:calls.append(("addon",n))),patch.object(b.lab,"output",return_value="/home/student"),patch.object(b.lab,"apply",side_effect=lambda c,m:calls.append(("apply",m["kind"]))),patch.object(b.lab,"kubectl"):
            b.setup_scenarios([s],"masked")
        self.assertEqual(calls[0],("addon","metrics"))
        self.assertEqual([x for x in calls if x[0]=="addon"],[("addon","metrics")])
    def test_faults_injected_last(self):
        s=self.bank["XT01"]; safe=self.bank["XW05"]; calls=[]
        s.after=lambda:calls.append("fault")
        with patch("cka.imagecache.ensure_images"),patch.object(b.lab,"output",return_value="/home/student"),patch.object(b.lab,"apply",side_effect=lambda *a:calls.append("apply")),patch.object(b.lab,"kubectl"),patch.object(b.lab,"guest"):
            b.setup_scenarios([s,safe],"masked")
        self.assertEqual(calls[-1],"fault")
        self.assertIn("apply",calls)
    def test_negative_tls_or_network_checks(self):
        with patch.object(b,"cmdok",return_value=lambda r:False):
            r=MagicMock(); r.spec.return_value={"clusterIP":"10.96.1.2"}
            self.assertFalse(b.tls_probe(r,"sandbox","1.3"))

if __name__=="__main__": unittest.main()
