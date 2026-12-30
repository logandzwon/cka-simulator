"""Version 2 bank: independent objectives, seeded fixtures, and observable state.
Do not modify existing IDs or their definitions after release; add a new version.
"""
from __future__ import annotations
import copy
import hashlib
import json
import random
import shlex
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
import yaml
from . import lab
from .questions import (Check, Task, Reader, make as legacy_make, obj, deploy, svc,
                        namespace, NGINX, BUSY, DOMAINS, grade_task)

VERSION = 2
QUOTAS = {"architecture": (7,6,6,6), "workloads": (5,5,5),
          "networking": (5,5,5,5), "storage": (5,5), "troubleshooting": (8,8,7,7)}
LEGACY_NAMES = ("namespace RBAC", "Helm installation", "etcd snapshot", "structural CRD",
                "scale and CPU requests", "node selector", "CPU autoscaling", "ClusterIP",
                "NodePort", "ingress NetworkPolicy", "DNS lookup", "static hostPath PV",
                "PVC and persistent data", "invalid image", "incorrect service selector",
                "unsatisfiable node selector", "kubelet service fault")

@dataclass
class Scenario:
    key: str
    title: str
    task: Task
    files: dict = field(default_factory=dict)  # terminal-relative to ~/exam
    actions: list = field(default_factory=list)  # (node, command tuple)
    waits: list = field(default_factory=list)  # kubectl arguments
    group: str = ""  # at most one selected from a conflicting group
    legacy: int = 0
    gateway: bool = False

def getpath(data, path):
    for part in path.split("."):
        if isinstance(data, list):
            try: data = data[int(part)]
            except (IndexError, ValueError): return None
        elif isinstance(data, dict): data = data.get(part)
        else: return None
    return data

def subset(actual, expected):
    """Object key subset; list entries matched one-to-one, order independent.
    Use exact() for security-sensitive rules where extras are not acceptable.
    """
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and subset(actual[k], v) for k,v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list): return False
        def match(i, remaining):
            if i == len(expected): return True
            return any(subset(v, expected[i]) and match(i+1, remaining[:j]+remaining[j+1:])
                       for j,v in enumerate(remaining))
        return match(0, actual)
    return actual == expected

def exact(actual, expected):
    return strict_rules(actual,expected)

def deepmerge(base, changes):
    result = copy.deepcopy(base)
    for k,v in changes.items():
        if isinstance(v,dict) and isinstance(result.get(k),dict): result[k] = deepmerge(result[k],v)
        else: result[k] = copy.deepcopy(v)
    return result

def pod(ns, name="task", image=BUSY, **spec):
    return obj("Pod",name,ns,spec={"containers":[{"name":"task","image":image,
                "command":["sleep","3600"]}],**spec})

def cm(ns,name,**data): return obj("ConfigMap",name,ns,data=data)
def secret(ns,name,**data): return obj("Secret",name,ns,stringData=data)
def healthy_deploy(r, ns, name="web", replicas=1):
    d = r.resource("deployment",name,ns)
    return (d.get("spec",{}).get("replicas")==replicas and
            d.get("status",{}).get("observedGeneration",0)>=d.get("metadata",{}).get("generation",1)
            and d.get("status",{}).get("availableReplicas",0)==replicas
            and d.get("status",{}).get("updatedReplicas",0)==replicas)

def phase(r, kind, name, ns, value):
    return r.resource(kind,name,ns).get("status",{}).get("phase")==value

def condition(r,kind,name,ns,typ,status="True"):
    return any(c.get("type")==typ and c.get("status")==status
               for c in r.resource(kind,name,ns).get("status",{}).get("conditions",[]))

def fieldcheck(kind,name,ns,path,value,*,strict=False):
    def test(r):
        data=r.resource(kind,name,ns)
        return bool(data) and (exact if strict else subset)(getpath(data,path),value)
    return (f"{kind} {name}: {path}",test)

def exists(kind,name,ns):
    return (f"{kind} {name} exists",lambda r: bool(r.resource(kind,name,ns)))

def shellcheck(node,*args,expected=None,contains=None):
    def test(r):
        result=lab.guest(node,*args,capture=True,check=False,timeout=25)
        out=result.stdout.strip()
        return result.returncode==0 and (expected is None or out==expected) and (contains is None or contains in out)
    return test

def terminal_read(path):
    return lab.output("terminal","cat",path)

def file_yaml(path):
    def check(r):
        try: return yaml.safe_load(terminal_read(path))
        except subprocess.CalledProcessError as e:
            if "No such file" in (e.stderr or ""): return {}
            raise
        except yaml.YAMLError: return {}
    return check

def filecheck(path, spec):
    return ("File configuration "+path,lambda r: subset(file_yaml(path)(r),spec))

def result_file(path, expected):
    def test(r):
        try: return terminal_read(path).strip()==expected
        except subprocess.CalledProcessError as e:
            if "No such file" in (e.stderr or ""): return False
            raise
    return ("Correct contents of "+path,test)

def ready(ns,name="web",replicas=1):
    return ("Deployment rollout healthy",lambda r:healthy_deploy(r,ns,name,replicas))

def running(ns,name="task"):
    return ("Pod Ready",lambda r:phase(r,"pod",name,ns,"Running") and condition(r,"pod",name,ns,"Ready"))

def check_items(doc, paths):
    m=doc["metadata"]; kind=doc["kind"]; name=m["name"]; ns=m.get("namespace")
    return [fieldcheck(kind,name,ns,p,getpath(doc,p),strict=strict) for p,strict in
            [(v,False) if isinstance(v,str) else v for v in paths]]

def yaml_solution(docs):
    return "Apply the following manifest(s) in the indicated context (use kubectl apply -f FILE):\n"+yaml.safe_dump_all(docs,sort_keys=False)

def build(seed):
    rng=random.Random(seed)
    suffix=f"{rng.randrange(1000,9999)}"
    value=rng.choice(["blue","green","amber"])
    bank={}
    old,fault=legacy_make(seed)
    for i,t in enumerate(old,1):
        key=f"L{i:02}"
        bank[key]=Scenario(key,LEGACY_NAMES[i-1],t,legacy=i,group="b-node" if i==17 else "")
    def ns(key): return f"v2-{key.lower()}-{suffix}"
    def add(key,domain,title,prompt,hint,solution,checks,fixtures=(),*,files=None,actions=(),waits=(),group="",cluster="a",namespaced=True,gateway=False):
        assert key not in bank and len(checks)>=2, key
        n=ns(key)
        task=Task(key,domain,"exam-"+cluster,(f"Namespace: {n}\n" if namespaced else "")+prompt,hint,
                  solution,[Check(1,desc,test) for desc,test in checks],
                  ([namespace(n)] if namespaced else [])+list(fixtures))
        bank[key]=Scenario(key,title,task,files or {},list(actions),list(waits),group,0,gateway)
    def create(key,domain,title,prompt,docs,paths,*,fixtures=(),extra=(),hint="Inspect the relevant API with kubectl explain.",files=None,solution=None,gateway=False,namespaced=True,cluster="a"):
        checks=[]
        for doc,ps in zip(docs,paths): checks.extend(check_items(doc,ps))
        checks.extend(extra)
        add(key,domain,title,prompt,hint,solution or yaml_solution(docs),checks,fixtures,files=files,gateway=gateway,namespaced=namespaced,cluster=cluster)
    def repair(key,title,prompt,good,bad,paths,*,extra=(),fixtures=(),hint="Inspect the resource, events and related objects.",solution=None,waits=()):
        add(key,"troubleshooting",title,prompt,hint,solution or yaml_solution([good]),
            check_items(good,paths)+list(extra),list(fixtures)+[bad],waits=waits)
    A="architecture"; W="workloads"; N="networking"; S="storage"
    # Architecture: identities, cluster-level management, extensions, configuration artifacts.
    n=ns("A01")
    role=obj("ClusterRole",n,api="rbac.authorization.k8s.io/v1",rules=[{"apiGroups":[""],"resources":["nodes"],"verbs":["get","list"]}])
    binding=obj("ClusterRoleBinding",n,api="rbac.authorization.k8s.io/v1",roleRef={"apiGroup":"rbac.authorization.k8s.io","kind":"ClusterRole","name":n},subjects=[{"kind":"ServiceAccount","name":"auditor","namespace":n}])
    # Bind n in the checks, not the subsequently reused variable.
    def node_check(verb,n=n):
        def test(r):
            try: return r.kubectl("auth","can-i",verb,"nodes","--as=system:serviceaccount:"+n+":auditor")=="yes"
            except subprocess.CalledProcessError as e:
                if (e.stdout or "").strip()=="no": return False
                raise
        return test
    create("A01",A,"cluster-scoped RBAC",f"Grant existing SA auditor get/list nodes cluster-wide using ClusterRole and ClusterRoleBinding both named {n}. Grant no other rights.",
           [role,binding],[[("rules",True)],["roleRef",("subjects",True)]],fixtures=[obj("ServiceAccount","auditor",n)],extra=[("Effective list permission",node_check("list")),("No deletion permission",lambda r,f=node_check("delete"):not f(r))])
    n=ns("A02")
    role=obj("Role","log-reader",n,"rbac.authorization.k8s.io/v1",rules=[{"apiGroups":[""],"resources":["pods/log"],"verbs":["get"]}])
    binding=obj("RoleBinding","logs",n,"rbac.authorization.k8s.io/v1",roleRef={"apiGroup":"rbac.authorization.k8s.io","kind":"Role","name":"log-reader"},subjects=[{"kind":"ServiceAccount","name":"reader","namespace":n}])
    create("A02",A,"RBAC subresource","Allow existing reader SA to get pod logs, but not exec or get Secrets. Create Role log-reader and RoleBinding logs.",[role,binding],[[("rules",True)],["roleRef",("subjects",True)]],fixtures=[obj("ServiceAccount","reader",n)])
    n=ns("A03")
    sa=obj("ServiceAccount","restricted",n,automountServiceAccountToken=False)
    p=pod(n); p["spec"]["serviceAccountName"]="restricted"
    create("A03",A,"service account token isolation","Create restricted SA with automatic token mounting disabled. Create running task Pod using that SA and busybox:1.36; it must not override automount to true.",[sa,p],[["automountServiceAccountToken"],["spec.serviceAccountName"]],extra=[("Pod does not override token setting",lambda r,n=n:r.spec("pod","task",n).get("automountServiceAccountToken") is not True),running(n)])
    n=ns("A04")
    quota=obj("ResourceQuota","budget",n,spec={"hard":{"pods":"8","requests.cpu":"1","requests.memory":"512Mi","limits.memory":"1Gi"}})
    create("A04",A,"namespace quota","Create ResourceQuota budget: 8 pods, aggregate requests.cpu 1, requests.memory 512Mi, limits.memory 1Gi.",[quota],[["spec.hard.pods","spec.hard.requests.cpu","spec.hard.requests.memory","spec.hard.limits.memory"]])
    n=ns("A05")
    limit=obj("LimitRange","defaults",n,spec={"limits":[{"type":"Container","default":{"cpu":"250m","memory":"128Mi"},"defaultRequest":{"cpu":"50m","memory":"32Mi"}}]})
    create("A05",A,"default resources","Create LimitRange defaults with per-container default CPU 250m, memory 128Mi and default requests CPU 50m, memory 32Mi.",[limit],[["spec.limits"]],extra=[exists("limitrange","defaults",n)])
    n=ns("A06")
    p=pod(n); p["spec"]["containers"][0].update({"securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]},"runAsNonRoot":True,"runAsUser":1000},"command":["sleep","3600"]}); p["spec"]["securityContext"]={"seccompProfile":{"type":"RuntimeDefault"}}
    create("A06",A,"restricted pod admission","Namespace enforces restricted Pod Security. Create running task using busybox:1.36, non-root UID 1000, RuntimeDefault seccomp, all capabilities dropped, and privilege escalation disabled.",[p],[["spec.securityContext","spec.containers.0.securityContext"]],fixtures=[],extra=[running(n)])
    bank["A06"].task.manifests[0]["metadata"]["labels"]={"pod-security.kubernetes.io/enforce":"restricted"}
    n=ns("A07")
    crd=obj("CustomResourceDefinition","reports."+n+".exam.local",api="apiextensions.k8s.io/v1",spec={"group":n+".exam.local","scope":"Cluster","names":{"plural":"reports","singular":"report","kind":"Report"},"versions":[{"name":"v1","served":True,"storage":True,"schema":{"openAPIV3Schema":{"type":"object","properties":{"spec":{"type":"object","properties":{"count":{"type":"integer","minimum":1}},"required":["count"]}},"required":["spec"]}}}]})
    instance=obj("Report","daily",api=n+".exam.local/v1",spec={"count":3})
    create("A07",A,"cluster-scoped custom API",f"Define cluster-scoped CRD reports.{n}.exam.local (kind Report, singular report, version v1 served/storage). Require integer spec.count >=1; create daily with count 3.",[crd,instance],[["spec.scope","spec.names","spec.versions"],["spec.count"]],namespaced=False,solution=yaml_solution([crd])+"\nWait for CRD Established, then apply:\n"+yaml.safe_dump(instance))
    n=ns("A08")
    # CRD installed before candidate; exercise discovery and custom resources rather than defining schema.
    group=n+".exam.local"; name="policies."+group
    crd=obj("CustomResourceDefinition",name,api="apiextensions.k8s.io/v1",spec={"group":group,"scope":"Namespaced","names":{"plural":"policies","singular":"policy","kind":"Policy","shortNames":["plc"]},"versions":[{"name":"v1","served":True,"storage":True,"schema":{"openAPIV3Schema":{"type":"object","properties":{"spec":{"type":"object","properties":{"mode":{"type":"string","enum":["audit","enforce"]}},"required":["mode"]}}}}}]})
    instance=obj("Policy","baseline",n,group+"/v1",spec={"mode":"enforce"})
    add("A08",A,"custom resource discovery","An extension has added a Policy resource. Discover its API group and schema. Create baseline with mode enforce in this namespace.","Use kubectl api-resources and kubectl explain.",yaml_solution([instance]),[exists(name,"baseline",n),fieldcheck(name,"baseline",n,"spec.mode","enforce")],[crd])
    n=ns("A09")
    base=deploy(n); overlay={"apiVersion":"kustomize.config.k8s.io/v1beta1","kind":"Kustomization","resources":["deployment.yaml"],"namePrefix":"prod-","replicas":[{"name":"web","count":2}]}
    desired=deploy(n,"prod-web",replicas=2)
    desired["spec"]["selector"]["matchLabels"]["app"]="web"; desired["spec"]["template"]["metadata"]["labels"]["app"]="web"
    path=f"{n}/app"
    add("A09",A,"Kustomize overlay",f"Use Kustomize in ~/{'exam/'+path} to deploy existing web manifest with prefix prod- and 2 replicas. Retain the original source manifest.","Edit kustomization.yaml and use kubectl apply -k.",yaml.safe_dump(overlay)+f"\nkubectl --context exam-a apply -k ~/exam/{path}",[fieldcheck("deployment","prod-web",n,"spec.replicas",2),ready(n,"prod-web",2),("Kustomization prefix and replicas",lambda r,p=path,o=overlay: subset(read_exam_yaml(p+"/kustomization.yaml"),o))],files={path+"/deployment.yaml":yaml.safe_dump(base),path+"/kustomization.yaml":yaml.safe_dump({"apiVersion":overlay["apiVersion"],"kind":overlay["kind"],"resources":["deployment.yaml"]})})
    # File checks use absolute terminal path resolved when grading, independent of usernames.
    n=ns("A10")
    base=deploy(n); path=f"{n}/overlay"
    overlay={"apiVersion":"kustomize.config.k8s.io/v1beta1","kind":"Kustomization","resources":["deployment.yaml"],"namespace":n,"configMapGenerator":[{"name":"settings","literals":["MODE=production"]}]}
    add("A10",A,"Kustomize generated ConfigMap",f"In ~/exam/{path}, create a Kustomize configMapGenerator named settings with MODE=production, retaining the default hashed name suffix. Apply the directory.","Use configMapGenerator/literals.",yaml.safe_dump(overlay)+f"\nkubectl --context exam-a apply -k ~/exam/{path}",[("Generator definition",lambda r,p=path,o=overlay:subset(read_exam_yaml(p+"/kustomization.yaml"),o)),("Generated ConfigMap content",lambda r,n=n:any(x["metadata"]["name"].startswith("settings-") and x.get("data",{}).get("MODE")=="production" for x in lab.get(r.cluster,"get","cm","-n",n).get("items",[])))],files={path+"/deployment.yaml":yaml.safe_dump(base),path+"/kustomization.yaml":yaml.safe_dump({"apiVersion":overlay["apiVersion"],"kind":overlay["kind"],"namespace":n,"resources":["deployment.yaml"]})})
    n=ns("A11")
    # Helm charts installed as legacy chart by common setup.
    add("A11",A,"Helm values file",f"Install local chart ~/exam/web-chart as release edge using a values file ~/exam/{n}/values.yaml with replicaCount 3. Deployment must be available.","helm upgrade --install -f.",f"mkdir -p ~/exam/{n}; printf 'replicaCount: 3\\n' > ~/exam/{n}/values.yaml; helm upgrade --install edge ~/exam/web-chart -n {n} -f ~/exam/{n}/values.yaml --kube-context exam-a",[("Values file",lambda r,n=n:subset(read_exam_yaml(n+"/values.yaml"),{"replicaCount":3})),("Release deployed",lambda r,n=n:helm_release(r,n,"edge")),fieldcheck("deploy","edge",n,"spec.replicas",3),ready(n,"edge",3)])
    n=ns("A12")
    add("A12",A,"Helm template rendering",f"Render local chart ~/exam/web-chart as release preview with replicaCount 2 into ~/exam/{n}/rendered.yaml; do not install it. Include the namespace in the Helm invocation.","helm template --namespace --set.",f"mkdir -p ~/exam/{n}; helm template preview ~/exam/web-chart -n {n} --set replicaCount=2 > ~/exam/{n}/rendered.yaml",[("Rendered Deployment",lambda r,n=n:any(x.get("kind")=="Deployment" and x.get("metadata",{}).get("name")=="preview" for x in read_exam_docs(n+"/rendered.yaml"))),("Replica count",lambda r,n=n:any(x.get("kind")=="Deployment" and x.get("spec",{}).get("replicas")==2 for x in read_exam_docs(n+"/rendered.yaml"))),("Not installed",lambda r,n=n:bool(read_exam_docs(n+"/rendered.yaml")) and not r.resource("deploy","preview",n) and not helm_release(r,n,"preview"))])
    n=ns("A13")
    # kubeadm config artifact only: no additional control planes or download.
    path=n+"/ha.yaml"; target={"apiVersion":"kubeadm.k8s.io/v1beta4","kind":"ClusterConfiguration","controlPlaneEndpoint":"api.exam.local:6443","networking":{"podSubnet":"10.244.0.0/16","serviceSubnet":"10.96.0.0/12"},"apiServer":{"certSANs":["api.exam.local"]}}
    add("A13",A,"HA kubeadm configuration",f"Prepare ~/exam/{path} as kubeadm v1beta4 ClusterConfiguration for a future HA cluster: stable endpoint api.exam.local:6443, pod subnet 10.244.0.0/16, service subnet 10.96.0.0/12, API server SAN api.exam.local. Do not initialize a cluster.","Use kubeadm config print init-defaults and kubectl documentation.",yaml.safe_dump(target),[("API and endpoint",lambda r,p=path,t=target:subset(read_exam_yaml(p),{k:t[k] for k in ("apiVersion","kind","controlPlaneEndpoint")})),("Network settings",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"networking":t["networking"]})),("API server SAN",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"apiServer":t["apiServer"]}))],namespaced=False)
    n=ns("A14"); path=n+"/init.yaml"
    target={"apiVersion":"kubeadm.k8s.io/v1beta4","kind":"InitConfiguration","nodeRegistration":{"name":"future-cp","criSocket":"unix:///run/containerd/containerd.sock"},"localAPIEndpoint":{"advertiseAddress":"192.0.2.10","bindPort":6443}}
    add("A14",A,"kubeadm init configuration",f"Prepare ~/exam/{path}, kubeadm v1beta4 InitConfiguration for future-cp, containerd CRI socket, API advertise address 192.0.2.10 and port 6443. Do not run init.","Inspect kubeadm defaults; use configuration schema.",yaml.safe_dump(target),[("Init type",lambda r,p=path,t=target:subset(read_exam_yaml(p),{k:t[k] for k in ("apiVersion","kind")})),("Node registration",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"nodeRegistration":t["nodeRegistration"]})),("API endpoint",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"localAPIEndpoint":t["localAPIEndpoint"]}))],namespaced=False)
    n=ns("A15"); path=n+"/join.yaml"
    target={"apiVersion":"kubeadm.k8s.io/v1beta4","kind":"JoinConfiguration","discovery":{"bootstrapToken":{"apiServerEndpoint":"api.exam.local:6443","token":"abcdef.0123456789abcdef","caCertHashes":["sha256:"+"a"*64]}},"nodeRegistration":{"name":"future-worker","criSocket":"unix:///run/containerd/containerd.sock"}}
    add("A15",A,"secure worker join configuration",f"Prepare ~/exam/{path} for a future worker join using kubeadm v1beta4, endpoint api.exam.local:6443, token abcdef.0123456789abcdef, CA pin sha256:{'a'*64}, node name future-worker, containerd socket. Do not execute join.","Use JoinConfiguration discovery.bootstrapToken.",yaml.safe_dump(target),[("Discovery token and pin",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"discovery":t["discovery"]}) and not getpath(read_exam_yaml(p),"discovery.bootstrapToken.unsafeSkipCAVerification")),("Node registration",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"nodeRegistration":t["nodeRegistration"]})),("Configuration version",lambda r,p=path,t=target:subset(read_exam_yaml(p),{k:t[k] for k in ("kind","apiVersion")}))],namespaced=False)
    n=ns("A16")
    add("A16",A,"bootstrap token lifecycle",f"On b-cp create a bootstrap token with description {n}, TTL 2h, and the standard kubeadm authentication/signing usages. Do not join any nodes.","SSH b-cp; kubeadm token create --description --ttl.",f"ssh b-cp 'sudo kubeadm token create --description {n} --ttl 2h'",[("Token with description",lambda r,n=n:bool(bootstrap_tokens(r,n))),("TTL approximately requested",lambda r,n=n:any(token_ttl(x) for x in bootstrap_tokens(r,n))),("Authentication and signing",lambda r,n=n:any(token_usage(x) for x in bootstrap_tokens(r,n)))],cluster="b",namespaced=False)
    n=ns("A17")
    add("A17",A,"certificate inspection",f"Audit the b-cp API server serving certificate. Save its SHA256 fingerprint (openssl output, including the fingerprint label) in ~/exam/{n}/fingerprint.txt and its expiration (openssl -enddate output) in ~/exam/{n}/expires.txt on the terminal.","SSH b-cp and inspect /etc/kubernetes/pki/apiserver.crt with openssl x509.",f"mkdir -p ~/exam/{n}; ssh b-cp 'sudo openssl x509 -in /etc/kubernetes/pki/apiserver.crt -noout -fingerprint -sha256' > ~/exam/{n}/fingerprint.txt; ssh b-cp 'sudo openssl x509 -in /etc/kubernetes/pki/apiserver.crt -noout -enddate' > ~/exam/{n}/expires.txt",[("Fingerprint",lambda r,n=n:read_exam_text(n+"/fingerprint.txt")==lab.output("b-cp","sudo","openssl","x509","-in","/etc/kubernetes/pki/apiserver.crt","-noout","-fingerprint","-sha256")),("Expiration",lambda r,n=n:read_exam_text(n+"/expires.txt")==lab.output("b-cp","sudo","openssl","x509","-in","/etc/kubernetes/pki/apiserver.crt","-noout","-enddate"))],cluster="b",namespaced=False)
    n=ns("A18")
    add("A18",A,"CRI runtime inspection",f"On b-cp inspect containerd via crictl. Save complete crictl info JSON to ~/exam/{n}/cri.json on terminal. Do not change runtime settings.","Use --runtime-endpoint unix:///run/containerd/containerd.sock.",f"mkdir -p ~/exam/{n}; ssh b-cp 'sudo crictl --runtime-endpoint=unix:///run/containerd/containerd.sock info' > ~/exam/{n}/cri.json",[("RuntimeReady condition",lambda r,n=n:any(x.get("type")=="RuntimeReady" and x.get("status") is True for x in getpath(read_exam_json(n+"/cri.json"),"status.conditions") or [])),("Containerd config details",lambda r,n=n:bool(getpath(read_exam_json(n+"/cri.json"),"config")) and bool(getpath(read_exam_json(n+"/cri.json"),"status.conditions")))],cluster="b",namespaced=False)
    n=ns("A19")
    # Extension registration configuration, not a real CSI service.
    driver=obj("CSIDriver",n+".exam.local",api="storage.k8s.io/v1",spec={"attachRequired":False,"podInfoOnMount":True,"volumeLifecycleModes":["Ephemeral"]})
    create("A19",A,"CSI driver registration",f"Register CSIDriver {n}.exam.local with attachRequired false, podInfoOnMount true, ephemeral lifecycle only. This assesses the API registration, not installation of a CSI backend.",[driver],[["spec.attachRequired","spec.podInfoOnMount",("spec.volumeLifecycleModes",True)]],namespaced=False)
    n=ns("A20")
    # No host-level destructive drain; node maintenance competes with b-node faults.
    add("A20",A,"node maintenance cordon","On exam-b cordon b-worker for maintenance without deleting workloads. Leave b-cp schedulable state unchanged.","kubectl cordon b-worker; kubectl get nodes.","kubectl --context exam-b cordon b-worker",[fieldcheck("node","b-worker",None,"spec.unschedulable",True),("Node remains Ready",lambda r:condition(r,"node","b-worker",None,"Ready"))],cluster="b",namespaced=False,group="b-node")
    n=ns("A21")
    add("A21",A,"kubelet configuration audit",f"On b-worker identify the current kubelet configuration. Copy its complete YAML to ~/exam/{n}/kubelet.yaml on terminal, and save the current kubelet binary version as ~/exam/{n}/version.txt.","Inspect systemd cat kubelet and /var/lib/kubelet/config.yaml.",f"mkdir -p ~/exam/{n}; ssh b-worker 'sudo cat /var/lib/kubelet/config.yaml' > ~/exam/{n}/kubelet.yaml; ssh b-worker 'kubelet --version' > ~/exam/{n}/version.txt",[("Configuration matches node",lambda r,n=n:bool(read_exam_yaml(n+"/kubelet.yaml")) and read_exam_yaml(n+"/kubelet.yaml")==yaml.safe_load(lab.output("b-worker","sudo","cat","/var/lib/kubelet/config.yaml"))),("Version matches node",lambda r,n=n:read_exam_text(n+"/version.txt")==lab.output("b-worker","kubelet","--version"))],cluster="b",namespaced=False)
    # Workloads: 12 new objectives.
    n=ns("W01"); p=pod(n); p["spec"]["containers"][0]["env"]=[{"name":"APP_MODE","valueFrom":{"configMapKeyRef":{"name":"settings","key":"mode"}}}]
    create("W01",W,"ConfigMap environment injection","Create settings ConfigMap with mode=production and running task using busybox:1.36. Inject mode as APP_MODE via configMapKeyRef.",[cm(n,"settings",mode="production"),p],[["data.mode"],["spec.containers.0.env"]],extra=[running(n),("Effective environment",lambda r,n=n:r.kubectl("-n",n,"exec","task","--","printenv","APP_MODE")=="production")])
    n=ns("W02"); p=pod(n); p["spec"]["volumes"]=[{"name":"creds","secret":{"secretName":"credentials"}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"creds","mountPath":"/creds","readOnly":True}]
    create("W02",W,"Secret volume","Create generic Secret credentials with key token and value sample-"+suffix+". Mount volume creds as read-only at /creds in a running busybox:1.36 Pod task.",[secret(n,"credentials",token="sample-"+suffix),p],[[],["spec.volumes","spec.containers.0.volumeMounts"]],extra=[("Secret data",lambda r,n=n,v="sample-"+suffix:getpath(r.resource("secret","credentials",n),"data.token")==__import__("base64").b64encode(v.encode()).decode()),running(n),("Mounted value",lambda r,n=n,v="sample-"+suffix:r.kubectl("-n",n,"exec","task","--","cat","/creds/token")==v)])
    n=ns("W03"); d=deploy(n); d["spec"]["strategy"]={"type":"RollingUpdate","rollingUpdate":{"maxSurge":1,"maxUnavailable":0}}
    create("W03",W,"rolling update strategy","Configure existing deployment web to perform rolling updates with maxSurge 1, maxUnavailable 0. Keep one replica available.",[d],[["spec.strategy"]],fixtures=[deploy(n)],extra=[ready(n)])
    n=ns("W04"); d=deploy(n); c=d["spec"]["template"]["spec"]["containers"][0]; c["readinessProbe"]={"httpGet":{"path":"/","port":80},"periodSeconds":5}; c["livenessProbe"]={"httpGet":{"path":"/","port":80},"periodSeconds":10}
    create("W04",W,"readiness and liveness probes","Configure web with readiness HTTP GET / port 80 period 5s, and liveness HTTP GET / port 80 period 10s. Keep deployment available.",[d],[["spec.template.spec.containers.0.readinessProbe","spec.template.spec.containers.0.livenessProbe"]],fixtures=[deploy(n)],extra=[ready(n)])
    n=ns("W05"); p=pod(n); p["spec"]["volumes"]=[{"name":"shared","emptyDir":{}}]; p["spec"]["initContainers"]=[{"name":"prepare","image":BUSY,"command":["sh","-c","echo ready > /work/status"],"volumeMounts":[{"name":"shared","mountPath":"/work"}]}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"shared","mountPath":"/work"}]
    create("W05",W,"init container sequencing","Create running task Pod using busybox:1.36, main container task. Init container prepare writes ready into /work/status in an emptyDir named shared shared with the main task container, mounted at /work.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],extra=[fieldcheck("pod","task",n,"spec.initContainers",[{"name":"prepare","image":BUSY,"volumeMounts":[{"name":"shared","mountPath":"/work"}]}]),running(n),("File created",lambda r,n=n:r.kubectl("-n",n,"exec","task","--","cat","/work/status")=="ready")])
    n=ns("W06"); job=obj("Job","batch",n,"batch/v1",spec={"completions":3,"parallelism":2,"template":{"spec":{"restartPolicy":"Never","containers":[{"name":"worker","image":BUSY,"command":["sh","-c","echo done"]}]}}})
    create("W06",W,"parallel batch job","Create Job batch using busybox:1.36; print done, 3 completions, parallelism 2, restartPolicy Never. Ensure all completions succeed.",[job],[["spec.completions","spec.parallelism","spec.template.spec.restartPolicy"]],extra=[("Job completed",lambda r,n=n:condition(r,"job","batch",n,"Complete"))])
    n=ns("W07"); cron=obj("CronJob","report",n,"batch/v1",spec={"schedule":"*/15 * * * *","concurrencyPolicy":"Forbid","suspend":True,"jobTemplate":{"spec":{"template":{"spec":{"restartPolicy":"Never","containers":[{"name":"report","image":BUSY,"command":["sh","-c","date"]}]}}}}})
    create("W07",W,"scheduled job","Create suspended CronJob report every 15 minutes, forbid concurrent jobs. Its busybox:1.36 container report runs date via sh -c; restartPolicy Never.",[cron],[["spec.schedule","spec.concurrencyPolicy","spec.suspend","spec.jobTemplate.spec.template.spec"]])
    n=ns("W08"); d=deploy(n,replicas=2); pdb=obj("PodDisruptionBudget","web",n,"policy/v1",spec={"minAvailable":1,"selector":{"matchLabels":{"app":"web"}}})
    create("W08",W,"disruption budget","Two replicas of web exist. Create PDB web ensuring at least one remains available during voluntary disruptions.",[pdb],[["spec.minAvailable",("spec.selector",True)]],fixtures=[d],extra=[("Budget observes healthy pods",lambda r,n=n:getpath(r.resource("pdb","web",n),"status.currentHealthy")==2)])
    n=ns("W09"); p=pod(n); p["spec"]["affinity"]={"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":{"nodeSelectorTerms":[{"matchExpressions":[{"key":"kubernetes.io/hostname","operator":"In","values":["a-worker"]}]}]}}}
    create("W09",W,"required node affinity","Create running task Pod using busybox:1.36 with required node affinity matching kubernetes.io/hostname In [a-worker]. Do not use nodeName or nodeSelector to force scheduling.",[p],[["spec.affinity.nodeAffinity.requiredDuringSchedulingIgnoredDuringExecution"]],extra=[running(n),fieldcheck("pod","task",n,"spec.nodeName","a-worker"),("No nodeSelector",lambda r,n=n:not r.spec("pod","task",n).get("nodeSelector"))])
    n=ns("W10"); p=pod(n); p["spec"]["tolerations"]=[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists","effect":"NoSchedule"}]; p["spec"]["nodeSelector"]={"kubernetes.io/hostname":"a-cp"}
    create("W10",W,"control-plane toleration","Create running busybox:1.36 task on a-cp using a hostname nodeSelector and toleration of the existing control-plane NoSchedule taint. Do not remove the taint.",[p],[["spec.nodeSelector","spec.tolerations"]],extra=[running(n),fieldcheck("pod","task",n,"spec.nodeName","a-cp"),fieldcheck("node","a-cp",None,"spec.taints",[{"key":"node-role.kubernetes.io/control-plane","effect":"NoSchedule"}])])
    n=ns("W11"); name=n+"-important"; prio=obj("PriorityClass",name,api="scheduling.k8s.io/v1",value=1000,globalDefault=False,preemptionPolicy="Never"); p=pod(n); p["spec"]["priorityClassName"]=name
    create("W11",W,"non-preempting priority",f"Create PriorityClass {name} value 1000, non-default and non-preempting. Create running busybox:1.36 Pod task using it.",[prio,p],[["value","globalDefault","preemptionPolicy"],["spec.priorityClassName"]],extra=[running(n)])
    n=ns("W12"); d=deploy(n,replicas=2); d["spec"]["template"]["spec"]["containers"][0]["resources"]={"requests":{"cpu":"100m","memory":"64Mi"},"limits":{"cpu":"200m","memory":"128Mi"}}
    create("W12",W,"resource requests and limits","Set existing two-replica web's web container requests CPU 100m/memory 64Mi, limits CPU 200m/memory 128Mi. Keep both replicas available.",[d],[["spec.template.spec.containers.0.resources.requests","spec.template.spec.containers.0.resources.limits"]],fixtures=[deploy(n,replicas=2)],extra=[ready(n,"web",2)])
    # Networking: 16 new objectives; Gateway and Ingress tasks grade API configuration.
    n=ns("N01"); d=deploy(n); d["spec"]["template"]["spec"]["containers"][0]["ports"][0]["name"]="http"; s=svc(n,"named"); s["spec"]["ports"]=[{"name":"http","port":8080,"targetPort":"http"}]
    create("N01",N,"named target port","Expose existing web using ClusterIP Service named port 8080 targeting the named container port http, not its number.",[s],[["spec.selector","spec.ports"]],fixtures=[d],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"named"))])
    n=ns("N02"); s=svc(n,"peers"); s["spec"]["clusterIP"]="None"
    create("N02",N,"headless discovery","Create headless Service peers selecting existing app=web, TCP port 80 -> 80. Two web replicas exist.",[s],[["spec.clusterIP","spec.selector","spec.ports"]],fixtures=[deploy(n,replicas=2)],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"peers"))])
    n=ns("N03"); s=obj("Service","external",n,spec={"type":"ExternalName","externalName":"example.org","ports":[{"port":443}]})
    create("N03",N,"ExternalName DNS alias","Create ExternalName Service external pointing to example.org on port 443; no selector.",[s],[["spec.type","spec.externalName","spec.ports"]],extra=[("No selector",lambda r,n=n:not r.spec("svc","external",n).get("selector"))])
    n=ns("N04"); s=svc(n,"sticky",sessionAffinity="ClientIP",sessionAffinityConfig={"clientIP":{"timeoutSeconds":180}})
    create("N04",N,"Service session affinity","Expose existing web via ClusterIP Service sticky TCP 80, ClientIP affinity with 180-second timeout.",[s],[["spec.sessionAffinity","spec.sessionAffinityConfig","spec.selector"]],fixtures=[deploy(n)],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"sticky"))])
    n=ns("N05"); s=svc(n,"public",type="LoadBalancer",externalTrafficPolicy="Local")
    create("N05",N,"LoadBalancer service configuration","Create LoadBalancer Service public selecting app=web, port/targetPort 80, externalTrafficPolicy Local. No load balancer controller is installed; external IP allocation is not assessed.",[s],[["spec.type","spec.externalTrafficPolicy","spec.ports","spec.selector"]],fixtures=[deploy(n)],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"public"))])
    n=ns("N06"); s=obj("Service","manual",n,spec={"ports":[{"name":"http","port":80,"targetPort":80}]}); ep=obj("EndpointSlice","manual-1",n,"discovery.k8s.io/v1",addressType="IPv4",ports=[{"name":"http","port":80,"protocol":"TCP"}],endpoints=[{"addresses":["192.0.2.20"],"conditions":{"ready":True}}]); ep["metadata"]["labels"]={"kubernetes.io/service-name":"manual"}
    create("N06",N,"selectorless Service and EndpointSlice","Create selectorless ClusterIP Service manual port 80 named http. Associate EndpointSlice manual-1, IPv4, ready endpoint 192.0.2.20, named TCP http port 80. This documentation address is not a real backend; configuration only.",[s,ep],[["spec.ports"],["metadata.labels","addressType","ports","endpoints"]],extra=[("Service has no selector",lambda r,n=n:bool(r.resource("svc","manual",n)) and not r.spec("svc","manual",n).get("selector"))])
    n=ns("N07"); s=svc(n,"dual"); s["spec"]["ports"]=[{"name":"http","port":80,"targetPort":80},{"name":"alt","port":8080,"targetPort":80}]
    create("N07",N,"multi-port Service","Expose existing web via ClusterIP Service dual with named TCP ports http=80 and alt=8080, both target 80.",[s],[["spec.selector",("spec.ports",False)]],fixtures=[deploy(n)],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"dual"))])
    n=ns("N08"); policy=obj("NetworkPolicy","deny",n,"networking.k8s.io/v1",spec={"podSelector":{},"policyTypes":["Ingress","Egress"]})
    create("N08",N,"default deny both directions","Create NetworkPolicy deny selecting all pods and denying all ingress and egress; no exception rules.",[policy],[["spec.podSelector",("spec.policyTypes",False)]],extra=[("No allowances",lambda r,n=n:bool(s:=r.spec("netpol","deny",n)) and not s.get("ingress") and not s.get("egress"))])
    n=ns("N09"); policy=obj("NetworkPolicy","dns-only",n,"networking.k8s.io/v1",spec={"podSelector":{"matchLabels":{"app":"client"}},"policyTypes":["Egress"],"egress":[{"to":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":"kube-system"}},"podSelector":{"matchLabels":{"k8s-app":"kube-dns"}}}],"ports":[{"port":53,"protocol":"UDP"},{"port":53,"protocol":"TCP"}]}]})
    create("N09",N,"DNS egress exception","Create NetworkPolicy dns-only for app=client; restrict egress to kube-system pods k8s-app=kube-dns on TCP and UDP 53 only. Do not restrict ingress.",[policy],[[("spec.podSelector",True),("spec.policyTypes",True)]],extra=[("Only DNS egress rule, both protocols",lambda r,n=n,e=policy["spec"]["egress"]:strict_rules(r.spec("netpol","dns-only",n).get("egress"),e))])
    n=ns("N10"); other=n+"-clients"; policy=obj("NetworkPolicy","cross",n,"networking.k8s.io/v1",spec={"podSelector":{"matchLabels":{"app":"web"}},"policyTypes":["Ingress"],"ingress":[{"from":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":other}},"podSelector":{"matchLabels":{"app":"client"}}}],"ports":[{"port":80,"protocol":"TCP"}]}]})
    create("N10",N,"cross-namespace AND policy",f"Create NetworkPolicy cross for app=web; allow TCP/80 only from app=client pods in namespace {other}. Do not restrict egress.",[policy],[[("spec.podSelector",True),("spec.policyTypes",True)]],fixtures=[namespace(other),deploy(n)],extra=[("Exact cross-namespace restriction",lambda r,n=n,e=policy["spec"]["ingress"]:strict_rules(r.spec("netpol","cross",n).get("ingress"),e))])
    n=ns("N11"); policy=obj("NetworkPolicy","cidr",n,"networking.k8s.io/v1",spec={"podSelector":{"matchLabels":{"app":"client"}},"policyTypes":["Egress"],"egress":[{"to":[{"ipBlock":{"cidr":"192.0.2.0/24","except":["192.0.2.128/25"]}}],"ports":[{"protocol":"TCP","port":443}]}]})
    create("N11",N,"CIDR egress exception","Create NetworkPolicy cidr for app=client allowing only TCP/443 to 192.0.2.0/24 except 192.0.2.128/25; do not restrict ingress.",[policy],[[("spec.podSelector",True),("spec.policyTypes",True)]],extra=[("Exact CIDR rule",lambda r,n=n,e=policy["spec"]["egress"]:strict_rules(r.spec("netpol","cidr",n).get("egress"),e))])
    n=ns("N12"); ing=obj("Ingress","routes",n,"networking.k8s.io/v1",spec={"ingressClassName":"exam","rules":[{"host":"portal.exam.local","http":{"paths":[{"path":"/api","pathType":"Prefix","backend":{"service":{"name":"web","port":{"number":80}}}}]}}]})
    create("N12",N,"Ingress path routing","Configure Ingress routes, class exam, host portal.exam.local, path /api Prefix to existing Service web:80. No Ingress controller; assess configuration.",[ing],[["spec.ingressClassName","spec.rules"]],fixtures=[deploy(n),svc(n)],extra=[exists("ingress","routes",n)])
    n=ns("N13"); ing=obj("Ingress","secure",n,"networking.k8s.io/v1",spec={"ingressClassName":"exam","tls":[{"hosts":["secure.exam.local"],"secretName":"tls-web"}],"rules":[{"host":"secure.exam.local","http":{"paths":[{"path":"/","pathType":"Prefix","backend":{"service":{"name":"web","port":{"number":80}}}}]}}]})
    create("N13",N,"Ingress TLS reference","Configure Ingress secure class exam, host secure.exam.local, / Prefix -> web:80, TLS referencing Secret tls-web. No controller or real certificate issued; reference configuration only.",[ing],[["spec.ingressClassName","spec.tls","spec.rules"]],fixtures=[deploy(n),svc(n)])
    n=ns("N14"); gc=obj("GatewayClass",n,api="gateway.networking.k8s.io/v1",spec={"controllerName":"exam.local/gateway"}); gw=obj("Gateway","edge",n,"gateway.networking.k8s.io/v1",spec={"gatewayClassName":n,"listeners":[{"name":"http","protocol":"HTTP","port":80,"allowedRoutes":{"namespaces":{"from":"Same"}}}]})
    create("N14",N,"GatewayClass and Gateway",f"Create GatewayClass {n}, controllerName exam.local/gateway, and Gateway edge with HTTP listener http port 80, only same-namespace routes. Gateway API CRDs are supplied, no controller; configuration only.",[gc,gw],[["spec.controllerName"],["spec.gatewayClassName","spec.listeners"]],gateway=True)
    n=ns("N15"); gc=obj("GatewayClass",n,api="gateway.networking.k8s.io/v1",spec={"controllerName":"exam.local/gateway"}); gw=obj("Gateway","edge",n,"gateway.networking.k8s.io/v1",spec={"gatewayClassName":n,"listeners":[{"name":"http","protocol":"HTTP","port":80}]}); route=obj("HTTPRoute","app",n,"gateway.networking.k8s.io/v1",spec={"parentRefs":[{"name":"edge"}],"hostnames":["app.exam.local"],"rules":[{"matches":[{"path":{"type":"PathPrefix","value":"/app"}}],"backendRefs":[{"name":"web","port":80}]}]})
    create("N15",N,"HTTPRoute path routing","Create HTTPRoute app attached to existing edge Gateway, hostname app.exam.local, PathPrefix /app forwarding to web:80. Gateway API configuration only; no controller.",[route],[["spec.parentRefs","spec.hostnames","spec.rules"]],fixtures=[gc,gw,deploy(n),svc(n)],gateway=True)
    n=ns("N16"); p=pod(n,name="probe",restartPolicy="Never"); p["spec"]["containers"][0]["command"]=["wget","-qO-","http://web."+n+".svc.cluster.local"]
    create("N16",N,"HTTP in-cluster connectivity","Create probe Pod using busybox:1.36 and restartPolicy Never that retrieves the existing nginx web Service via its full DNS name and exits successfully.",[p],[["spec.restartPolicy","spec.containers.0.image"]],fixtures=[deploy(n),svc(n)],extra=[("Probe succeeded",lambda r,n=n:phase(r,"pod","probe",n,"Succeeded")),("Nginx response",lambda r,n=n:"Welcome to nginx" in r.kubectl("-n",n,"logs","probe"))])
    # Storage: 8 new distinct objectives.
    n=ns("S01"); sc=obj("StorageClass",n,api="storage.k8s.io/v1",provisioner="kubernetes.io/no-provisioner",volumeBindingMode="WaitForFirstConsumer",reclaimPolicy="Retain")
    create("S01",S,"local storage class",f"Create StorageClass {n} with no-provisioner, WaitForFirstConsumer and Retain. Do not mark it default.",[sc],[["provisioner","volumeBindingMode","reclaimPolicy"]],extra=[("Not default",lambda r,n=n:bool(r.resource("sc",n)) and r.resource("sc",n).get("metadata",{}).get("annotations",{}).get("storageclass.kubernetes.io/is-default-class")!="true")],namespaced=False)
    n=ns("S02"); sc=obj("StorageClass",n,api="storage.k8s.io/v1",provisioner="kubernetes.io/no-provisioner",volumeBindingMode="WaitForFirstConsumer"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":n,"persistentVolumeReclaimPolicy":"Retain","local":{"path":"/var/lib/cka/"+n},"nodeAffinity":{"required":{"nodeSelectorTerms":[{"matchExpressions":[{"key":"kubernetes.io/hostname","operator":"In","values":["a-worker"]}]}]}}})
    create("S02",S,"local PV node affinity",f"Create local PV {n} capacity 1Gi RWO Retain, storageClassName {n}, local path /var/lib/cka/{n}, required node affinity to a-worker. StorageClass and directory supplied.",[pv],[["spec.capacity","spec.accessModes","spec.storageClassName","spec.persistentVolumeReclaimPolicy","spec.local","spec.nodeAffinity"]],fixtures=[sc],namespaced=False)
    bank["S02"].actions.append(("a-worker",("sudo","mkdir","-p","/var/lib/cka/"+n)))
    n=ns("S03"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"2Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":"","persistentVolumeReclaimPolicy":"Retain","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"}}); pv["metadata"]["labels"]={"tier":"archive"}; pvc=obj("PersistentVolumeClaim","archive",n,spec={"accessModes":["ReadWriteOnce"],"storageClassName":"","resources":{"requests":{"storage":"1Gi"}},"selector":{"matchLabels":{"tier":"archive"}}})
    create("S03",S,"PVC label selector","Bind existing labeled PV using PVC archive, 1Gi RWO empty storage class and selector tier=archive. Do not hard-code volumeName when creating.",[pvc],[["spec.selector","spec.resources.requests.storage","spec.storageClassName"]],fixtures=[pv],extra=[("Bound to supplied PV",lambda r,n=n:phase(r,"pvc","archive",n,"Bound") and r.spec("pvc","archive",n).get("volumeName")==n)])
    n=ns("S04"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":"","persistentVolumeReclaimPolicy":"Delete","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"}})
    good=deepmerge(pv,{"spec":{"persistentVolumeReclaimPolicy":"Retain"}})
    create("S04",S,"reclaim policy change",f"Change existing PV {n} reclaim policy to Retain without changing capacity or class.",[good],[["spec.persistentVolumeReclaimPolicy","spec.capacity","spec.storageClassName"]],fixtures=[pv],namespaced=False)
    n=ns("S05"); p=pod(n); p["spec"]["volumes"]=[{"name":"scratch","emptyDir":{"medium":"Memory","sizeLimit":"32Mi"}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"scratch","mountPath":"/scratch"}]
    create("S05",S,"memory-backed ephemeral volume","Create running busybox:1.36 Pod task with memory-backed emptyDir scratch limited to 32Mi, mounted at /scratch.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],extra=[running(n)])
    n=ns("S06"); p=pod(n); p["spec"]["volumes"]=[{"name":"config","configMap":{"name":"settings","items":[{"key":"mode","path":"mode.txt"}]}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"config","mountPath":"/settings","readOnly":True}]
    create("S06",S,"ConfigMap key projection","Mount volume config from existing settings ConfigMap into running busybox:1.36 task at /settings read-only. Project only mode as mode.txt.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],fixtures=[cm(n,"settings",mode=value,unused="no")],extra=[running(n),("Mounted file",lambda r,n=n,v=value:r.kubectl("-n",n,"exec","task","--","cat","/settings/mode.txt")==v)])
    n=ns("S07"); p=pod(n); p["spec"]["volumes"]=[{"name":"meta","downwardAPI":{"items":[{"path":"name","fieldRef":{"fieldPath":"metadata.name"}},{"path":"namespace","fieldRef":{"fieldPath":"metadata.namespace"}}]}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"meta","mountPath":"/meta","readOnly":True}]
    create("S07",S,"Downward API volume","Create running busybox:1.36 Pod task with downwardAPI volume meta at /meta, read-only, projecting pod name and namespace to files name and namespace.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],extra=[running(n),("Projected namespace",lambda r,n=n:r.kubectl("-n",n,"exec","task","--","cat","/meta/namespace")==n)])
    n=ns("S08"); p=pod(n); p["spec"]["volumes"]=[{"name":"config","projected":{"sources":[{"configMap":{"name":"settings"}},{"secret":{"name":"credentials"}}]}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"config","mountPath":"/config","readOnly":True}]
    create("S08",S,"projected composite volume","Create running busybox:1.36 Pod task mounting one projected volume config at /config read-only, combining existing ConfigMap settings and Secret credentials.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],fixtures=[cm(n,"settings",mode=value),secret(n,"credentials",token="sample-"+suffix)],extra=[running(n),("Both files available",lambda r,n=n,v=value,s=suffix:r.kubectl("-n",n,"exec","task","--","cat","/config/mode")==v and r.kubectl("-n",n,"exec","task","--","cat","/config/token")=="sample-"+s)])
    # Troubleshooting: fixtures fail in different ways. Fixes are graded by observed state,
    # not a recorded command sequence. Bad fixtures are never waited on as healthy.
    n=ns("T01"); good=deploy(n); bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["command"]=["sh","-c","exit 1"]
    repair("T01","crash loop","The existing web enters CrashLoopBackOff. Restore normal nginx:1.27-alpine startup and one available replica.",good,bad,["spec.template.spec.containers.0.image"],extra=[("No failing command",lambda r,n=n:not getpath(r.resource("deploy","web",n),"spec.template.spec.containers.0.command")),ready(n)],solution=f"kubectl -n {n} patch deploy web --type=json -p='[{{\"op\":\"remove\",\"path\":\"/spec/template/spec/containers/0/command\"}}]'")
    n=ns("T02"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]={"httpGet":{"path":"/","port":80},"periodSeconds":5}; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["readinessProbe"]["httpGet"]["port"]=81
    repair("T02","readiness probe failure","Web runs but never becomes Ready. Repair the HTTP readiness probe without removing it; it must test / on the nginx listening port every 5 seconds.",good,bad,["spec.template.spec.containers.0.readinessProbe"],extra=[ready(n)])
    n=ns("T03"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["livenessProbe"]={"httpGet":{"path":"/","port":80},"periodSeconds":5,"initialDelaySeconds":5}; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["livenessProbe"]["httpGet"]["path"]="/missing-health"
    repair("T03","liveness restart loop","The web container keeps restarting due to its HTTP health check. Restore liveness checking / on port 80; retain the existing timing and image.",good,bad,["spec.template.spec.containers.0.livenessProbe","spec.template.spec.containers.0.image"],extra=[ready(n)])
    n=ns("T04"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["env"]=[{"name":"MODE","valueFrom":{"configMapKeyRef":{"name":"settings","key":"mode"}}}]; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]["configMapKeyRef"]["key"]="nonexistent"
    repair("T04","missing ConfigMap key","Web cannot create its container. Repair its MODE environment reference to existing settings ConfigMap, preserving its reference (do not hard-code the value).",good,bad,["spec.template.spec.containers.0.env"],fixtures=[cm(n,"settings",mode=value)],extra=[ready(n)])
    n=ns("T05"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["env"]=[{"name":"TOKEN","valueFrom":{"secretKeyRef":{"name":"credentials","key":"token"}}}]; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]["name"]="credential-typo"
    repair("T05","missing Secret reference","Web cannot start because its credentials cannot be loaded. Fix the TOKEN Secret reference to the existing credentials without exposing its value or replacing the Secret.",good,bad,["spec.template.spec.containers.0.env"],fixtures=[secret(n,"credentials",token="sample-"+suffix)],extra=[ready(n)])
    n=ns("T06"); good=deploy(n); good["spec"]["template"]["spec"]["initContainers"]=[{"name":"prepare","image":BUSY,"command":["sh","-c","echo ready"]}]; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["initContainers"][0]["command"]=["sh","-c","exit 1"]
    repair("T06","blocked init container","Web is trapped in initialization. Keep init container prepare using busybox:1.36 and make it print ready and exit successfully.",good,bad,["spec.template.spec.initContainers"],extra=[ready(n)])
    n=ns("T07"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]["cpu"]="100m"; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]["cpu"]="100"
    repair("T07","unschedulable CPU request","Web cannot schedule under current resources. Set its CPU request to 100m, retain its memory request and one replica.",good,bad,["spec.template.spec.containers.0.resources.requests","spec.replicas"],extra=[ready(n)])
    n=ns("T08"); good=deploy(n); bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["securityContext"]={"runAsNonRoot":True,"runAsUser":0}
    repair("T08","contradictory container security context","Web cannot create its container due to conflicting security settings. Restore normal nginx image startup, remove contradictory non-root/UID configuration, retain one replica.",good,bad,["spec.replicas","spec.template.spec.containers.0.image"],extra=[("No contradictory UID policy",lambda r,n=n:not (getpath(r.resource("deploy","web",n),"spec.template.spec.containers.0.securityContext.runAsNonRoot") is True and getpath(r.resource("deploy","web",n),"spec.template.spec.containers.0.securityContext.runAsUser")==0)),ready(n)],solution=f"kubectl -n {n} patch deploy web --type=json -p='[{{\"op\":\"remove\",\"path\":\"/spec/template/spec/containers/0/securityContext\"}}]'")
    n=ns("T09"); good=deploy(n); bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["affinity"]={"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":{"nodeSelectorTerms":[{"matchExpressions":[{"key":"kubernetes.io/hostname","operator":"In","values":["missing-worker"]}]}]}}}
    repair("T09","impossible node affinity","Web is Pending due to required node affinity. Correct it or remove the offending affinity to schedule on a-worker; leave node taints intact.",good,bad,["spec.replicas"],extra=[("On worker",lambda r,n=n:any(getpath(p,"spec.nodeName")=="a-worker" and getpath(p,"status.phase")=="Running" for p in lab.get(r.cluster,"get","pods","-n",n,"-l","app=web").get("items",[]))),ready(n)],solution=f"kubectl -n {n} patch deploy web --type=json -p='[{{\"op\":\"remove\",\"path\":\"/spec/template/spec/affinity\"}}]'")
    n=ns("T10"); good=deploy(n); good["spec"]["template"]["spec"]["serviceAccountName"]="web-sa"; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["serviceAccountName"]="wrong-sa"
    repair("T10","missing service account","Web cannot create pods. Configure the existing web-sa ServiceAccount in its pod template. Keep one replica.",good,bad,["spec.template.spec.serviceAccountName","spec.replicas"],fixtures=[obj("ServiceAccount","web-sa",n)],extra=[ready(n)])
    n=ns("T11"); good=deploy(n); good["spec"]["template"]["spec"]["volumes"]=[{"name":"config","configMap":{"name":"settings"}}]; good["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]=[{"name":"config","mountPath":"/settings"}]; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["volumes"][0]["configMap"]["name"]="missing-map"
    repair("T11","ConfigMap volume setup","Web is stuck in ContainerCreating. Repair its config volume to mount existing settings at /settings, retaining the volume.",good,bad,["spec.template.spec.volumes","spec.template.spec.containers.0.volumeMounts"],fixtures=[cm(n,"settings",mode=value)],extra=[ready(n)])
    n=ns("T12"); good=svc(n); bad=copy.deepcopy(good); bad["spec"]["ports"][0]["targetPort"]=81
    repair("T12","Service forwards wrong port","Web deployment is healthy and Service web has endpoints, but HTTP connections fail. Restore service port 80 to correct target, keep its selector.",good,bad,["spec.selector","spec.ports"],fixtures=[deploy(n)],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"web"))])
    n=ns("T13"); good=svc(n); good["spec"]["ports"]=[{"name":"http","port":80,"targetPort":"http"}]; bad=copy.deepcopy(good); bad["spec"]["ports"][0]["targetPort"]="bad-name"; d=deploy(n); d["spec"]["template"]["spec"]["containers"][0]["ports"][0]["name"]="http"
    repair("T13","unresolved named targetPort","Web Service uses a named targetPort that cannot be resolved. Correct it to the existing deployment's named port; preserve service port 80.",good,bad,["spec.selector","spec.ports"],fixtures=[d],extra=[("Ready endpoints",lambda r,n=n:r.endpoints(n,"web"))])
    for key in ("T12","T13"):
        n=ns(key)
        scenario=bank[key]
        scenario.task.manifests.append(pod(n,"client"))
        scenario.waits.append(("-n",n,"wait","--for=condition=Ready","pod/client","--timeout=100s"))
        scenario.task.checks.append(Check(1,"HTTP response from client through Service",lambda r,n=n:"Welcome to nginx" in r.kubectl("-n",n,"exec","client","--","wget","-T","4","-qO-","http://web")))
    n=ns("T14"); good=obj("NetworkPolicy","allow-web",n,"networking.k8s.io/v1",spec={"podSelector":{"matchLabels":{"app":"web"}},"policyTypes":["Ingress"],"ingress":[{"from":[{"podSelector":{"matchLabels":{"app":"client"}}}],"ports":[{"protocol":"TCP","port":80}]}]}); bad=copy.deepcopy(good); bad["spec"]["ingress"][0]["ports"][0]["port"]=81
    repair("T14","policy blocks application port","Ingress policy allow-web should allow only app=client within namespace to access app=web on TCP/80, but currently blocks HTTP. Repair it without opening other access.",good,bad,[("spec.podSelector",True),("spec.policyTypes",True)],fixtures=[deploy(n),svc(n)],extra=[("Exact corrected ingress",lambda r,n=n,e=good["spec"]["ingress"]:strict_rules(r.spec("netpol","allow-web",n).get("ingress"),e))])
    n=ns("T15"); good=pod(n,"client"); good["spec"]["containers"][0]["command"]=["sleep","3600"]; bad=copy.deepcopy(good); bad["spec"]["dnsPolicy"]="None"; bad["spec"]["dnsConfig"]={"nameservers":["192.0.2.53"]}
    repair("T15","pod DNS misconfiguration","Client Pod cannot resolve cluster services. Recreate client as needed using normal ClusterFirst DNS and busybox:1.36 sleep 3600. Make web Service resolvable.",good,bad,["spec.containers.0.image"],fixtures=[deploy(n),svc(n)],extra=[("ClusterFirst policy",lambda r,n=n:r.spec("pod","client",n).get("dnsPolicy")=="ClusterFirst"),running(n,"client"),("DNS lookup works",lambda r,n=n:bool(ip:=r.spec("svc","web",n).get("clusterIP")) and ip in r.kubectl("-n",n,"exec","client","--","nslookup","web."+n+".svc.cluster.local"))],solution=f"kubectl -n {n} delete pod client; kubectl -n {n} run client --image={BUSY} --restart=Always --command -- sleep 3600")
    n=ns("T16"); good=obj("HorizontalPodAutoscaler","web",n,"autoscaling/v2",spec={"scaleTargetRef":{"apiVersion":"apps/v1","kind":"Deployment","name":"web"},"minReplicas":1,"maxReplicas":5,"metrics":[{"type":"Resource","resource":{"name":"cpu","target":{"type":"Utilization","averageUtilization":60}}}]}); bad=copy.deepcopy(good); bad["spec"]["scaleTargetRef"]["name"]="missing-web"
    repair("T16","HPA wrong scale target","HPA web cannot locate its scale target. Correct it to existing Deployment web; retain min 1, max 5 and CPU utilization 60%. Metrics server intentionally absent.",good,bad,["spec.scaleTargetRef","spec.minReplicas","spec.maxReplicas","spec.metrics"],fixtures=[deploy(n)])
    n=ns("T17"); good=obj("PodDisruptionBudget","web",n,"policy/v1",spec={"minAvailable":1,"selector":{"matchLabels":{"app":"web"}}}); bad=copy.deepcopy(good); bad["spec"]["minAvailable"]=2
    repair("T17","disruption budget blocks maintenance","Two replicas of web are healthy but PDB web allows no voluntary disruptions. Adjust it to require at least one available replica, retaining its selector.",good,bad,["spec.minAvailable",("spec.selector",True)],fixtures=[deploy(n,replicas=2)],extra=[("One disruption allowed",lambda r,n=n:getpath(r.resource("pdb","web",n),"status.disruptionsAllowed")==1)])
    n=ns("T18"); good=obj("ResourceQuota","budget",n,spec={"hard":{"pods":"5"}}); bad=copy.deepcopy(good); bad["spec"]["hard"]["pods"]="0"
    repair("T18","quota blocks pod creation","Web cannot create pods because namespace quota blocks it. Adjust existing ResourceQuota budget to allow five pods, and restore web to one available replica.",good,bad,["spec.hard.pods"],fixtures=[],extra=[ready(n)])
    # quota must be applied before deployment so it really blocks.
    bank["T18"].task.manifests.append(deploy(n))
    n=ns("T19"); good=obj("Role","reader",n,"rbac.authorization.k8s.io/v1",rules=[{"apiGroups":[""],"resources":["configmaps"],"verbs":["get","list"]}]); bad=copy.deepcopy(good); bad["rules"][0]["verbs"]=["get"]
    rb=obj("RoleBinding","reader",n,"rbac.authorization.k8s.io/v1",roleRef={"apiGroup":"rbac.authorization.k8s.io","kind":"Role","name":"reader"},subjects=[{"kind":"ServiceAccount","name":"reader","namespace":n}])
    repair("T19","RBAC missing verb","SA reader can get but cannot list ConfigMaps. Correct existing Role reader to grant get/list ConfigMaps only. Keep existing binding.",good,bad,[("rules",True)],fixtures=[obj("ServiceAccount","reader",n),rb],extra=[("Can list",lambda r,n=n:r.can(n,"reader","list","configmaps")),("Cannot read Secrets",lambda r,n=n:not r.can(n,"reader","get","secrets"))])
    n=ns("T20"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":"","persistentVolumeReclaimPolicy":"Retain","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"}}); good=obj("PersistentVolumeClaim","data",n,spec={"accessModes":["ReadWriteOnce"],"storageClassName":"","resources":{"requests":{"storage":"1Gi"}},"volumeName":n}); bad=copy.deepcopy(good); bad["spec"]["resources"]["requests"]["storage"]="2Gi"
    repair("T20","PVC capacity mismatch",f"PVC data is Pending despite available PV {n}. Recreate the unbound claim if needed so it requests 1Gi RWO, empty class, bound to the supplied PV. Do not change the PV.",good,bad,["spec.resources.requests.storage","spec.accessModes","spec.volumeName"],fixtures=[pv],extra=[("Bound",lambda r,n=n:phase(r,"pvc","data",n,"Bound"))],solution=f"kubectl -n {n} delete pvc data\n"+yaml_solution([good]))
    n=ns("T21"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":"","persistentVolumeReclaimPolicy":"Retain","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"}}); good=obj("PersistentVolumeClaim","data",n,spec={"accessModes":["ReadWriteOnce"],"storageClassName":"","resources":{"requests":{"storage":"1Gi"}},"volumeName":n}); bad=copy.deepcopy(good); bad["spec"]["storageClassName"]="not-installed"
    repair("T21","PVC class mismatch",f"Claim data cannot bind to PV {n}. Correct the storage class to explicitly empty. Recreate unbound claim if needed; keep its size/access and the PV unchanged.",good,bad,["spec.storageClassName","spec.accessModes","spec.resources.requests.storage"],fixtures=[pv],extra=[("Correct binding",lambda r,n=n:phase(r,"pvc","data",n,"Bound") and r.spec("pvc","data",n).get("volumeName")==n)],solution=f"kubectl -n {n} delete pvc data\n"+yaml_solution([good]))
    n=ns("T22"); good=pod(n); good["spec"]["volumes"]=[{"name":"data","emptyDir":{}}]; good["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data"}]; bad=copy.deepcopy(good); bad["spec"]["containers"][0]["volumeMounts"][0]["mountPath"]="/wrong"
    repair("T22","wrong volume mount","Task expects a writable emptyDir named data at /data, but it is mounted elsewhere. Recreate the Pod as necessary, preserving busybox:1.36 and sleep 3600.",good,bad,["spec.volumes","spec.containers.0.volumeMounts"],extra=[running(n)],solution=f"kubectl -n {n} delete pod task\n"+yaml_solution([good]))
    n=ns("T23")
    add("T23","troubleshooting","cordoned worker","b-worker is healthy but unavailable for normal scheduling. Restore schedulability without removing control-plane taints.", "Inspect kubectl get nodes and spec.unschedulable.","kubectl --context exam-b uncordon b-worker",[("Schedulable",lambda r:bool(x:=r.resource("node","b-worker")) and not x.get("spec",{}).get("unschedulable")),("Ready",lambda r:condition(r,"node","b-worker",None,"Ready"))],namespaced=False,cluster="b",group="b-node",actions=[("b-cp",("sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","cordon","b-worker"))])
    n=ns("T24")
    taint="maintenance="+value+":NoSchedule"
    add("T24","troubleshooting","unexpected worker taint","b-worker was accidentally marked for maintenance. Remove the maintenance NoSchedule taint only; keep the worker healthy.","Inspect kubectl describe node b-worker.","kubectl --context exam-b taint node b-worker maintenance:NoSchedule-",[("Maintenance taint removed",lambda r:bool(x:=r.resource("node","b-worker")) and not any(t.get("key")=="maintenance" for t in x.get("spec",{}).get("taints",[]))),("Worker Ready",lambda r:condition(r,"node","b-worker",None,"Ready"))],namespaced=False,cluster="b",group="b-node",actions=[("b-cp",("sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","taint","node","b-worker",taint))])
    n=ns("T25")
    add("T25","troubleshooting","container runtime service","The runtime on b-worker is stopped and disabled. Restore containerd, ensure it starts on boot, and return b-worker to Ready.","SSH b-worker; inspect systemctl and journalctl.","ssh b-worker; sudo systemctl enable --now containerd",[("Runtime active",shellcheck("b-worker","systemctl","is-active","containerd",expected="active")),("Runtime enabled",shellcheck("b-worker","systemctl","is-enabled","containerd",expected="enabled")),("Worker Ready",lambda r:condition(r,"node","b-worker",None,"Ready"))],namespaced=False,cluster="b",group="b-node",actions=[("b-worker",("sudo","systemctl","disable","--now","containerd"))])
    n=ns("T26")
    # Fault affects only kubelet config's runtime-independent static pod path on a new
    # static pod, not the control plane itself.
    manifest=pod("kube-system","exam-static-"+suffix); manifest["spec"]["containers"][0]["command"]=["sh","-c","exit 1"]; manifest["metadata"]["labels"]={"app":"exam-static-"+suffix}
    mirror="exam-static-"+suffix+"-b-cp"
    raw=yaml.safe_dump(manifest)
    add("T26","troubleshooting","static pod startup","On b-cp an exam-static workload in kube-system keeps restarting. Repair its static Pod manifest to run busybox:1.36 sleep 3600. Do not delete control-plane manifests.","Inspect /etc/kubernetes/manifests and container logs.",f"ssh b-cp; sudoedit /etc/kubernetes/manifests/exam-static-{suffix}.yaml; set command: [sleep, '3600']",[("Mirror Pod uses expected image",fieldcheck("pod",mirror,"kube-system","spec.containers.0.image",BUSY)[1]),("Mirror Pod running",lambda r,m=mirror:phase(r,"pod",m,"kube-system","Running") and condition(r,"pod",m,"kube-system","Ready")),("Static manifest fixed",lambda r,s=suffix:subset(yaml.safe_load(lab.output("b-cp","sudo","cat",f"/etc/kubernetes/manifests/exam-static-{s}.yaml")),{"spec":{"containers":[{"image":BUSY,"command":["sleep","3600"]}]}}))],namespaced=False,cluster="b",actions=[("b-cp",("sudo","bash","-c",f"printf %s {shlex.quote(raw)} > /etc/kubernetes/manifests/exam-static-{suffix}.yaml"))])

    n=ns("A22"); path=n+"/upgrade.yaml"
    target={"apiVersion":"kubeadm.k8s.io/v1beta4","kind":"UpgradeConfiguration","apply":{"certificateRenewal":True,"etcdUpgrade":True},"node":{"certificateRenewal":True}}
    add("A22",A,"kubeadm upgrade configuration",f"Prepare ~/exam/{path} as kubeadm v1beta4 UpgradeConfiguration enabling certificate renewal and etcd upgrade for apply, certificate renewal for node. Do not upgrade the running lab.","Look up kubeadm UpgradeConfiguration.","Write this YAML:\n"+yaml.safe_dump(target),[("API version and type",lambda r,p=path,t=target:subset(read_exam_yaml(p),{k:t[k] for k in ("apiVersion","kind")})),("Control plane upgrade options",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"apply":t["apply"]})),("Node upgrade options",lambda r,p=path,t=target:subset(read_exam_yaml(p),{"node":t["node"]}))],namespaced=False)
    n=ns("A23")
    add("A23",A,"host network prerequisite",f"On b-worker enable IPv4 forwarding at runtime and persist net.ipv4.ip_forward=1 in /etc/sysctl.d/98-{n}.conf. Do not modify any other kernel setting.","sysctl -w and a sysctl.d drop-in.",f"ssh b-worker; echo net.ipv4.ip_forward=1 | sudo tee /etc/sysctl.d/98-{n}.conf; sudo sysctl -w net.ipv4.ip_forward=1",[("Runtime forwarding",shellcheck("b-worker","sysctl","-n","net.ipv4.ip_forward",expected="1")),("Persistent setting",lambda r,n=n:bool(__import__("re").search(r"(?m)^\s*net\.ipv4\.ip_forward\s*=\s*1\s*$",lab.output("b-worker","sudo","cat",f"/etc/sysctl.d/98-{n}.conf"))))],cluster="b",namespaced=False,group="b-node")
    n=ns("W13"); d=deploy(n); d["metadata"]["annotations"]={"deployment.kubernetes.io/revision":"1"}
    # Use real rollout history: setup first waits healthy then changes env, leaving a new revision.
    add("W13",W,"deployment rollback","Existing web was updated from MODE=stable to MODE=canary. Roll it back to stable using rollout history. Keep one replica available.","kubectl rollout history and rollout undo.",f"kubectl -n {n} rollout undo deployment/web",[fieldcheck("deploy","web",n,"spec.template.spec.containers.0.env",[{"name":"MODE","value":"stable"}]),ready(n)],fixtures=[deepmerge(deploy(n),{"spec":{"template":{"spec":{"containers":[deepmerge(deploy(n)["spec"]["template"]["spec"]["containers"][0],{"env":[{"name":"MODE","value":"stable"}]})]}}}})],actions=[("a-cp",("sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","-n",n,"set","env","deployment/web","MODE=canary")),("a-cp",("sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","-n",n,"rollout","status","deployment/web","--timeout=80s"))])
    n=ns("W14"); daemon=obj("DaemonSet","agent",n,"apps/v1",spec={"selector":{"matchLabels":{"app":"agent"}},"template":{"metadata":{"labels":{"app":"agent"}},"spec":{"tolerations":[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists","effect":"NoSchedule"}],"containers":[{"name":"agent","image":BUSY,"command":["sleep","3600"]}]}}})
    create("W14",W,"DaemonSet per node","Create DaemonSet agent using busybox:1.36 sleep 3600 with app=agent, tolerating the control-plane NoSchedule taint. Ensure both nodes run a Ready agent.",[daemon],[["spec.selector","spec.template.spec.tolerations","spec.template.spec.containers"]],extra=[("Two ready agents",lambda r,n=n:getpath(r.resource("ds","agent",n),"status.numberReady")==2 and getpath(r.resource("ds","agent",n),"status.desiredNumberScheduled")==2)])
    n=ns("W15"); s=svc(n,"peers",selector="db"); s["spec"]["clusterIP"]="None"; sts=obj("StatefulSet","db",n,"apps/v1",spec={"serviceName":"peers","replicas":2,"selector":{"matchLabels":{"app":"db"}},"template":{"metadata":{"labels":{"app":"db"}},"spec":{"containers":[{"name":"db","image":NGINX,"ports":[{"containerPort":80}]}]}}})
    create("W15",W,"StatefulSet stable identity","Create headless Service peers selecting app=db, port 80, and StatefulSet db with 2 nginx:1.27-alpine replicas, serviceName peers, app=db. Ensure both ordered pod identities run.",[s,sts],[["spec.clusterIP","spec.selector"],["spec.serviceName","spec.replicas","spec.selector"]],extra=[("Both named Pods Ready",lambda r,n=n:all(condition(r,"pod","db-"+str(i),n,"Ready") for i in (0,1)))])
    n=ns("S09"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"storageClassName":"","persistentVolumeReclaimPolicy":"Retain","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"}})
    claim=obj("PersistentVolumeClaim","data",n,spec={"volumeName":n,"storageClassName":"","accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"1Gi"}}})
    p=pod(n); p["spec"]["volumes"]=[{"name":"data","persistentVolumeClaim":{"claimName":"data","readOnly":True}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data","readOnly":True}]
    create("S09",S,"read-only claim mount","Existing data PVC is backed by a hostPath PV. Create running busybox:1.36 Pod task with volume data mounted at /data read-only at both volume and mount level.",[p],[["spec.volumes","spec.containers.0.volumeMounts"]],fixtures=[pv,claim],extra=[running(n)])
    n=ns("N17"); gclass=obj("GatewayClass",n,api="gateway.networking.k8s.io/v1",spec={"controllerName":"exam.local/gateway"}); gw=obj("Gateway","edge",n,"gateway.networking.k8s.io/v1",spec={"gatewayClassName":n,"listeners":[{"name":"http","protocol":"HTTP","port":80}]}); route=obj("HTTPRoute","split",n,"gateway.networking.k8s.io/v1",spec={"parentRefs":[{"name":"edge"}],"rules":[{"backendRefs":[{"name":"stable","port":80,"weight":90},{"name":"canary","port":80,"weight":10}]}]})
    create("N17",N,"HTTPRoute weighted traffic","Configure HTTPRoute split attached to edge, forwarding 90% to stable:80 and 10% to canary:80 using backend weights 90 and 10. Gateway API configuration only.",[route],[["spec.parentRefs","spec.rules"]],fixtures=[gclass,gw,svc(n,"stable"),svc(n,"canary"),deploy(n)],gateway=True)
    n=ns("T27"); good=deploy(n); good["spec"]["template"]["spec"]["containers"][0]["startupProbe"]={"httpGet":{"path":"/","port":80},"failureThreshold":6,"periodSeconds":5}; bad=copy.deepcopy(good); bad["spec"]["template"]["spec"]["containers"][0]["startupProbe"]["httpGet"]["port"]=81
    repair("T27","startup probe never succeeds","Web never passes its startup probe. Correct it to HTTP GET / port 80, keeping 6 failures and 5-second period.",good,bad,["spec.template.spec.containers.0.startupProbe"],extra=[ready(n)])
    return bank, fault

def read_exam_text(path):
    try:
        return lab.output("terminal","bash","-c",'cat "$HOME/exam/$1"',"_",path)
    except subprocess.CalledProcessError as e:
        if "No such file" in (e.stderr or ""): return ""
        raise

def read_exam_docs(path):
    try: return [d for d in yaml.safe_load_all(read_exam_text(path)) if isinstance(d,dict)]
    except yaml.YAMLError: return []

def read_exam_yaml(path):
    docs=read_exam_docs(path)
    return docs[0] if len(docs)==1 else {}

def read_exam_json(path):
    try:
        value=json.loads(read_exam_text(path))
        return value if isinstance(value,dict) else {}
    except ValueError: return {}

def helm_release(r,ns,name):
    return any(x.get("type")=="helm.sh/release.v1" for x in lab.get(r.cluster,"get","secrets","-n",ns,"-l",f"owner=helm,name={name},status=deployed").get("items",[]))

def bootstrap_tokens(r,desc):
    import base64
    def decode(x): return {k:base64.b64decode(v).decode() for k,v in x.get("data",{}).items()}
    return [dict(d,created=s.get("metadata",{}).get("creationTimestamp","")) for s in lab.get(r.cluster,"get","secrets","-n","kube-system").get("items",[])
            if s.get("type")=="bootstrap.kubernetes.io/token"
            and (d:=decode(s)).get("description")==desc]

def token_ttl(d):
    from datetime import datetime,timezone
    try:
        left=(datetime.fromisoformat(d["expiration"].replace("Z","+00:00"))-datetime.now(timezone.utc)).total_seconds()
        # The exam itself is two hours; allow a token created early in the session.
        duration=(datetime.fromisoformat(d["expiration"].replace("Z","+00:00"))-datetime.fromisoformat(d["created"].replace("Z","+00:00"))).total_seconds()
        return left > 0 and abs(duration-7200)<=30
    except (KeyError,ValueError): return False

def token_usage(d):
    return d.get("usage-bootstrap-authentication")=="true" and d.get("usage-bootstrap-signing")=="true"

def strict_rules(actual, expected):
    def canonical(x):
        if isinstance(x,dict): return {k:canonical(v) for k,v in x.items()}
        if isinstance(x,list): return sorted((canonical(v) for v in x),key=lambda v:json.dumps(v,sort_keys=True))
        return x
    return canonical(actual)==canonical(expected)

def plan(seed,mode="exam",history=None):
    """A seed is sufficient for unbiased exam/practice. Study takes a frozen plan.
    Groups prevent mutually conflicting node lifecycle tasks in the same exam.
    """
    bank,_=build(seed)
    rng=random.Random(seed ^ 0x56CA2026)
    groups=set()
    selected=[]
    stats=history or {}
    for domain, points in QUOTAS.items():
        pool=[k for k,s in bank.items() if s.task.domain==domain]
        for weight in points:
            eligible=[k for k in pool if not bank[k].group or bank[k].group not in groups]
            if not eligible: raise RuntimeError("Question bank exhausted")
            if mode=="study":
                def priority(k):
                    h=stats.get(k,{})
                    d=stats.get("domain:"+domain,{})
                    # Explore unseen tasks. Revisit weak objectives; domain
                    # weakness increases relative priority for unfamiliar objectives
                    # only when there are prior attempts.
                    n=h.get("attempts",0)
                    if not n: return 2.5 + (1-d.get("mean",.5))
                    return 1 + 5*(1-h.get("mean",0)) + (1-h.get("last",0))
                key=rng.choices(eligible,weights=[priority(k) for k in eligible],k=1)[0]
            else: key=rng.choice(eligible)
            pool.remove(key)
            if bank[key].group: groups.add(bank[key].group)
            selected.append({"key":key,"points":weight})
    rng.shuffle(selected)
    return {"version":VERSION,"selection":selected}

def scale_checks(checks, points):
    # Integer scoring, positive independent criteria. If the author has more
    # criteria than available points combine adjacent criteria transparently.
    checks=copy.deepcopy(checks)
    while len(checks)>points:
        a,b=checks[-2:]
        checks[-2:]=[Check(a.points+b.points,a.description+" AND "+b.description,
                          lambda r,a=a,b=b:bool(a.test(r)) and bool(b.test(r)))]
    weights=[c.points for c in checks]
    remaining=points-len(checks)
    raw=[remaining*w/sum(weights) for w in weights]
    allocated=[1+int(x) for x in raw]
    for i in sorted(range(len(checks)),key=lambda i:raw[i]-int(raw[i]),reverse=True)[:points-sum(allocated)]:
        allocated[i]+=1
    return [Check(n,c.description,c.test) for n,c in zip(allocated,checks)]

def materialize(seed, selection):
    if selection.get("version")!=VERSION: raise RuntimeError("Unsupported bank version; restore matching source.")
    bank,fault=build(seed)
    rows=selection["selection"]
    if len(rows)!=17 or len({x["key"] for x in rows})!=17:
        raise RuntimeError("Invalid saved exam selection")
    counts=Counter(); groups=set(); out=[]
    for i,row in enumerate(rows,1):
        s=bank[row["key"]]
        if s.group and s.group in groups: raise RuntimeError("Conflicting saved node tasks")
        if s.group: groups.add(s.group)
        points=row["points"]
        counts[s.task.domain]+=points
        s.task.id=f"Q{i:02}"
        s.task.checks=scale_checks(s.task.checks,points)
        # Stable key is private to the simulator host; display IDs are per exam.
        s.task.bank_key=s.key
        out.append(s)
    if dict(counts)!=DOMAINS: raise RuntimeError("Invalid saved exam point distribution")
    return out,fault

def tasks_for(seed,selection):
    return [s.task for s in materialize(seed,selection)[0]]

def _chart(home):
    chart=home+"/exam/web-chart"
    lab.write_guest("terminal",chart+"/Chart.yaml","apiVersion: v2\nname: practice-web\nversion: 0.1.0\n")
    lab.write_guest("terminal",chart+"/values.yaml","replicaCount: 1\n")
    manifest=deploy("placeholder","portal")
    manifest["metadata"].pop("namespace")
    raw=yaml.safe_dump(manifest).replace("name: portal","name: {{ .Release.Name }}",1).replace("replicas: 1","replicas: {{ .Values.replicaCount }}",1)
    lab.write_guest("terminal",chart+"/templates/deployment.yaml",raw)

GATEWAY_VERSION="v1.4.1"
GATEWAY_URL=f"https://github.com/kubernetes-sigs/gateway-api/releases/download/{GATEWAY_VERSION}/standard-install.yaml"

def gateway_crds():
    # Upstream standard channel is pinned; no container images or paid service.
    # Cache separately under the project's existing excluded cache root.
    from pathlib import Path
    path=lab.ROOT/"cache"/f"gateway-api-{GATEWAY_VERSION}.yaml"
    if not path.exists():
        # Fetch on exam control plane, same authorized project isolation as original Calico manifests.
        raw=lab.output("a-cp","curl","-fLsS","--retry","3",GATEWAY_URL,timeout=150)
        docs=[d for d in yaml.safe_load_all(raw) if d]
        validate_gateway(docs)
        path.parent.mkdir(parents=True,exist_ok=True)
        temp=path.with_suffix(".partial")
        temp.write_text(raw); temp.replace(path)
    docs=[d for d in yaml.safe_load_all(path.read_text()) if d]
    validate_gateway(docs)
    lab.kubectl("a","apply","--server-side","-f","-",data=yaml.safe_dump_all(docs),timeout=120)
    lab.kubectl("a","wait","--for=condition=Established","crd",
                "gatewayclasses.gateway.networking.k8s.io","gateways.gateway.networking.k8s.io",
                "httproutes.gateway.networking.k8s.io","--timeout=100s",timeout=120)

def validate_gateway(docs):
    if not docs or any(d.get("kind")!="CustomResourceDefinition" or
                       not d.get("metadata",{}).get("name","").endswith(".gateway.networking.k8s.io") for d in docs):
        raise RuntimeError("Unexpected Gateway API manifest; remove invalid cached manifest and retry.")
    if not {"gatewayclasses.gateway.networking.k8s.io","gateways.gateway.networking.k8s.io","httproutes.gateway.networking.k8s.io"} <= {d["metadata"]["name"] for d in docs}:
        raise RuntimeError("Gateway API standard manifest incomplete.")

def _inject_legacy_fault(fault):
    if fault=="masked":
        lab.guest("b-worker","sudo","systemctl","disable","--now","kubelet")
        lab.guest("b-worker","sudo","systemctl","mask","kubelet")
    elif fault=="disabled":
        lab.guest("b-worker","sudo","systemctl","disable","--now","kubelet")
    else:
        lab.guest("b-worker","sudo","bash","-c","mkdir -p /etc/systemd/system/kubelet.service.d; printf '[Service]\\nExecStart=\\nExecStart=/usr/bin/kubelet --invalid-exam-flag\\n' >/etc/systemd/system/kubelet.service.d/99-exam.conf; systemctl daemon-reload; systemctl restart kubelet || true")

def setup(seed,selection):
    scenarios,fault=materialize(seed,selection)
    print("Preparing selected question fixtures; timer has not started.",flush=True)
    # Use the currently installed, user-patched cache implementation verbatim.
    from . import imagecache
    imagecache.ensure_images({NGINX:lab.NODES,BUSY:lab.NODES})
    if any(s.gateway for s in scenarios): gateway_crds()
    home=lab.output("terminal","bash","-c","echo $HOME")
    if any(s.key in ("L02","A11","A12") for s in scenarios): _chart(home)
    for s in scenarios:
        c=s.task.context[-1]
        for p,content in s.files.items():
            lab.write_guest("terminal",home+"/exam/"+p,content)
        # CRDs need discovery to settle before dependent resources can be applied.
        for m in s.task.manifests:
            lab.apply(c,m)
            if m["kind"]=="ResourceQuota":
                # Ensure quota admission has initialized the intentionally broken fixture.
                lab.kubectl(c,"-n",m["metadata"]["namespace"],"wait","--for=jsonpath={.status.hard.pods}="+m["spec"]["hard"]["pods"],"resourcequota/"+m["metadata"]["name"],"--timeout=60s",timeout=80)
            if m["kind"]=="CustomResourceDefinition":
                lab.kubectl(c,"wait","--for=condition=Established","crd",m["metadata"]["name"],"--timeout=90s",timeout=110)
        # Wait for healthy fixtures only. Explicitly list intentionally broken
        # deployments instead of assuming all troubleshooting fixtures are broken.
        broken={"L14","L16","T01","T02","T03","T04","T05","T06","T07","T08","T09","T10","T11","T18","T27"}
        for m in s.task.manifests:
            if m["kind"]=="Deployment" and s.key not in broken:
                lab.kubectl(c,"-n",m["metadata"]["namespace"],"rollout","status","deploy/"+m["metadata"]["name"],"--timeout=180s",timeout=200)
        for args in s.waits: lab.kubectl(c,*args,timeout=200)
    # Host faults last: a candidate cannot be penalized for a fixture depending on
    # a stopped b-worker during setup. No production kubeconfig or host fabric.
    for s in scenarios:
        for node,args in s.actions: lab.guest(node,*args,timeout=120)
        if s.key=="L17": _inject_legacy_fault(fault)
        if s.key in ("L17","T25"):
            for _ in range(65):
                node=lab.get("b","get","node","b-worker")
                if not any(x.get("type")=="Ready" and x.get("status")=="True" for x in node.get("status",{}).get("conditions",[])): break
                time.sleep(3)
            else: raise RuntimeError("Fault did not make b-worker NotReady")
    return [s.task for s in scenarios]

def grade(task):
    result=grade_task(task)
    result["bank_key"]=getattr(task,"bank_key",task.id)
    # Snapshot the actual review text, preserving it even if the bank changes later.
    result["prompt"]=task.prompt
    result["solution"]=task.solution
    result["context"]=task.context
    return result
