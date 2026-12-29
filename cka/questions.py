"""Original, seeded performance tasks. Nothing here is copied from an exam."""
from dataclasses import dataclass, field
import random, json, subprocess
from . import lab

NGINX = "nginx:1.27-alpine"
BUSY = "busybox:1.36"
DOMAINS = {"architecture":25,"workloads":15,"networking":20,"storage":10,"troubleshooting":30}

@dataclass
class Check:
    points: int
    description: str
    test: object

@dataclass
class Task:
    id: str
    domain: str
    context: str
    prompt: str
    hint: str
    solution: str
    checks: list[Check]
    manifests: list = field(default_factory=list)
    @property
    def points(self):
        return sum(c.points for c in self.checks)

def obj(kind, name, ns=None, api="v1", **fields):
    return {"apiVersion":api,"kind":kind,"metadata":{"name":name, **({"namespace":ns} if ns else {})},**fields}

def deploy(ns, name="web", image=NGINX, replicas=1, **pod):
    return obj("Deployment", name, ns, "apps/v1", spec={
        "replicas":replicas,"selector":{"matchLabels":{"app":name}},
        "template":{"metadata":{"labels":{"app":name}},"spec":{
            "containers":[{"name":"web","image":image,"ports":[{"containerPort":80}],
                           "resources":{"requests":{"cpu":"50m","memory":"32Mi"}}}], **pod}}})

def svc(ns, name="web", selector="web", port=80, **extra):
    return obj("Service",name,ns,spec={"selector":{"app":selector},"ports":[{"port":port,"targetPort":80}],**extra})

def namespace(ns):
    return obj("Namespace",ns)

class Reader:
    def __init__(self, context):
        self.cluster=context[-1]
        self.cache={}
    def resource(self, kind, name, ns=None):
        key=(kind,name,ns)
        if key not in self.cache:
            args=["get",kind,name]+(["-n",ns] if ns else [])
            try:
                self.cache[key]=lab.get(self.cluster,*args)
            except subprocess.CalledProcessError as e:
                if "notfound" in (e.stderr or "").lower() or "not found" in (e.stderr or "").lower() or "doesn't have a resource type" in (e.stderr or "").lower():
                    self.cache[key]={}
                else: raise
        return self.cache[key]
    def spec(self,kind,name,ns=None):
        return self.resource(kind,name,ns).get("spec",{})
    def kubectl(self,*args):
        return lab.kubectl(self.cluster,*args)
    def can(self, ns, sa, verb, resource):
        try:
            return self.kubectl("auth","can-i",verb,resource,"-n",ns,"--as=system:serviceaccount:"+ns+":"+sa).strip()=="yes"
        except subprocess.CalledProcessError as e:
            if (e.stdout or "").strip()=="no": return False
            raise
    def ready(self,ns,name,n=1):
        return self.resource("deployment",name,ns).get("status",{}).get("availableReplicas",0)==n
    def endpoints(self,ns,name):
        data=lab.get(self.cluster,"get","endpointslices","-n",ns,"-l","kubernetes.io/service-name="+name)
        return any(ep.get("conditions",{}).get("ready",True) and ep.get("addresses") for s in data.get("items",[]) for ep in s.get("endpoints",[]))

def make(seed):
    rng=random.Random(seed)
    suffix=f"{rng.randrange(1000,9999)}"
    replicas=rng.choice([2,3])
    port=rng.choice([8080,8090,8888])
    nodeport=rng.randrange(30100,30200)
    maxrep=rng.choice([4,5,6]); cpu=rng.choice([55,65,75])
    size=rng.choice(["1Gi","2Gi"]); color=rng.choice(["blue","green","amber"])
    fault=rng.choice(["masked","bad-config","disabled"])
    typo=rng.choice(["nginx:no-such-exam-tag","nginx:invalid-lab-image"])
    tasks=[]
    def add(i,d,c,ns,prompt,hint,solution,checks,manifests=()):
        tasks.append(Task(f"Q{i:02}",d,"exam-"+c,
            (f"Namespace: {ns}\n" if ns else "")+prompt,hint,solution,
            [Check(*x) for x in checks],([namespace(ns)] if ns else [])+list(manifests)))
    # Architecture (7+6+6+6)
    ns=f"access-{suffix}"
    add(1,"architecture","a",ns,
        "Create ServiceAccount observer. Grant it get and list on pods in this namespace only. It must not delete pods or read secrets.",
        "Use a namespaced Role and RoleBinding; test with auth can-i --as.",
        f"kubectl create sa observer -n {ns}; kubectl create role pod-reader --verb=get,list --resource=pods -n {ns}; kubectl create rolebinding observer --role=pod-reader --serviceaccount={ns}:observer -n {ns}",
        [(1,"Service account exists",lambda r:bool(r.resource("sa","observer",ns1))),
         (2,"Can get pods",lambda r:r.can(ns1,"observer","get","pods")),
         (2,"Can list pods",lambda r:r.can(ns1,"observer","list","pods")),
         (2,"Cannot delete pods or get secrets or list pods elsewhere",lambda r:False )])
    ns1=ns
    # Verify the binding does not confer cross-namespace access using original SA identity.
    def scoped(r):
        if not r.resource("sa","observer",ns1) or r.can(ns1,"observer","delete","pods") or r.can(ns1,"observer","get","secrets"): return False
        try:
            return r.kubectl("auth","can-i","list","pods","-n","default","--as=system:serviceaccount:"+ns1+":observer")=="no"
        except subprocess.CalledProcessError as e:
            if (e.stdout or "").strip()=="no": return True
            raise
    tasks[-1].checks[-1].test=scoped
    ns2=f"charts-{suffix}"
    add(2,"architecture","a",ns2,
        f"Install the supplied local Helm chart ~/exam/web-chart as release portal with replicaCount={replicas}. Ensure the deployment is available.",
        "helm upgrade --install accepts --set and --namespace.",
        f"helm upgrade --install portal ~/exam/web-chart -n {ns2} --set replicaCount={replicas}; kubectl -n {ns2} rollout status deploy/portal",
        [(2,"Helm release Secret exists",lambda r:r.resource("secret","sh.helm.release.v1.portal.v1",ns2).get("type")=="helm.sh/release.v1" or any(x.get("type")=="helm.sh/release.v1" for x in lab.get("a","get","secrets","-n",ns2,"-l","owner=helm,name=portal,status=deployed").get("items",[]))),
         (2,"Correct replica count",lambda r:r.spec("deployment","portal",ns2).get("replicas")==replicas),
         (2,"All replicas available",lambda r:r.ready(ns2,"portal",replicas))])
    snapshot=f"/var/lib/etcd/exam-{suffix}.db"
    def snapshot_valid(r):
        s=r.kubectl("-n","kube-system","exec","etcd-b-cp","--","etcdutl","snapshot","status",snapshot,"-w","json")
        return json.loads(s).get("revision",0)>0
    def snapshot_exists(r):
        try: return bool(r.kubectl("-n","kube-system","exec","etcd-b-cp","--","etcdutl","snapshot","status",snapshot,"-w","table"))
        except subprocess.CalledProcessError as e:
            if "no such file" in (e.stderr or "").lower() or "does not exist" in (e.stderr or "").lower(): return False
            raise
    add(3,"architecture","b",None,
        f"Take a valid snapshot of the stacked etcd database to {snapshot} on b-cp. Keep etcd running. The path is mounted in the etcd static pod.",
        "Use etcdctl in etcd-b-cp with the etcd CA, server certificate and key under /etc/kubernetes/pki/etcd.",
        f"kubectl -n kube-system exec etcd-b-cp -- etcdctl --endpoints=https://127.0.0.1:2379 --cacert=/etc/kubernetes/pki/etcd/ca.crt --cert=/etc/kubernetes/pki/etcd/server.crt --key=/etc/kubernetes/pki/etcd/server.key snapshot save {snapshot}; kubectl -n kube-system exec etcd-b-cp -- etcdutl snapshot status {snapshot}",
        [(2,"Snapshot readable by etcdutl",snapshot_exists),(4,"Valid nonempty revision",snapshot_valid)])
    ns4=f"extensions-{suffix}"
    add(4,"architecture","a",ns4,
        f"Create a namespaced CRD widgets.exam.local (group exam.local, plural widgets, singular widget, kind Widget, served/storage version v1). Require spec.color to be a string. Create Widget sample with spec.color={color}.",
        "Use apiextensions.k8s.io/v1. Provide a structural OpenAPI schema.",
        f"Create CRD with spec.scope: Namespaced, spec.names.plural: widgets, singular: widget, kind: Widget, spec.group: exam.local and versions: [v1 served/storage true] with openAPIV3Schema type object, properties.spec type object, properties.color type string, required: [color] under spec and required: [spec] on root. Apply exam.local/v1 Widget sample in {ns4} with spec.color: {color}.",
        [(2,"CRD names and scope",lambda r:(s:=r.spec("crd","widgets.exam.local")).get("scope")=="Namespaced" and s.get("group")=="exam.local" and s.get("names",{}).get("kind")=="Widget" and s.get("names",{}).get("singular")=="widget"),
         (2,"v1 schema and required color",lambda r:any(v.get("name")=="v1" and v.get("served") and v.get("storage") and (sc:=v.get("schema",{}).get("openAPIV3Schema",{}).get("properties",{}).get("spec",{})).get("properties",{}).get("color",{}).get("type")=="string" and "color" in sc.get("required",[]) for v in r.spec("crd","widgets.exam.local").get("versions",[]))),
         (2,"Widget instance correct",lambda r:r.spec("widgets.exam.local","sample",ns4).get("color")==color)])
    # Workloads (5+5+5)
    ns5=f"scale-{suffix}"
    add(5,"workloads","a",ns5,
        f"Scale deployment web to {replicas} replicas and change the web container's CPU request to 100m. Keep all replicas available.",
        "Use kubectl scale and kubectl set resources.",
        f"kubectl -n {ns5} scale deploy web --replicas={replicas}; kubectl -n {ns5} set resources deploy web -c web --requests=cpu=100m,memory=32Mi",
        [(2,"Desired replicas",lambda r:r.spec("deploy","web",ns5).get("replicas")==replicas),
         (2,"CPU request",lambda r:any(c.get("name")=="web" and c.get("resources",{}).get("requests",{}).get("cpu")=="100m" for c in r.spec("deploy","web",ns5).get("template",{}).get("spec",{}).get("containers",[]))),
         (1,"Available replicas",lambda r:r.ready(ns5,"web",replicas))],[deploy(ns5)])
    ns6=f"schedule-{suffix}"
    add(6,"workloads","a",ns6,
        f"Label a-worker with pool={color}. Create pod pinned using nodeSelector pool={color}, container task image {BUSY}, command sleep 3600. It must run on a-worker.",
        "kubectl label node; create a pod manifest with spec.nodeSelector.",
        f"kubectl label node a-worker pool={color}; create Pod pinned with nodeSelector: {{pool: {color}}}, containers: [{{name: task, image: {BUSY}, command: [sleep, '3600']}}] in {ns6}.",
        [(1,"Node label",lambda r:r.resource("node","a-worker").get("metadata",{}).get("labels",{}).get("pool")==color),
         (2,"Selector and image",lambda r:(s:=r.spec("pod","pinned",ns6)).get("nodeSelector",{}).get("pool")==color and any(c.get("name")=="task" and c.get("image") in [BUSY,"docker.io/library/"+BUSY] for c in s.get("containers",[]))),
         (2,"Pod running on selected node",lambda r:r.spec("pod","pinned",ns6).get("nodeName")=="a-worker" and r.resource("pod","pinned",ns6).get("status",{}).get("phase")=="Running")])
    ns7=f"autoscale-{suffix}"
    add(7,"workloads","a",ns7,
        f"Create HPA web targeting Deployment web, min 1, max {maxrep}, CPU utilization target {cpu}%. Metrics server is intentionally not installed; only the HPA configuration is assessed.",
        "Use autoscaling/v2 or kubectl autoscale.",
        f"Apply autoscaling/v2 HPA web in {ns7}: scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: web}}, minReplicas: 1, maxReplicas: {maxrep}, metrics: [{{type: Resource, resource: {{name: cpu, target: {{type: Utilization, averageUtilization: {cpu}}}}}}}].",
        [(2,"Target deployment",lambda r:r.spec("hpa","web",ns7).get("scaleTargetRef",{}).get("name")=="web" and r.spec("hpa","web",ns7).get("scaleTargetRef",{}).get("kind")=="Deployment"),
         (1,"Replica bounds",lambda r:(s:=r.spec("hpa","web",ns7)).get("minReplicas")==1 and s.get("maxReplicas")==maxrep),
         (2,"CPU utilization target",lambda r:any(m.get("type")=="Resource" and m.get("resource",{}).get("name")=="cpu" and m["resource"].get("target",{}).get("averageUtilization")==cpu for m in r.spec("hpa","web",ns7).get("metrics",[])))],[deploy(ns7)])
    # Networking (5x4)
    ns8=f"service-{suffix}"
    add(8,"networking","a",ns8,
        f"Expose deployment web with ClusterIP service frontend, service port {port}, targetPort 80. Ensure endpoints are ready.",
        "kubectl expose deployment; check EndpointSlices.",
        f"kubectl -n {ns8} expose deploy web --name=frontend --port={port} --target-port=80",
        [(2,"ClusterIP selector",lambda r:(s:=r.spec("svc","frontend",ns8)).get("type")=="ClusterIP" and s.get("selector",{}).get("app")=="web"),
         (2,"Correct ports",lambda r:any(p.get("port")==port and p.get("targetPort")==80 for p in r.spec("svc","frontend",ns8).get("ports",[]))),
         (1,"Ready endpoints",lambda r:r.endpoints(ns8,"frontend"))],[deploy(ns8)])
    ns9=f"nodeport-{suffix}"
    add(9,"networking","a",ns9,
        f"Create a NodePort service edge selecting app=web, port 80, targetPort 80, nodePort {nodeport}. Ensure endpoints are ready.",
        "Specify spec.type and spec.ports[].nodePort.",
        f"Apply Service edge in {ns9} with type: NodePort, selector: {{app: web}}, ports: [{{port: 80, targetPort: 80, nodePort: {nodeport}}}].",
        [(2,"NodePort service correct",lambda r:(s:=r.spec("svc","edge",ns9)).get("type")=="NodePort" and s.get("selector",{}).get("app")=="web"),
         (2,"Correct ports",lambda r:any(p.get("port")==80 and p.get("targetPort")==80 and p.get("nodePort")==nodeport for p in r.spec("svc","edge",ns9).get("ports",[]))),
         (1,"Ready endpoints",lambda r:r.endpoints(ns9,"edge"))],[deploy(ns9)])
    ns10=f"policy-{suffix}"
    def policy(r): return r.spec("netpol","web-ingress",ns10)
    def allowed(r):
        s=policy(r); ingress=s.get("ingress",[])
        return len(ingress)==1 and ingress[0].get("from")==[{"podSelector":{"matchLabels":{"role":"client"}}}] and len(ingress[0].get("ports",[]))==1 and ingress[0]["ports"][0].get("port")==80 and ingress[0]["ports"][0].get("protocol","TCP")=="TCP"
    add(10,"networking","a",ns10,
        "Create NetworkPolicy web-ingress selecting app=web. Allow incoming TCP/80 only from pods labeled role=client in this namespace. Do not restrict egress. Use a single ingress rule.",
        "A peer podSelector without namespaceSelector matches the same namespace.",
        f"Apply networking.k8s.io/v1 NetworkPolicy web-ingress in {ns10}: podSelector.matchLabels.app=web; policyTypes: [Ingress]; ingress: [{{from: [{{podSelector: {{matchLabels: {{role: client}}}}}}], ports: [{{protocol: TCP, port: 80}}]}}].",
        [(2,"Target selector",lambda r:policy(r).get("podSelector",{}).get("matchLabels")=={"app":"web"}),
         (1,"Ingress only",lambda r:policy(r).get("policyTypes")==["Ingress"] and not policy(r).get("egress")),
         (2,"Only permitted ingress",allowed)],[deploy(ns10),svc(ns10)])
    ns11=f"dns-{suffix}"
    fqdn=f"lookup.{ns11}.svc.cluster.local"
    def dnslog(r):
        try: return r.kubectl("-n",ns11,"logs","dns-check")
        except subprocess.CalledProcessError: return ""
    add(11,"networking","a",ns11,
        f"Create Pod dns-check using {BUSY}, restartPolicy Never, which runs nslookup {fqdn}. Its logs must demonstrate successful resolution of the existing service.",
        "kubectl run --restart=Never --command -- nslookup FQDN.",
        f"kubectl -n {ns11} run dns-check --image={BUSY} --restart=Never --command -- nslookup {fqdn}",
        [(2,"Pod and restart policy",lambda r:r.spec("pod","dns-check",ns11).get("restartPolicy")=="Never"),
         (1,"Completed successfully",lambda r:r.resource("pod","dns-check",ns11).get("status",{}).get("phase")=="Succeeded"),
         (2,"Logs contain service name and its ClusterIP",lambda r:fqdn in (log:=dnslog(r)) and bool(ip:=r.spec("svc","lookup",ns11).get("clusterIP")) and ip in log)],[svc(ns11,"lookup")])
    # Storage (5+5)
    ns12=f"volumes-{suffix}"
    pvname="archive-"+suffix
    claim=obj("PersistentVolumeClaim","archive",ns12,spec={"accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":size}},"storageClassName":"","volumeName":pvname})
    add(12,"storage","a",ns12,
        f"Create PV {pvname} with capacity {size}, ReadWriteOnce, Retain, storageClassName empty, hostPath /var/lib/cka/archive-{suffix} (DirectoryOrCreate). Bind the existing archive PVC.",
        "Explicit storage class empty and matching capacity are required.",
        f"Apply PV {pvname} with spec.capacity.storage={size}, accessModes: [ReadWriteOnce], persistentVolumeReclaimPolicy: Retain, storageClassName: '', hostPath: {{path: /var/lib/cka/archive-{suffix}, type: DirectoryOrCreate}}.",
        [(2,"PV capacity, access, class",lambda r:(s:=r.spec("pv",pvname)).get("capacity",{}).get("storage")==size and "ReadWriteOnce" in s.get("accessModes",[]) and s.get("storageClassName","")==""),
         (2,"Host path and Retain",lambda r:(s:=r.spec("pv",pvname)).get("hostPath")=={"path":"/var/lib/cka/archive-"+suffix,"type":"DirectoryOrCreate"} and s.get("persistentVolumeReclaimPolicy")=="Retain"),
         (1,"PVC bound",lambda r:r.resource("pvc","archive",ns12).get("status",{}).get("phase")=="Bound" and r.spec("pvc","archive",ns12).get("volumeName")==pvname)],[claim])
    ns13=f"mount-{suffix}"
    pvn="data-"+suffix
    data_pv=obj("PersistentVolume",pvn,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"persistentVolumeReclaimPolicy":"Retain","storageClassName":"","hostPath":{"path":"/var/lib/cka/data-"+suffix,"type":"DirectoryOrCreate"},"claimRef":{"name":"data","namespace":ns13}})
    def mount_valid(r):
        s=r.spec("pod","writer",ns13)
        vols={x["name"] for x in s.get("volumes",[]) if x.get("persistentVolumeClaim",{}).get("claimName")=="data"}
        return any(m.get("name") in vols and m.get("mountPath")=="/data" and not m.get("readOnly") for c in s.get("containers",[]) for m in c.get("volumeMounts",[]))
    add(13,"storage","a",ns13,
        f"Create PVC data requesting 1Gi RWO, storageClassName empty, bound to {pvn}. Create running Pod writer using {BUSY}, mount claim at /data, and write the exact text ready-{suffix} to /data/status.",
        "Use a PVC volume and a volumeMount; use a shell command followed by sleep.",
        f"Create PVC data with volumeName: {pvn}, storageClassName: '', accessModes: [ReadWriteOnce], requests.storage: 1Gi. Create Pod writer with busybox, a PVC volume and mountPath /data; command: [sh, -c, 'echo ready-{suffix} > /data/status; sleep 3600'].",
        [(2,"Correct bound PVC",lambda r:(s:=r.spec("pvc","data",ns13)).get("volumeName")==pvn and s.get("resources",{}).get("requests",{}).get("storage")=="1Gi" and r.resource("pvc","data",ns13).get("status",{}).get("phase")=="Bound"),
         (1,"Volume mounted",mount_valid),
         (2,"Marker content",lambda r:r.kubectl("-n",ns13,"exec","writer","--","cat","/data/status").strip()=="ready-"+suffix)],[data_pv])
    # Troubleshooting (8+8+7+7)
    ns14=f"broken-image-{suffix}"
    add(14,"troubleshooting","a",ns14,
        f"Deployment web cannot become available. Repair it using {NGINX}. Preserve the deployment and its replica count.",
        "Inspect events and container image.",
        f"kubectl -n {ns14} set image deploy/web web={NGINX}; kubectl -n {ns14} rollout status deploy/web",
        [(4,"Correct image and replica count",lambda r:(s:=r.spec("deploy","web",ns14)).get("replicas")==1 and any(c.get("name")=="web" and c.get("image") in [NGINX,"docker.io/library/"+NGINX] for c in s.get("template",{}).get("spec",{}).get("containers",[]))),
         (4,"Deployment available",lambda r:r.ready(ns14,"web"))],[deploy(ns14,image=typo)])
    ns15=f"broken-service-{suffix}"
    add(15,"troubleshooting","a",ns15,
        "Service web has no usable endpoints although its deployment is healthy. Repair connectivity without deleting or replacing the deployment or Service. Keep port 80.",
        "Compare selectors with the pod labels.",
        f"kubectl -n {ns15} patch svc web -p '{{\"spec\":{{\"selector\":{{\"app\":\"web\"}}}}}}'",
        [(4,"Selector and port correct",lambda r:(s:=r.spec("svc","web",ns15)).get("selector",{}).get("app")=="web" and any(p.get("port")==80 and p.get("targetPort")==80 for p in s.get("ports",[]))),
         (4,"Ready endpoint and deployment",lambda r:r.endpoints(ns15,"web") and r.ready(ns15,"web"))],[deploy(ns15),svc(ns15,selector="incorrect-"+suffix)])
    ns16=f"pending-{suffix}"
    add(16,"troubleshooting","a",ns16,
        "Deployment web is unschedulable because of an incorrect scheduling constraint. Repair the deployment so its pod runs on a-worker. Do not alter the control plane taint.",
        "Inspect Pending pod events and nodeSelector.",
        f"kubectl -n {ns16} patch deployment web --type=json -p='[{{\"op\":\"remove\",\"path\":\"/spec/template/spec/nodeSelector\"}}]'",
        [(3,"Invalid selector removed or corrected",lambda r:bool(s:=r.spec("deploy","web",ns16)) and s.get("template",{}).get("spec",{}).get("nodeSelector",{}).get("nonexistent")!="bad-"+suffix),
         (4,"Available deployment on worker",lambda r:r.ready(ns16,"web") and any(p.get("spec",{}).get("nodeName")=="a-worker" and p.get("status",{}).get("phase")=="Running" for p in lab.get("a","get","pods","-n",ns16,"-l","app=web").get("items",[])))],[deploy(ns16,nodeSelector={"nonexistent":"bad-"+suffix})])
    def kubelet_on(r):
        return lab.guest("b-worker","systemctl","is-active","kubelet",capture=True,check=False,timeout=20).stdout.strip()=="active"
    def kubelet_enabled(r):
        return lab.guest("b-worker","systemctl","is-enabled","kubelet",capture=True,check=False,timeout=20).stdout.strip()=="enabled"
    def worker_ready(r):
        return any(c.get("type")=="Ready" and c.get("status")=="True" for c in r.resource("node","b-worker").get("status",{}).get("conditions",[]))
    add(17,"troubleshooting","b",None,
        "The worker b-worker has become unhealthy after a system service misconfiguration. Restore kubelet, ensure it starts on boot and make the node Ready. SSH alias b-worker is available.",
        "Inspect systemctl status, is-enabled, journalctl and systemd drop-ins.",
        {"masked":"ssh b-worker; sudo systemctl unmask kubelet; sudo systemctl enable --now kubelet",
         "disabled":"ssh b-worker; sudo systemctl enable --now kubelet",
         "bad-config":"ssh b-worker; sudo rm /etc/systemd/system/kubelet.service.d/99-exam.conf; sudo systemctl daemon-reload; sudo systemctl enable --now kubelet"}[fault],
        [(2,"Kubelet active",kubelet_on),(2,"Kubelet enabled",kubelet_enabled),(3,"Worker Ready and schedulable",lambda r:worker_ready(r) and not r.spec("node","b-worker").get("unschedulable",False))])
    return tasks, fault

def setup(seed):
    tasks,fault=make(seed)
    print("Preparing original exam workloads and downloading images...",flush=True)
    from . import imagecache
    imagecache.ensure_images({NGINX: lab.NODES, BUSY: lab.NODES})
    home=lab.output("terminal","bash","-c","echo $HOME")
    chart=home+"/exam/web-chart"
    lab.write_guest("terminal",chart+"/Chart.yaml","apiVersion: v2\nname: practice-web\nversion: 0.1.0\n")
    lab.write_guest("terminal",chart+"/values.yaml","replicaCount: 1\n")
    manifest=deploy("placeholder","portal")
    manifest["metadata"].pop("namespace")
    raw=__import__("yaml").safe_dump(manifest).replace("name: portal","name: {{ .Release.Name }}",1).replace("replicas: 1","replicas: {{ .Values.replicaCount }}",1)
    lab.write_guest("terminal",chart+"/templates/deployment.yaml",raw)
    for t in tasks:
        if t.manifests:
            lab.apply(t.context[-1],*t.manifests)
    # Settle healthy prerequisites before timer starts, without waiting for intentional faults.
    for t in tasks:
        for m in t.manifests:
            if m["kind"]=="Deployment" and t.id not in ("Q14","Q16"):
                lab.kubectl(t.context[-1],"-n",m["metadata"]["namespace"],"rollout","status","deploy/"+m["metadata"]["name"],"--timeout=180s",timeout=200)
    if fault=="masked":
        lab.guest("b-worker","sudo","systemctl","disable","--now","kubelet")
        lab.guest("b-worker","sudo","systemctl","mask","kubelet")
    elif fault=="disabled":
        lab.guest("b-worker","sudo","systemctl","disable","--now","kubelet")
    else:
        lab.guest("b-worker","sudo","bash","-c","mkdir -p /etc/systemd/system/kubelet.service.d; printf '[Service]\\nExecStart=\\nExecStart=/usr/bin/kubelet --invalid-exam-flag\\n' >/etc/systemd/system/kubelet.service.d/99-exam.conf; systemctl daemon-reload; systemctl restart kubelet || true")
    # Node controller needs a short period to mark the stopped kubelet NotReady.
    import time
    for _ in range(35):
        node=lab.get("b","get","node","b-worker")
        if not any(c.get("type")=="Ready" and c.get("status")=="True" for c in node["status"]["conditions"]):
            break
        time.sleep(3)
    else:
        raise RuntimeError("Injected kubelet fault did not make b-worker NotReady.")
    # The one worker in B is deliberately broken, so its CoreDNS pods may be unavailable.
    return tasks

def grade_task(task):
    r=Reader(task.context); results=[]
    for check in task.checks:
        try:
            passed=bool(check.test(r))
            results.append({"description":check.description,"possible":check.points,"earned":check.points if passed else 0,"error":None})
        except subprocess.CalledProcessError as e:
            msg=" ".join(x.strip() for x in (e.stderr,e.stdout) if x and x.strip()) or str(e)
            # Expected missing things are failed checks, not infrastructure outages.
            low=msg.lower()
            missing=any(s in low for s in ("not found","notfound","no such file","doesn't have a resource type","does not exist","container not found","not running","command terminated with exit code","inactive","disabled","masked","activating"))
            results.append({"description":check.description,"possible":check.points,"earned":0,"error":None if missing else msg[:400]})
        except Exception as e:
            results.append({"description":check.description,"possible":check.points,"earned":0,"error":str(e)[:400]})
    return {"id":task.id,"domain":task.domain,"possible":task.points,
            "earned":sum(x["earned"] for x in results),"checks":results}
