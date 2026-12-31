"""v0.4 bank: original discovery and outcome-based exercises.
Version 2 plans remain materialized by bank_v2, unchanged.
"""
from __future__ import annotations
import copy, json, random, re, time, subprocess, shlex
from collections import Counter
from . import lab, bank_v2 as b
from .questions import Check, Task, obj, deploy, svc, namespace, NGINX, BUSY

VERSION=3
DOMAINS=b.DOMAINS
QUOTAS=b.QUOTAS
ADV_PREFIX="X"
A,W,N,S,T="architecture","workloads","networking","storage","troubleshooting"
GW="gateway.networking.k8s.io/v1"
def f(kind,name,ns,path,value): return b.fieldcheck(kind,name,ns,path,value)
def result(r,ns,pod,*cmd):
    # Failed candidate probes are ordinary failures; loss of SSH/API is not.
    out=lab.guest(r.cluster+"-cp","sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","--request-timeout=10s","-n",ns,"exec",pod,"--",*cmd,capture=True,check=False,timeout=20)
    if out.returncode:
        if "command terminated with exit code" in out.stderr or "not found" in out.stderr.lower(): return None
        raise subprocess.CalledProcessError(out.returncode,out.args,output=out.stdout,stderr=out.stderr)
    return out.stdout.strip()
def probe(ns,pod,url,needle=None):
    return lambda r: (x:=result(r,ns,pod,"wget","-T","4","-qO-",url)) is not None and (needle is None or needle in x)
def cmdok(node,*args,contains=None):
    def check(r):
        p=lab.guest(node,*args,capture=True,check=False,timeout=30)
        if p.returncode==255: raise RuntimeError("SSH transport unavailable")
        return p.returncode==0 and (contains is None or contains in p.stdout)
    return check
def admin(*args): return ("sudo","kubectl","--kubeconfig=/etc/kubernetes/admin.conf","--request-timeout=10s",*args)
def k(r,*args): return lab.kubectl(r.cluster,*args)
def textfile(path): return b.read_exam_text(path)
def check_text(path,predicate):
    return lambda r: predicate(textfile(path))
def fields(doc,*paths): return b.check_items(doc,paths)
def deployment_pod(ns,name,command,**spec):
    d=deploy(ns,name,image=BUSY,**spec)
    d["spec"]["template"]["spec"]["containers"][0]["command"]=command
    d["spec"]["template"]["spec"]["containers"][0].pop("ports",None)
    return d
def configmap(ns,name,**data): return b.cm(ns,name,**data)
def path_label(n): return n+".exam.local"
def add_new(seed,bank):
    rng=random.Random(seed ^ 0x434B4134)
    suffix=str(rng.randrange(1000,9999))
    def ns(key): return "advanced-"+key.lower()+"-"+suffix
    def add(key,domain,title,prompt,hint,solution,checks,fixtures=(),*,files=None,actions=(),waits=(),cluster="a",namespaced=True,group="",addon=None,after=None,experimental=False,gateway=False,broken=False,before=None):
        if key in bank or len(checks)<2: raise ValueError(key)
        task=Task(key,domain,"exam-"+cluster,("Namespace: "+ns(key)+"\n" if namespaced else "")+prompt,hint,solution,[Check(1,d,c) for d,c in checks],([namespace(ns(key))] if namespaced else [])+list(fixtures))
        s=b.Scenario(key,title,task,files or {},list(actions),list(waits),group,0,gateway)
        s.addon=addon; s.after=after; s.experimental=experimental or bool(addon); s.broken=broken; s.before=before
        bank[key]=s
    # Architecture: discovery, identity, package workflows and maintenance.
    n=ns("XA01"); group=path_label(n); crd_name="sensors."+group
    crd=obj("CustomResourceDefinition",crd_name,api="apiextensions.k8s.io/v1",spec={"group":group,"scope":"Namespaced","names":{"plural":"sensors","singular":"sensor","kind":"Sensor"},"versions":[{"name":"v1","served":True,"storage":True,"schema":{"openAPIV3Schema":{"type":"object","properties":{"spec":{"type":"object","properties":{"threshold":{"type":"integer","description":"Upper measurement threshold."}}}}}}}]})
    p=n+"/api.txt"; q=n+"/field.txt"
    add("XA01",A,"extension API documentation","An installed extension defines Sensor. Discover its fully qualified resource name and save it alone to ~/exam/"+p+". Save the kubectl explain output for its spec.threshold field to ~/exam/"+q+". Use discovery, not a new CRD.","Use api-resources and explain --api-version.",f"kubectl api-resources --api-group={group}; echo {crd_name} > ~/exam/{p}; kubectl explain sensors.spec.threshold --api-version={group}/v1 > ~/exam/{q}",[("Qualified resource name",check_text(p,lambda x:x.strip()==crd_name)),("Field documentation",check_text(q,lambda x:"threshold" in x.lower() and "integer" in x.lower() and "Upper measurement threshold" in x))],[crd],files={p:"",q:""})
    n=ns("XA02"); sa=obj("ServiceAccount","reader",n); role=obj("Role","inspect",n,"rbac.authorization.k8s.io/v1",rules=[{"apiGroups":["apps"],"resources":["deployments"],"verbs":["get","list"]}]); binding=obj("RoleBinding","inspect",n,"rbac.authorization.k8s.io/v1",roleRef={"apiGroup":"rbac.authorization.k8s.io","kind":"Role","name":"inspect"},subjects=[{"kind":"ServiceAccount","name":"reader","namespace":n}])
    wrong=copy.deepcopy(binding); wrong["subjects"][0]["name"]="other"
    add("XA02",A,"RBAC identity diagnosis","The reader service account cannot inspect deployments although an appropriate Role already exists. Restore exactly get/list access to deployments in this namespace. Do not grant secrets or write access.","Inspect bindings and test impersonation.",b.yaml_solution([binding]),[("Can list deployments",lambda r,n=n:r.can(n,"reader","list","deployments.apps")),("Can get deployments",lambda r,n=n:r.can(n,"reader","get","deployments.apps")),("No changes or secret reads",lambda r,n=n:not r.can(n,"reader","patch","deployments.apps") and not r.can(n,"reader","get","secrets"))],[sa,role,wrong])
    n=ns("XA03"); chart=n+"/chart"; crd_template='{{- if .Values.extension.enabled }}\n'+yaml_dump(obj("CustomResourceDefinition","reports."+path_label(n),api="apiextensions.k8s.io/v1",spec={"group":path_label(n),"scope":"Namespaced","names":{"kind":"Report","plural":"reports","singular":"report"},"versions":[{"name":"v1","served":True,"storage":True,"schema":{"openAPIV3Schema":{"type":"object"}}}]}))+'{{- end }}\n'
    d=deploy(n,"report-preview"); d["metadata"].pop("namespace"); template=yaml_dump(d)
    files={chart+"/Chart.yaml":"apiVersion: v2\nname: report-preview\nversion: 1.0.0\n",chart+"/values.yaml":"extension:\n  enabled: true\n",chart+"/templates/crd.yaml":crd_template,chart+"/templates/deployment.yaml":template,n+"/rendered.yaml":""}
    add("XA03",A,"Helm chart value discovery",f"Inspect local chart ~/exam/{chart}. Render the release report-preview to ~/exam/{n}/rendered.yaml with the optional extension disabled using a chart value. Do not alter the chart source or install the release.","helm show values; helm template --set.",f"helm show values ~/exam/{chart}; helm template report-preview ~/exam/{chart} -n {n} --set extension.enabled=false > ~/exam/{n}/rendered.yaml",[("Deployment rendered",lambda r,n=n:any(x.get("kind")=="Deployment" and x["metadata"]["name"]=="report-preview" for x in b.read_exam_docs(n+"/rendered.yaml"))),("No CRD rendered",lambda r,n=n:bool(ds:=b.read_exam_docs(n+"/rendered.yaml")) and not any(d.get("kind")=="CustomResourceDefinition" for d in ds)),("Chart still enables CRD by default",lambda r,p=chart:b.read_exam_yaml(p+"/values.yaml").get("extension",{}).get("enabled") is True),("No installed release",lambda r,n=n:not b.helm_release(r,n,"report-preview"))],files=files)
    n=ns("XA04"); p=n+"/base"; d=deploy(n); overlay={"apiVersion":"kustomize.config.k8s.io/v1beta1","kind":"Kustomization","resources":["deployment.yaml"],"images":[{"name":NGINX.split(":")[0],"newTag":"1.27-alpine"}],"commonLabels":{"team":"platform"}}
    # initial manifest uses a non-working tag, only source file, never applied.
    bad=copy.deepcopy(d); bad["spec"]["template"]["spec"]["containers"][0]["image"]="nginx:invalid-exam-tag"
    add("XA04",A,"Kustomize immutable base repair",f"The supplied base in ~/exam/{p} contains an unavailable image. Use a Kustomize image override to deploy nginx:1.27-alpine and attach team=platform to the Deployment and its Pods; do not edit deployment.yaml.","Use images and labels in kustomization.yaml.",yaml_dump(overlay)+f"\nkubectl apply -k ~/exam/{p}",[f("deployment","web",n,"spec.template.spec.containers.0.image",NGINX),f("deployment","web",n,"spec.template.metadata.labels.team","platform"),b.ready(n),("Base unchanged",lambda r,p=p:b.read_exam_yaml(p+"/deployment.yaml")["spec"]["template"]["spec"]["containers"][0]["image"]=="nginx:invalid-exam-tag")],files={p+"/deployment.yaml":yaml_dump(bad),p+"/kustomization.yaml":"apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources: [deployment.yaml]\n"})
    n=ns("XA05"); p=n+"/nodes.json"
    add("XA05",A,"node runtime inventory",f"Create ~/exam/{p} containing the full kubectl JSON list of nodes in exam-b. Also create ~/exam/{n}/runtime.txt with one line per node: node name, one space, its reported containerRuntimeVersion. Sort by node name.","Inspect status.nodeInfo and use JSONPath or jq.",f"kubectl --context exam-b get nodes -o json > ~/exam/{p}; jq -r '.items | sort_by(.metadata.name)[] | [.metadata.name,.status.nodeInfo.containerRuntimeVersion] | join(\" \")' ~/exam/{p} > ~/exam/{n}/runtime.txt",[("Both node identities",lambda r,p=p:{x["metadata"]["name"] for x in b.read_exam_json(p).get("items",[])}=={"b-cp","b-worker"}),("Runtime inventory matches cluster",lambda r,n=n:textfile(n+"/runtime.txt").strip()=="\n".join(sorted(x["metadata"]["name"]+" "+x["status"]["nodeInfo"]["containerRuntimeVersion"] for x in lab.get("b","get","nodes")["items"])))],files={p:"{}",n+"/runtime.txt":""},cluster="b",namespaced=False)
    n=ns("XA06")
    add("XA06",A,"persistent kernel network prerequisites","On b-worker configure persistent IPv6 forwarding and bridge netfilter IPv4 processing. Use a dedicated /etc/sysctl.d/97-cka-exercise.conf and apply both settings without rebooting.","Use sysctl and a sysctl.d drop-in.", "ssh b-worker; printf 'net.ipv6.conf.all.forwarding=1\nnet.bridge.bridge-nf-call-iptables=1\n' | sudo tee /etc/sysctl.d/97-cka-exercise.conf; sudo sysctl -p /etc/sysctl.d/97-cka-exercise.conf",[("IPv6 forwarding enabled",cmdok("b-worker","sysctl","-n","net.ipv6.conf.all.forwarding",contains="1")),("Bridge IPv4 filtering enabled",cmdok("b-worker","sysctl","-n","net.bridge.bridge-nf-call-iptables",contains="1")),("Persistent both settings",lambda r:all(re.search(r"(?m)^\s*"+re.escape(key)+r"\s*=\s*1\s*$",lab.output("b-worker","sudo","cat","/etc/sysctl.d/97-cka-exercise.conf")) for key in ("net.ipv6.conf.all.forwarding","net.bridge.bridge-nf-call-iptables")))],cluster="b",namespaced=False,group="b-node",actions=[("b-worker",("sudo","modprobe","br_netfilter"))])
    n=ns("XA07"); d=deploy(n,"drain-target")
    add("XA07",A,"safe worker evacuation",f"Prepare b-worker for maintenance. Evacuate the drain-target Deployment Pod using the eviction API, leave the node cordoned, and preserve the Deployment object and its desired replica count. Do not remove control plane taints.","Inspect kubectl drain flags for DaemonSets and emptyDir.", "kubectl --context exam-b drain b-worker --ignore-daemonsets --delete-emptydir-data; do not delete the Deployment.",[f("node","b-worker",None,"spec.unschedulable",True),f("deployment","drain-target",n,"spec.replicas",1),("No drain-target Pod assigned to worker",lambda r,n=n:not any(x.get("spec",{}).get("nodeName")=="b-worker" for x in lab.get("b","get","pods","-n",n,"-l","app=drain-target")["items"]))],[d],cluster="b",group="b-exclusive",experimental=True)
    n=ns("XA08"); p=n+"/certs.txt"
    add("XA08",A,"certificate lifecycle audit",f"On b-cp run the kubeadm certificate expiration audit. Save the complete output to ~/exam/{p}. Also record the serial number of the API server certificate in ~/exam/{n}/serial.txt. Do not renew or replace certificates.","SSH b-cp and use kubeadm certs check-expiration and openssl x509.",f"ssh b-cp sudo kubeadm certs check-expiration > ~/exam/{p}; ssh b-cp sudo openssl x509 -in /etc/kubernetes/pki/apiserver.crt -noout -serial > ~/exam/{n}/serial.txt",[("Audit of serving certificate and etcd",check_text(p,lambda x:"apiserver" in x and "etcd-server" in x and "EXPIRES" in x)),("Actual serving certificate serial",lambda r,n=n:textfile(n+"/serial.txt").strip()==lab.output("b-cp","sudo","openssl","x509","-in","/etc/kubernetes/pki/apiserver.crt","-noout","-serial"))],files={p:"",n+"/serial.txt":""},cluster="b",namespaced=False)
    n=ns("XA09"); p=n+"/runtime.txt"
    add("XA09",A,"CRI sandbox investigation",f"Identify the configured pause image and runtime endpoint on b-worker using crictl info. Save the full command output as ~/exam/{p}; write the exact runtime name reported by the node to ~/exam/{n}/engine.txt.","Inspect CRI info and node status.",f"ssh b-worker sudo crictl --runtime-endpoint=unix:///run/containerd/containerd.sock info > ~/exam/{p}; kubectl --context exam-b get node b-worker -o jsonpath='{{.status.nodeInfo.containerRuntimeVersion}}' > ~/exam/{n}/engine.txt",[("CRI configuration captured",lambda r,p=p:bool(b.read_exam_json(p).get("config")) and bool(b.read_exam_json(p).get("status"))),("Runtime identification",lambda r,n=n:textfile(n+"/engine.txt").strip()==lab.get("b","get","node","b-worker")["status"]["nodeInfo"]["containerRuntimeVersion"])],files={p:"{}",n+"/engine.txt":""},cluster="b",namespaced=False)
    n=ns("XA10"); p=n+"/bootstrap-token.txt"; desc=n
    add("XA10",A,"bootstrap credential handoff",f"Create a kubeadm bootstrap token on b-cp valid for 90 minutes, description {desc}. Save the complete kubeadm join command with CA hash to ~/exam/{p}; do not actually join a node.","kubeadm token create --print-join-command --ttl.",f"ssh b-cp sudo kubeadm token create --ttl 90m --description {desc} --print-join-command > ~/exam/{p}",[("Described token and standard usages",lambda r,n=n:any(b.token_usage(t) for t in b.bootstrap_tokens(r,n))),("Join command includes real token",lambda r,n=n,p=p:any(t.get("token-id","")+"."+t.get("token-secret","") in textfile(p) and "--discovery-token-ca-cert-hash sha256:" in textfile(p) and textfile(p).startswith("kubeadm join ") for t in b.bootstrap_tokens(r,n))),("90-minute validity",lambda r,n=n:any(token_duration(t,5400) for t in b.bootstrap_tokens(r,n)))],files={p:""},cluster="b",namespaced=False)
    n=ns("XA11"); p=n+"/issuer.yaml"
    issuer=obj("Issuer","local-ca",n,"cert-manager.io/v1",spec={"selfSigned":{}})
    cert=obj("Certificate","internal",n,"cert-manager.io/v1",spec={"secretName":"internal-tls","dnsNames":[path_label(n)],"issuerRef":{"name":"local-ca","kind":"Issuer"}})
    add("XA11",A,"operator-backed certificate issuance",f"cert-manager is installed. Discover its namespaced issuance API. Use a self-signed Issuer local-ca and Certificate internal for {path_label(n)}, storing the result in internal-tls. The certificate must actually become Ready.","kubectl api-resources; kubectl explain certificate.spec.",b.yaml_solution([issuer,cert]),[f("issuer","local-ca",n,"spec.selfSigned",{}),f("certificate","internal",n,"spec.dnsNames",[path_label(n)]),f("certificate","internal",n,"spec.issuerRef.name","local-ca"),("Issued certificate Ready",lambda r,n=n:b.condition(r,"certificate","internal",n,"Ready")),("TLS Secret populated",lambda r,n=n:bool(r.resource("secret","internal-tls",n).get("data",{}).get("tls.crt")))],addon="cert-manager")
    # Workloads.
    n=ns("XW01"); d=deployment_pod(n,"writer",["sh","-c","while true; do echo event-logged >> /logs/events; sleep 2; done"],volumes=[{"name":"logs","emptyDir":{}}])
    d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]=[{"name":"logs","mountPath":"/logs"}]
    side={"name":"collector","image":BUSY,"command":["sh","-c","tail -n +1 -f /logs/events"],"volumeMounts":[{"name":"logs","mountPath":"/logs"}]}
    add("XW01",W,"functional logging sidecar","The existing writer Deployment writes events to its shared log directory. Add a long-running container collector using busybox:1.36 that streams the existing log file to stdout. Preserve the writer and volume.","Inspect the existing Pod template; mount the same volume and tail its file.",f"Add container:\n{yaml_dump(side)}\nWatch kubectl logs deploy/writer -c collector.",[("Collector shares log volume",f("deployment","writer",n,"spec.template.spec.containers",[{"name":"collector","image":BUSY,"volumeMounts":[{"name":"logs","mountPath":"/logs"}]}])[1]),("Deployment available",b.ready(n,"writer")[1]),("Actual collector logs",lambda r,n=n:"event-logged" in k(r,"-n",n,"logs","deploy/writer","-c","collector"))],[d])
    n=ns("XW02"); d=deploy(n,"frontend",replicas=3); percent=rng.choice([15,20,25])
    add("XW02",W,"calculate deployment resource budget",f"Inspect a-worker allocatable resources. Reserve {percent}% of allocatable CPU and 12% of allocatable memory for the three frontend replicas, divided equally. Round each Pod CPU request down to a multiple of 10m, memory request down to a multiple of 16Mi. Set limits to twice each request. Keep three replicas available.","kubectl get node a-worker -o json; look at status.allocatable. Convert units before applying percentages.",f"Get allocatable CPU and memory. CPU per Pod = floor(millicores * {percent}/100 / 3 / 10)*10m; memory per Pod = floor(MiB * 0.12 / 3 / 16)*16Mi. Use kubectl set resources with those requests and twice those limits.",[("Correct CPU and memory requests",lambda r,n=n,p=percent:resource_budget_ok(r,n,p,False)),("Correct CPU and memory limits",lambda r,n=n,p=percent:resource_budget_ok(r,n,p,True)),b.ready(n,"frontend",3)],[d])
    n=ns("XW03"); name=n+"-existing"; target=n+"-critical"; v=rng.randrange(701,900)
    pc=obj("PriorityClass",name,api="scheduling.k8s.io/v1",value=v,globalDefault=False)
    d=deploy(n,"critical")
    add("XW03",W,"relative scheduling priority",f"Discover PriorityClass {name}. Create {target} with priority one less than that class; make it non-default and non-preempting. Update deployment critical to use it and keep it available.","kubectl get priorityclass; inspect value; patch pod template.",f"kubectl create priorityclass {target} --value={v-1} --preemption-policy=Never; kubectl -n {n} patch deploy critical -p '{{\"spec\":{{\"template\":{{\"spec\":{{\"priorityClassName\":\"{target}\"}}}}}}}}'",[f("priorityclass",target,None,"value",v-1),f("priorityclass",target,None,"preemptionPolicy","Never"),f("deployment","critical",n,"spec.template.spec.priorityClassName",target),b.ready(n,"critical")],[pc,d])
    n=ns("XW04"); d=deploy(n,"api"); delay=rng.choice([30,45,60]); h=obj("HorizontalPodAutoscaler","api",n,"autoscaling/v2",spec={"scaleTargetRef":{"apiVersion":"apps/v1","kind":"Deployment","name":"api"},"minReplicas":1,"maxReplicas":4,"metrics":[{"type":"Resource","resource":{"name":"cpu","target":{"type":"Utilization","averageUtilization":65}}}],"behavior":{"scaleDown":{"stabilizationWindowSeconds":delay}}})
    add("XW04",W,"autoscaler behavior and live metrics",f"Autoscale api from 1 to 4 replicas on 65% CPU utilization. Configure scale-down stabilization at {delay} seconds. Ensure the HPA can obtain real CPU metrics.","Use autoscaling/v2 behavior; check HPA conditions.",b.yaml_solution([h]),[f("hpa","api",n,"spec.scaleTargetRef",h["spec"]["scaleTargetRef"]),f("hpa","api",n,"spec.metrics",h["spec"]["metrics"]),f("hpa","api",n,"spec.behavior.scaleDown.stabilizationWindowSeconds",delay),("Correct bounds",lambda r,n=n:r.spec("hpa","api",n).get("minReplicas")==1 and r.spec("hpa","api",n).get("maxReplicas")==4),("Metrics active",lambda r,n=n:b.condition(r,"hpa","api",n,"ScalingActive"))],[d],addon="metrics")
    n=ns("XW05"); d=deploy(n,"api",replicas=2); d["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]={"cpu":"100m","memory":"64Mi"}
    add("XW05",W,"targeted resource patch preservation","Increase the api web container CPU limit to 300m and memory limit to 128Mi without altering requests, image or replica count. Practice a targeted kubectl patch rather than replacing the manifest.","Inspect current resources, use a strategic merge patch.",f"kubectl -n {n} patch deployment api -p '{{\"spec\":{{\"template\":{{\"spec\":{{\"containers\":[{{\"name\":\"web\",\"resources\":{{\"limits\":{{\"cpu\":\"300m\",\"memory\":\"128Mi\"}}}}}}]}}}}}}}}'",[f("deployment","api",n,"spec.template.spec.containers.0.resources.limits",{"cpu":"300m","memory":"128Mi"}),f("deployment","api",n,"spec.template.spec.containers.0.resources.requests",{"cpu":"50m","memory":"32Mi"}),f("deployment","api",n,"spec.template.spec.containers.0.image",NGINX),b.ready(n,"api",2)],[d])
    n=ns("XW06"); d=deployment_pod(n,"queue",["sleep","3600"])
    add("XW06",W,"live resource usage report",f"Save the complete kubectl top pod report for the queue workload in this namespace, including its container usage, to ~/exam/{n}/usage.txt. Keep queue running.","kubectl top pod --containers; redirect output.",f"kubectl -n {n} top pod --containers > ~/exam/{n}/usage.txt",[("Real workload/container named in report",lambda r,n=n:any(x["metadata"]["name"] in textfile(n+"/usage.txt") for x in lab.get("a","get","pods","-n",n,"-l","app=queue")["items"]) and "web" in textfile(n+"/usage.txt")),("CPU and memory usage recorded",check_text(n+"/usage.txt",lambda s:bool(re.search(r"\b\d+m\s+\d+Mi\b",s)))),b.ready(n,"queue")],[d],files={n+"/usage.txt":""},addon="metrics")
    # Networking, with real HTTP probes wherever possible.
    n=ns("XN01"); other=n+"-peer"; d=deploy(n); good=obj("NetworkPolicy","access",n,"networking.k8s.io/v1",spec={"podSelector":{"matchLabels":{"app":"web"}},"policyTypes":["Ingress"],"ingress":[{"from":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":other}},"podSelector":{"matchLabels":{"role":"approved"}}}],"ports":[{"protocol":"TCP","port":80}]}]})
    approved=b.pod(other,"approved"); approved["metadata"]["labels"]={"role":"approved"}; denied=b.pod(other,"denied"); denied["metadata"]["labels"]={"role":"denied"}
    bad=copy.deepcopy(good); bad["spec"]["ingress"][0]["from"]=[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":other}}}]
    files={n+"/policy-wide.yaml":yaml_dump(bad),n+"/policy-narrow.yaml":yaml_dump(good)}
    add("XN01",N,"select and verify least-privilege policy",f"Examine the two policies in ~/exam/{n}. Apply the one letting only role=approved Pods in {other} reach web on TCP 80. The denied Pod must not connect. Preserve DNS and egress.","Compare AND versus OR and namespace-only selectors.",f"kubectl apply -f ~/exam/{n}/policy-narrow.yaml",[("Exact ingress rule",lambda r,n=n,e=good["spec"]:b.strict_rules(r.spec("networkpolicy","access",n),e)),("Approved client can connect",probe(other,"approved",f"http://web.{n}.svc.cluster.local","Welcome to nginx")),("Unapproved client denied",lambda r,o=other,n=n:b.condition(r,"pod","denied",o,"Ready") and result(r,o,"denied","wget","-T","4","-qO-",f"http://web.{n}.svc.cluster.local") is None)],[namespace(other),d,svc(n),approved,denied],files=files,waits=[("-n",other,"wait","--for=condition=Ready","pod/approved","pod/denied","--timeout=90s")])
    n=ns("XN02"); d=deploy(n); d["spec"]["template"]["spec"]["containers"][0]["ports"][0]["name"]="http"; s=svc(n,"edge",port=8080,type="NodePort"); s["spec"]["ports"]=[{"name":"http","port":8080,"targetPort":"http","nodePort":rng.randrange(31000,31100)}]
    port=s["spec"]["ports"][0]["nodePort"]
    add("XN02",N,"NodePort end-to-end exposure",f"Expose the supplied web Deployment using service edge as NodePort {port}, service port 8080. Discover the named container port and use it as targetPort. A request from the exam terminal to the worker IP must succeed.","Inspect Deployment ports and kubectl get nodes -o wide.",b.yaml_solution([s]),[f("service","edge",n,"spec.type","NodePort"),f("service","edge",n,"spec.ports",s["spec"]["ports"]),("Ready endpoints",lambda r,n=n:r.endpoints(n,"edge")),("NodePort HTTP response from terminal",lambda r,p=port:cmdok("terminal","curl","-fsS","--max-time","6","http://"+node_ip()+":"+str(p),contains="Welcome to nginx")(r))],[d])
    n=ns("XN03"); d=deploy(n); host=path_label(n); ing=obj("Ingress","portal",n,"networking.k8s.io/v1",spec={"ingressClassName":"traefik","rules":[{"host":host,"http":{"paths":[{"path":"/","pathType":"Prefix","backend":{"service":{"name":"web","port":{"number":80}}}}]}}]})
    add("XN03",N,"functional Ingress routing",f"Expose existing web Service using Ingress portal, hostname {host}, path /, using the installed Traefik class. Confirm HTTP traffic reaches web.","Inspect ingress class and service.",b.yaml_solution([ing]),[f("ingress","portal",n,"spec.ingressClassName","traefik"),f("ingress","portal",n,"spec.rules",ing["spec"]["rules"]),("Real HTTP ingress",lambda r,h=host:ingress_http(h))],[d,svc(n)],addon="traefik")
    n=ns("XN04"); d=deploy(n); host=path_label(n); route=obj("HTTPRoute","portal",n,GW,spec={"parentRefs":[{"name":"cka-gateway","namespace":"cka-traefik","sectionName":"web"}],"hostnames":[host],"rules":[{"matches":[{"path":{"type":"PathPrefix","value":"/"}}],"backendRefs":[{"name":"web","port":80}]}]})
    add("XN04",N,"functional Gateway HTTPRoute",f"An existing Gateway cka-gateway in cka-traefik accepts routes from this namespace. Attach HTTPRoute portal to listener web for {host}, forwarding / to web:80. Traffic must work.","Inspect gateway listeners and allowedRoutes.",b.yaml_solution([route]),[f("httproute","portal",n,"spec.parentRefs",route["spec"]["parentRefs"]),f("httproute","portal",n,"spec.rules",route["spec"]["rules"]),("Route accepted and references resolved",lambda r,n=n:route_ok(r,n,"portal")),("Real gateway HTTP response",lambda r,h=host:ingress_http(h))],[d,svc(n)],addon="traefik")
    n=ns("XN05"); d=deploy(n); host=path_label(n); ing=obj("Ingress","old",n,"networking.k8s.io/v1",spec={"ingressClassName":"traefik","rules":[{"host":"old-"+host,"http":{"paths":[{"path":"/","pathType":"Prefix","backend":{"service":{"name":"web","port":{"number":80}}}}]}}]}); route=obj("HTTPRoute","migrated",n,GW,spec={"parentRefs":[{"name":"cka-gateway","namespace":"cka-traefik","sectionName":"web"}],"hostnames":[host],"rules":[{"matches":[{"path":{"type":"PathPrefix","value":"/"}}],"backendRefs":[{"name":"web","port":80}]}]})
    add("XN05",N,"migrate existing Ingress to Gateway","Inspect the old Ingress and migrate its backend and path to HTTPRoute migrated using the existing cka-gateway/web listener in cka-traefik. Use hostname "+host+". Remove the old Ingress only after the new route works.", "Use kubectl get ingress old -o yaml and preserve the service and path.",b.yaml_solution([route])+f"\nkubectl -n {n} delete ingress old",[f("httproute","migrated",n,"spec.rules",route["spec"]["rules"]),("Route accepted",lambda r,n=n:route_ok(r,n,"migrated")),("Old Ingress removed",lambda r,n=n:not r.resource("ingress","old",n)),("New HTTP routing works",lambda r,h=host:ingress_http(h))],[d,svc(n),ing],addon="traefik")
    n=ns("XN06")
    cfg=obj("ConfigMap","tls-conf",n,data={"default.conf":"server { listen 443 ssl; ssl_certificate /tls/tls.crt; ssl_certificate_key /tls/tls.key; ssl_protocols TLSv1.2 TLSv1.3; location / { return 200 'exam secure'; } }"})
    d=deploy(n,"secure"); c=d["spec"]["template"]["spec"]["containers"][0]; c["ports"]=[{"containerPort":443}]; c["volumeMounts"]=[{"name":"config","mountPath":"/etc/nginx/conf.d","readOnly":True},{"name":"tls","mountPath":"/tls","readOnly":True}]
    d["spec"]["template"]["spec"]["volumes"]=[{"name":"config","configMap":{"name":"tls-conf"}},{"name":"tls","secret":{"secretName":"server-tls"}}]
    service=obj("Service","secure",n,spec={"selector":{"app":"secure"},"ports":[{"port":443,"targetPort":443}]})
    add("XN06",N,"functional TLS protocol change","The secure application currently accepts TLS 1.2 and 1.3. Update its existing ConfigMap to allow only TLS 1.3. Preserve the existing certificate, Secret and service. Verify old clients fail while TLS 1.3 clients can still receive the response.", "Inspect nginx server configuration and mounted volumes. Restart the Deployment after editing the ConfigMap.", f"kubectl -n {n} edit configmap tls-conf # use ssl_protocols TLSv1.3;\n kubectl -n {n} rollout restart deploy/secure; kubectl -n {n} rollout status deploy/secure", [("ConfigMap restricts protocol",lambda r,n=n:bool(re.search(r"ssl_protocols\s+TLSv1\.3\s*;",r.resource("cm","tls-conf",n).get("data",{}).get("default.conf","")))),b.ready(n,"secure"),("TLS 1.3 works",lambda r,n=n:tls_probe(r,n,"1.3")),("TLS 1.2 rejected while TLS 1.3 works",lambda r,n=n:tls_probe(r,n,"1.3") and not tls_probe(r,n,"1.2"))],[cfg,d,service],before=lambda n=n:make_tls(n),experimental=True)
    # Storage: persistent data, live provisioner, and reclaim lifecycles.
    n=ns("XS01"); marker="retained-"+suffix; pv=b.obj("PersistentVolume",n, spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"persistentVolumeReclaimPolicy":"Retain","storageClassName":"","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"},"nodeAffinity":{"required":{"nodeSelectorTerms":[{"matchExpressions":[{"key":"kubernetes.io/hostname","operator":"In","values":["a-worker"]}]}]}}})
    pvc=obj("PersistentVolumeClaim","recovered",n,spec={"storageClassName":"","volumeName":n,"accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"1Gi"}}})
    d=deployment_pod(n,"reader",["sleep","3600"],volumes=[{"name":"data","persistentVolumeClaim":{"claimName":"recovered"}}]); d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data"}]
    add("XS01",S,"recover retained application data",f"An application was deleted but its PV {n} contains an existing marker file status. Create claim recovered and restore the supplied reader Deployment manifest with that claim mounted at /data. Do not recreate the PV or alter the marker.","Inspect the existing PV and update the Deployment volume.",b.yaml_solution([pvc,d]),[f("pvc","recovered",n,"spec.volumeName",n),("Bound to retained volume",lambda r,n=n:b.phase(r,"pvc","recovered",n,"Bound")),b.ready(n,"reader"),("Existing data preserved",lambda r,n=n,m=marker:k(r,"-n",n,"exec","deploy/reader","--","cat","/data/status")==m)],[pv],files={n+"/reader.yaml":yaml_dump(deployment_pod(n,"reader",["sleep","3600"]))},actions=[("a-worker",("sudo","bash","-c","mkdir -p /var/lib/cka/"+n+"; printf '%s\\n' "+shlex.quote(marker)+" > /var/lib/cka/"+n+"/status"))])
    n=ns("XS02"); sc=obj("StorageClass",n,api="storage.k8s.io/v1",provisioner="rancher.io/local-path",volumeBindingMode="WaitForFirstConsumer",reclaimPolicy="Retain")
    pvc=obj("PersistentVolumeClaim","data",n,spec={"storageClassName":n,"accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"256Mi"}}})
    p=b.pod(n,"consumer"); p["spec"]["volumes"]=[{"name":"data","persistentVolumeClaim":{"claimName":"data"}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data"}]
    add("XS02",S,"dynamic provisioning with delayed binding",f"Create StorageClass {n} using the installed local-path provisioner, WaitForFirstConsumer and Retain. Create 256Mi RWO claim data and consumer Pod mounting it at /data. Verify that the provisioner creates a PV.", "Inspect existing StorageClasses, use explicit storageClassName.",b.yaml_solution([sc,pvc,p]),[f("storageclass",n,None,"provisioner","rancher.io/local-path"),f("storageclass",n,None,"volumeBindingMode","WaitForFirstConsumer"),f("storageclass",n,None,"reclaimPolicy","Retain"),("Dynamically bound",lambda r,n=n:dynamic_bound(r,n,"data",n)),b.running(n,"consumer")],addon="storage")
    n=ns("XS03"); sc=obj("StorageClass",n,api="storage.k8s.io/v1",provisioner="rancher.io/local-path",volumeBindingMode="WaitForFirstConsumer",reclaimPolicy="Delete")
    pvc=obj("PersistentVolumeClaim","data",n,spec={"accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"128Mi"}}}); p=b.pod(n,"consumer"); p["spec"]["volumes"]=[{"name":"data","persistentVolumeClaim":{"claimName":"data"}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data"}]
    add("XS03",S,"default StorageClass workflow",f"Switch the cluster's only default StorageClass to supplied class {n}. Create PVC data without specifying storageClassName and a consumer Pod that mounts it. Do not change other StorageClass definitions except default annotations.","Inspect annotations and patch the existing default.",f"kubectl annotate sc local-path storageclass.kubernetes.io/is-default-class=false --overwrite; kubectl annotate sc {n} storageclass.kubernetes.io/is-default-class=true --overwrite\n"+b.yaml_solution([pvc,p]),[("Only new class default",lambda r,n=n:[x["metadata"]["name"] for x in lab.get("a","get","sc")["items"] if x["metadata"].get("annotations",{}).get("storageclass.kubernetes.io/is-default-class")=="true"]==[n]),f("pvc","data",n,"spec.storageClassName",n),("Dynamic PV bound",lambda r,n=n:dynamic_bound(r,n,"data",n)),b.running(n,"consumer")],[sc],addon="storage",group="storage-default")
    n=ns("XS04"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"persistentVolumeReclaimPolicy":"Retain","storageClassName":"","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"},"claimRef":{"namespace":n,"name":"old","uid":"00000000-0000-0000-0000-000000000001"}})
    pvc=obj("PersistentVolumeClaim","new",n,spec={"volumeName":n,"storageClassName":"","accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"1Gi"}}})
    add("XS04",S,"clear stale retained claim reference",f"Retained PV {n} references a deleted claim. Make it available to new claim new without deleting or recreating the PV. Preserve capacity and Retain policy.","Inspect claimRef; remove stale binding, then create and bind new claim.",f"kubectl patch pv {n} --type=json -p='[{{\"op\":\"remove\",\"path\":\"/spec/claimRef\"}}]'\n"+b.yaml_solution([pvc]),[f("pv",n,None,"spec.persistentVolumeReclaimPolicy","Retain"),f("pv",n,None,"spec.claimRef.name","new"),("PVC actually bound",lambda r,n=n:b.phase(r,"pvc","new",n,"Bound")),f("pv",n,None,"spec.capacity.storage","1Gi")],[pv])
    n=ns("XS05"); pv=obj("PersistentVolume",n,spec={"capacity":{"storage":"1Gi"},"accessModes":["ReadWriteOnce"],"persistentVolumeReclaimPolicy":"Retain","storageClassName":"","hostPath":{"path":"/var/lib/cka/"+n,"type":"DirectoryOrCreate"},"nodeAffinity":{"required":{"nodeSelectorTerms":[{"matchExpressions":[{"key":"kubernetes.io/hostname","operator":"In","values":["a-worker"]}]}]}}})
    pvc=obj("PersistentVolumeClaim","data",n,spec={"volumeName":n,"storageClassName":"","accessModes":["ReadWriteOnce"],"resources":{"requests":{"storage":"1Gi"}}})
    d=deployment_pod(n,"writer",["sh","-c","test -f /data/value || echo persistent > /data/value; sleep 3600"],volumes=[{"name":"data","persistentVolumeClaim":{"claimName":"data"}}]); d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data"}]
    p=b.pod(n,"reader"); p["spec"]["volumes"]=[{"name":"data","persistentVolumeClaim":{"claimName":"data","readOnly":True}}]; p["spec"]["containers"][0]["volumeMounts"]=[{"name":"data","mountPath":"/data","readOnly":True}]
    add("XS05",S,"shared persistent read-only consumer","Existing writer stores persistent data. Create a second running Pod reader, mounting the same claim read-only at /data, and demonstrate stored content remains available. Preserve writer.", "Inspect writer volumes and access mode; reuse the PVC.",b.yaml_solution([p]),[f("pod","reader",n,"spec.volumes",p["spec"]["volumes"]),f("pod","reader",n,"spec.containers.0.volumeMounts",p["spec"]["containers"][0]["volumeMounts"]),b.running(n,"reader"),("Reader sees persistent data",lambda r,n=n:result(r,n,"reader","cat","/data/value")=="persistent"),b.ready(n,"writer")],[pv,pvc,d])
    # Seven troubleshooting scenarios; destructive component failures are full-profile only.
    for key,component,wrong,description in [
        ("XT01","kube-apiserver",("--etcd-servers=","--etcd-servers=https://127.0.0.1:2380"),"After a maintenance window, the exam-b API is unreachable. Restore the API while preserving etcd data."),
        ("XT02","kube-apiserver",("--tls-cert-file=","--tls-cert-file=/etc/kubernetes/pki/nonexistent-cka.crt"),"The exam-b API stopped responding after certificate maintenance. Restore normal API TLS service without replacing certificates."),
        ("XT03","etcd",("--listen-client-urls=","--listen-client-urls=https://127.0.0.1:12379"),"The exam-b control plane is failing after a datastore configuration change. Diagnose the stack and restore normal cluster access without resetting etcd."),
        ("XT04","kube-scheduler",("--kubeconfig=","--kubeconfig=/etc/kubernetes/nonexistent-cka.conf"),"The exam-b API responds but newly created workloads cannot be scheduled. Restore the scheduler without bypassing scheduling."),
    ]:
        n=ns(key)
        add(key,T,"control-plane recovery: "+key,description+" Use SSH alias b-cp. Do not modify other clusters.","Inspect journalctl, crictl ps -a, static Pod manifests and logs.",f"On b-cp inspect /etc/kubernetes/manifests/{component}.yaml and correct the broken {wrong[0][:-1]} setting using the known kubeadm configuration and files. Verify the static Pod and /readyz.",[("Corrected static manifest",lambda r,c=component,w=wrong:manifest_fixed(c,w)),("Component running",lambda r,c=component:component_running(c)),("API health restored",lambda r:api_ready()),("Both exam-b nodes Ready",lambda r:both_ready())],cluster="b",namespaced=False,group="b-exclusive",experimental=True,after=lambda c=component,w=wrong:inject_static(c,w))
    n=ns("XT05"); p=b.pod(n,"network-test",nodeSelector={"kubernetes.io/hostname":"b-worker"})
    add("XT05",T,"worker CNI configuration recovery","New workloads assigned to b-worker cannot obtain working network sandboxes. Repair its CNI configuration and make network-test run normally. Preserve the installed Calico networking and cluster.", "Inspect Pod events, containerd logs and /etc/cni/net.d; look for the saved CNI config in /var/tmp.", "On b-worker restore /var/tmp/cka-calico.conflist to /etc/cni/net.d/10-calico.conflist; verify kubelet and network-test Pod.",[("Calico network configuration restored",cmdok("b-worker","sudo","test","-s","/etc/cni/net.d/10-calico.conflist")),("Worker Ready",lambda r:b.condition(r,"node","b-worker",None,"Ready")),b.running(n,"network-test"),("DNS works from recovered Pod",lambda r,n=n:result(r,n,"network-test","nslookup","kubernetes.default.svc.cluster.local") is not None)],[],cluster="b",group="b-exclusive",experimental=True,after=lambda n=n,p=p:inject_cni(n,p))
    n=ns("XT06"); d=deploy(n); client=b.pod(n,"client"); s=svc(n)
    add("XT06",T,"CoreDNS service discovery failure",f"Pods in exam-b cannot resolve web.{n}.svc.cluster.local. Restore cluster DNS without bypassing DNS using hard-coded IP addresses or modifying the application.", "Check kube-system CoreDNS deployment and Corefile.", "Inspect kube-system coredns ConfigMap: correct the kubernetes plugin domain to cluster.local, retain the other directives, then restart CoreDNS if needed.",[("CoreDNS configured for cluster.local",lambda r:"kubernetes cluster.local" in r.resource("cm","coredns","kube-system").get("data",{}).get("Corefile","")),("DNS name resolves",lambda r,n=n:result(r,n,"client","nslookup",f"web.{n}.svc.cluster.local") is not None),("Application reached via DNS",probe(n,"client",f"http://web.{n}.svc.cluster.local","Welcome to nginx"))],[d,client,s],waits=[("-n",n,"wait","--for=condition=Ready","pod/client","--timeout=90s")],experimental=True,group="b-exclusive",cluster="b",after=lambda n=n:inject_coredns(n))
    n=ns("XT07"); d=deploy(n); client=b.pod(n,"client"); s=svc(n)
    config=obj("ConfigMap","nginx-conf",n,data={"default.conf":"server { listen 80; location / { return 200 'recovered'; } }"})
    d["spec"]["template"]["spec"]["volumes"]=[{"name":"conf","configMap":{"name":"nginx-conf"}}]; d["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]=[{"name":"conf","mountPath":"/etc/nginx/conf.d"}]
    bad=copy.deepcopy(config); bad["data"]["default.conf"]="server { listen bad-port; }"
    add("XT07",T,"application configuration causes crash loop","The web Deployment stopped serving traffic after its nginx configuration changed. Correct the existing ConfigMap so nginx serves HTTP 80 with response body recovered. Preserve the volume mount and deployment.", "Inspect logs and mounted ConfigMap, correct the nginx config, and restart rollout if needed.", b.yaml_solution([config])+f"\nkubectl -n {n} rollout restart deploy/web",[("Deployment healthy",b.ready(n)[1]),("Configuration mounted",f("deployment","web",n,"spec.template.spec.volumes",[{"name":"conf","configMap":{"name":"nginx-conf"}}])[1]),("Real HTTP recovery",probe(n,"client","http://web","recovered"))],[bad,d,client,s],waits=[("-n",n,"wait","--for=condition=Ready","pod/client","--timeout=90s")],broken=True)
    return bank

def yaml_dump(d):
    import yaml
    return yaml.safe_dump(d,sort_keys=False)
def token_duration(t,seconds):
    from datetime import datetime,timezone
    try:
        start=datetime.fromisoformat(t["created"].replace("Z","+00:00"))
        end=datetime.fromisoformat(t["expiration"].replace("Z","+00:00"))
        return abs((end-start).total_seconds()-seconds)<=30 and end>datetime.now(timezone.utc)
    except (KeyError,ValueError): return False
def quantity(value,kind):
    from decimal import Decimal
    match=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([a-zA-Z]*)",str(value))
    if not match: raise ValueError(value)
    num=Decimal(match[1]); unit=match[2]
    if kind=="cpu": return num*{"":1000,"m":1,"u":Decimal("0.001"),"n":Decimal("0.000001")}[unit]
    return num*{"":1,"Ki":1024,"Mi":1024**2,"Gi":1024**3,"Ti":1024**4,"k":1000,"M":1000**2,"G":1000**3}[unit]/(1024**2)
def resource_budget_ok(r,n,percent,limits):
    a=lab.get("a","get","node","a-worker")["status"]["allocatable"]
    cpu=int(quantity(a["cpu"],"cpu")*percent/100/3/10)*10
    mem=int(quantity(a["memory"],"memory")*12/100/3/16)*16
    c=b.getpath(r.resource("deployment","frontend",n),"spec.template.spec.containers.0.resources."+("limits" if limits else "requests")) or {}
    mult=2 if limits else 1
    try: return quantity(c["cpu"],"cpu")==cpu*mult and quantity(c["memory"],"memory")==mem*mult
    except (KeyError,ValueError): return False
def dynamic_bound(r,n,claim,sc):
    p=r.resource("pvc",claim,n)
    name=p.get("spec",{}).get("volumeName")
    if not name or p.get("status",{}).get("phase")!="Bound": return False
    pv=r.resource("pv",name)
    return pv.get("spec",{}).get("storageClassName")==sc and pv.get("metadata",{}).get("annotations",{}).get("pv.kubernetes.io/provisioned-by")=="rancher.io/local-path"
def route_ok(r,ns,name):
    return any(all(any(c.get("type")==t and c.get("status")=="True" for c in p.get("conditions",[])) for t in ("Accepted","ResolvedRefs")) for p in r.resource("httproute",name,ns).get("status",{}).get("parents",[]))
def node_ip(cluster="a"):
    return next(x["address"] for x in lab.get(cluster,"get","node",cluster+"-worker")["status"]["addresses"] if x["type"]=="InternalIP")
def ingress_http(host):
    return cmdok("terminal","curl","-fsS","--max-time","8","-H","Host: "+host,"http://"+node_ip()+":30980/",contains="Welcome to nginx")(None)
def api_ready():
    return cmdok("b-cp",*admin("get","--raw=/readyz"),contains="ok")(None)
def both_ready():
    if not api_ready(): return False
    return len([p for p in lab.get("b","get","nodes")["items"] if any(c["type"]=="Ready" and c["status"]=="True" for c in p.get("status",{}).get("conditions",[]))])==2
def component_running(component):
    p=lab.guest("b-cp","sudo","crictl","--runtime-endpoint=unix:///run/containerd/containerd.sock","ps","--name","^"+component+"$","-q",capture=True,check=False,timeout=30)
    if p.returncode: raise RuntimeError("Unable to inspect b-cp runtime")
    return bool(p.stdout.strip())
def manifest_fixed(component,wrong):
    import yaml
    text=lab.output("b-cp","sudo","cat",f"/etc/kubernetes/manifests/{component}.yaml")
    doc=yaml.safe_load(text)
    args=doc["spec"]["containers"][0]["command"]
    return any(x.startswith(wrong[0]) and x!=wrong[1] for x in args) and wrong[1] not in args
def poll(fn,description,seconds=120):
    deadline=time.monotonic()+seconds
    while True:
        if fn(): return
        if time.monotonic()>=deadline: raise RuntimeError(description)
        time.sleep(3)

def inject_static(component,wrong):
    # Only named simulator control plane; VM reset is the recovery mechanism.
    allowed={"kube-apiserver","etcd","kube-scheduler","kube-controller-manager"}
    if component not in allowed: raise ValueError(component)
    path="/etc/kubernetes/manifests/"+component+".yaml"
    import yaml
    doc=yaml.safe_load(lab.output("b-cp","sudo","cat",path))
    args=doc["spec"]["containers"][0]["command"]
    if sum(x.startswith(wrong[0]) for x in args)!=1: raise RuntimeError("Cannot find expected kubeadm argument")
    original=next(x for x in args if x.startswith(wrong[0]))
    if original==wrong[1]: raise RuntimeError("Already faulted")
    # Use JSON (valid YAML), atomically replace on same filesystem; no extra kubelet watched files.
    args[args.index(original)]=wrong[1]
    script="import os,sys,tempfile; p=sys.argv[1]; fd,t=tempfile.mkstemp(dir='/etc/kubernetes',prefix='.cka-'); os.write(fd,sys.stdin.buffer.read()); os.fchmod(fd,0o600); os.close(fd); os.replace(t,p)"
    lab.guest("b-cp","sudo","python3","-c",script,path,data=json.dumps(doc),timeout=30)
    def stopped():
        current=lab.output("b-cp","sudo","crictl","--runtime-endpoint=unix:///run/containerd/containerd.sock","ps","--name","^"+component+"$","-q")
        return not current.strip() or (component in ("kube-apiserver","etcd") and not api_ready())
    poll(stopped,"Injected control-plane fault did not take effect; reset the disposable lab",180)
def make_tls(n):
    # Generate a fresh self-signed certificate inside the simulator VM only.
    script="""set -eu
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj /CN=secure.exam.local -keyout "$d/key" -out "$d/cert" >/dev/null 2>&1
kubectl --kubeconfig=/etc/kubernetes/admin.conf -n "$1" create secret tls server-tls --cert="$d/cert" --key="$d/key"
"""
    lab.guest("a-cp","sudo","bash","-c",script,"_",n,timeout=45)
def tls_probe(r,n,version):
    s=r.spec("service","secure",n); ip=s.get("clusterIP")
    if not ip: return False
    return cmdok("a-cp","curl","-ksSf","--max-time","6","--tlsv"+version,"--tls-max",version,"https://"+ip+"/",contains="exam secure")(r)
def inject_cni(n,p):
    # A clean fixture is only created *after* withdrawing the worker's CNI config.
    path="/etc/cni/net.d/10-calico.conflist"; backup="/var/tmp/cka-calico.conflist"
    lab.guest("b-worker","sudo","test","-s",path)
    lab.guest("b-worker","sudo","mv",path,backup)
    lab.apply("b",p)
    def failing():
        items=lab.get("b","get","events","-n",n).get("items",[])
        return any(e.get("reason")=="FailedCreatePodSandBox" and e.get("involvedObject",{}).get("name")=="network-test" for e in items)
    poll(failing,"CNI withdrawal did not produce expected sandbox failure; reset",150)
def inject_coredns(n):
    data=lab.get("b","get","cm","coredns","-n","kube-system")
    old=data["data"]["Corefile"]
    if "kubernetes cluster.local" not in old: raise RuntimeError("Expected CoreDNS domain not found")
    lab.kubectl("b","-n","kube-system","patch","cm","coredns","--type=merge","-p",json.dumps({"data":{"Corefile":old.replace("kubernetes cluster.local","kubernetes broken.exam.local",1)}}))
    lab.kubectl("b","-n","kube-system","rollout","restart","deployment/coredns")
    lab.kubectl("b","-n","kube-system","rollout","status","deployment/coredns","--timeout=120s",timeout=135)
    from .questions import Reader
    poll(lambda: result(Reader("exam-b"),n,"client","nslookup",f"web.{n}.svc.cluster.local") is None,"CoreDNS fixture did not break service lookup",90)

def build(seed):
    bank,fault=b.build(seed)
    add_new(seed,bank)
    return bank,fault

def compatible(candidate,selected):
    if candidate.group and any(s.group==candidate.group for s in selected): return False
    # Avoid stacking unrelated controllers on the 3-GiB worker in a single exam.
    addon=getattr(candidate,"addon",None)
    if addon and any(getattr(s,"addon",None) not in (None,addon) for s in selected): return False
    if candidate.group=="b-exclusive" and any(s.task.context=="exam-b" for s in selected): return False
    if candidate.task.context=="exam-b" and any(s.group=="b-exclusive" for s in selected): return False
    return True

def plan(seed,mode="exam",history=None,profile="standard",focus=None):
    if focus and (mode=="exam" or profile=="v2"): raise RuntimeError("Focus is only for v3 study/practice")
    if profile=="v2": return b.plan(seed,mode,history)
    if profile not in ("standard","full"): raise ValueError("Unknown profile")
    bank,_=build(seed); rng=random.Random(seed ^ 0x34434b41)
    stats=history or {}
    if focus and (focus not in bank or (profile=="standard" and getattr(bank[focus],"experimental",False))): raise RuntimeError("Unknown or unavailable focus objective; full-profile objectives need --profile full")
    slots=[(domain,pts) for domain,weights in QUOTAS.items() for pts in weights]
    # 5 advanced / 8 intermediate / 4 foundational, within the existing exact
    # domain point slots. Pick advanced slots randomly, not one fixed per domain.
    for attempt in range(200):
        tiers=["advanced"]*5+["intermediate"]*8+["basic"]*4
        rng.shuffle(tiers)
        chosen=[]; rows=[]
        focus_slot=None
        if focus:
            target=bank[focus]
            tier="advanced" if focus.startswith(ADV_PREFIX) else "basic" if target.legacy else "intermediate"
            valid=[i for i,(d,pts) in enumerate(slots) if d==target.task.domain and tiers[i]==tier]
            if not valid: continue
            focus_slot=rng.choice(valid)
        # Process advanced slots first so isolated failures never collide with
        # unrelated b-cluster questions. Then pick from old objectives.
        for i in sorted(range(len(slots)),key=lambda i:-1 if i==focus_slot else {"advanced":0,"intermediate":1,"basic":2}[tiers[i]]):
            d,points=slots[i]; tier=tiers[i]
            def match(s):
                return ("advanced" if s.key.startswith(ADV_PREFIX) else "basic" if s.legacy else "intermediate")==tier
            eligible=[s for s in bank.values() if s.task.domain==d and match(s) and s not in chosen and (profile=="full" or not getattr(s,"experimental",False)) and compatible(s,chosen)]
            if i==focus_slot: eligible=[s for s in eligible if s.key==focus]
            if not eligible: break
            if mode=="study":
                weights=[]
                for s in eligible:
                    h=stats.get(s.key,{})
                    weights.append(2.5+(1-stats.get("domain:"+d,{}).get("mean",.5)) if not h.get("attempts") else 1+5*(1-h.get("mean",0))+(1-h.get("last",0)))
                picked=rng.choices(eligible,weights=weights,k=1)[0]
            else: picked=rng.choice(eligible)
            chosen.append(picked); rows.append({"key":picked.key,"points":points})
        else:
            rng.shuffle(rows)
            return {"version":VERSION,"profile":profile,"selection":rows}
    raise RuntimeError("Could not select compatible difficulty/domain slots; try a different seed.")

def materialize(seed,selection):
    if selection.get("version")==b.VERSION: return b.materialize(seed,selection)
    if selection.get("version")!=VERSION: raise RuntimeError("Unsupported bank version")
    profile=selection.get("profile")
    if profile not in ("standard","full"): raise RuntimeError("Invalid bank profile")
    rows=selection["selection"]
    if len(rows)!=17 or len({r["key"] for r in rows})!=17: raise RuntimeError("Invalid saved plan")
    bank,fault=build(seed); out=[]; slots=Counter()
    for i,row in enumerate(rows,1):
        s=bank[row["key"]]; pts=row["points"]
        if not compatible(s,out) or (profile=="standard" and getattr(s,"experimental",False)): raise RuntimeError("Incompatible saved plan")
        slots[(s.task.domain,pts)]+=1
        s.task.id=f"Q{i:02}"; s.task.bank_key=s.key; s.task.checks=b.scale_checks(s.task.checks,pts)
        out.append(s)
    if slots!=Counter((d,p) for d,weights in QUOTAS.items() for p in weights): raise RuntimeError("Invalid saved point distribution")
    return out,fault
def tasks_for(seed,selection): return [s.task for s in materialize(seed,selection)[0]]
def grade(task): return b.grade(task)

# Optional components are attempt-local, downloaded only if selected and
# imported through the existing architecture-aware cache.
ADDON_URLS={
 "metrics":"https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.8.0/components.yaml",
 "storage":"https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.32/deploy/local-path-storage.yaml",
 "cert-manager":"https://github.com/cert-manager/cert-manager/releases/download/v1.19.2/cert-manager.yaml",
}
def cached_manifest(name):
    import yaml
    p=lab.ROOT/"cache"/"v4-addons"/(name+".yaml")
    if p.exists(): raw=p.read_text()
    else:
        raw=lab.output("terminal","curl","-fsSL","--retry","3",ADDON_URLS[name],timeout=180)
    docs=[d for d in yaml.safe_load_all(raw) if d]
    expected={"metrics":"metrics-server","storage":"local-path-provisioner","cert-manager":"cert-manager"}[name]
    if not any(d.get("kind")=="Deployment" and d.get("metadata",{}).get("name")==expected for d in docs): raise RuntimeError("Unexpected addon manifest "+name)
    if not p.exists():
        p.parent.mkdir(parents=True,exist_ok=True); t=p.with_suffix(".partial"); t.write_text(raw); t.replace(p)
    return docs
def apply_addon_docs(docs):
    import yaml
    from . import imagecache
    images=set(imagecache.extract_images(docs))
    # local-path helperPod YAML is embedded in ConfigMap; cache helper too.
    for d in docs:
        if d.get("kind")=="ConfigMap":
            for name,v in d.get("data",{}).items():
                if name=="helperPod.yaml":
                    images.update(imagecache.extract_images(yaml.safe_load(v)))
    imagecache.ensure_images({i:("a-cp","a-worker") for i in sorted(images)})
    def policy(d):
        if isinstance(d,dict):
            if "image" in d and isinstance(d["image"],str): d["imagePullPolicy"]="IfNotPresent"
            for value in d.values(): policy(value)
        elif isinstance(d,list):
            for v in d: policy(v)
    policy(docs)
    lab.kubectl("a","apply","--server-side","-f","-",data=yaml.safe_dump_all(docs),timeout=180)
def addon(name):
    if name=="traefik":
        return install_traefik()
    docs=cached_manifest(name)
    if name=="metrics":
        for d in docs:
            if d.get("kind")=="Deployment":
                c=d["spec"]["template"]["spec"]["containers"][0]
                # Disposable kubeadm lab has kubelet serving certs without CA
                # signing; never apply this exception to an external cluster.
                c.setdefault("args",[]).append("--kubelet-insecure-tls")
    apply_addon_docs(docs)
    deploys={"metrics":[("kube-system","metrics-server")],"storage":[("local-path-storage","local-path-provisioner")],"cert-manager":[("cert-manager","cert-manager"),("cert-manager","cert-manager-webhook"),("cert-manager","cert-manager-cainjector")]}[name]
    for ns,d in deploys:
        lab.kubectl("a","-n",ns,"rollout","status","deploy/"+d,"--timeout=180s",timeout=200)
    if name=="metrics":
        def ready():
            try: return bool(json.loads(lab.kubectl("a","get","--raw=/apis/metrics.k8s.io/v1beta1/nodes")).get("items"))
            except subprocess.CalledProcessError: return False
        poll(ready,"Metrics API never became usable",150)
    if name=="cert-manager":
        # Webhook serving cert and CA injection may lag rollout.
        lab.kubectl("a","wait","--for=condition=Established","crd","certificates.cert-manager.io","issuers.cert-manager.io","--timeout=90s",timeout=105)
        def ready():
            try:
                lab.kubectl("a","create","--dry-run=server","-f","-",data=yaml_dump(obj("Issuer","cka-probe","default","cert-manager.io/v1",spec={"selfSigned":{}})))
                return True
            except subprocess.CalledProcessError: return False
        poll(ready,"cert-manager admission webhook never became usable",120)
def install_traefik():
    import yaml
    from . import imagecache
    # Pin chart and cache package outside VM overlays, retained across resets.
    version="39.0.0"; root=lab.ROOT/"cache"/"v4-addons"; root.mkdir(parents=True,exist_ok=True)
    package=root/("traefik-"+version+".tgz")
    remote="/tmp/traefik-"+version+".tgz"
    if not package.exists():
        lab.guest("terminal","helm","pull","traefik","--repo","https://traefik.github.io/charts","--version",version,"--destination","/tmp",timeout=180)
        temp=package.with_suffix(".partial")
        try: lab.lima("copy",lab.name("terminal")+":"+remote,temp,timeout=180); temp.replace(package)
        finally: temp.unlink(missing_ok=True)
    else: lab.lima("copy",package,lab.name("terminal")+":"+remote,timeout=180)
    b.gateway_crds()
    args=["helm","template","traefik",remote,"--namespace","cka-traefik","--skip-crds","--set","service.type=NodePort","--set","ports.web.nodePort=30980","--set","ports.websecure.nodePort=30981","--set","providers.kubernetesCRD.enabled=false","--set","providers.kubernetesIngress.enabled=true","--set","providers.kubernetesGateway.enabled=true","--set","gateway.enabled=true","--set","gateway.name=cka-gateway","--set","gateway.listeners.web.namespacePolicy.from=All"]
    raw=lab.output("terminal",*args,timeout=120)
    docs=[d for d in yaml.safe_load_all(raw) if d]
    if not any(d.get("kind")=="Gateway" and d.get("metadata",{}).get("name")=="cka-gateway" for d in docs): raise RuntimeError("Pinned chart did not render expected Gateway")
    if not any(d.get("kind")=="Service" and any(p.get("nodePort")==30980 for p in d.get("spec",{}).get("ports",[])) for d in docs): raise RuntimeError("Pinned chart did not render expected NodePort")
    lab.apply("a",namespace("cka-traefik"))
    apply_addon_docs(docs)
    lab.kubectl("a","-n","cka-traefik","rollout","status","deploy/traefik","--timeout=180s",timeout=200)
    lab.kubectl("a","-n","cka-traefik","wait","--for=condition=Programmed","gateway/cka-gateway","--timeout=120s",timeout=135)

def setup(seed,selection):
    if selection.get("version")==b.VERSION: return b.setup(seed,selection)
    scenarios,fault=materialize(seed,selection)
    return setup_scenarios(scenarios,fault)
def setup_scenarios(scenarios,fault):
    from . import imagecache
    print("Preparing version 3 fixtures; timer has not started.",flush=True)
    imagecache.ensure_images({NGINX:lab.NODES,BUSY:lab.NODES})
    addons={s.addon for s in scenarios if getattr(s,"addon",None)}
    for name in sorted(addons): addon(name)
    if any(s.gateway for s in scenarios) and "traefik" not in addons: b.gateway_crds()
    home=lab.output("terminal","bash","-c","echo $HOME")
    if any(s.key in ("L02","A11","A12") for s in scenarios): b._chart(home)
    broken={"L14","L16","T01","T02","T03","T04","T05","T06","T07","T08","T09","T10","T11","T18","T27"}
    for s in scenarios:
        c=s.task.context[-1]
        for p,content in s.files.items(): lab.write_guest("terminal",home+"/exam/"+p,content)
        for i,m in enumerate(s.task.manifests):
            lab.apply(c,m)
            if i==0 and getattr(s,"before",None):
                if m["kind"]!="Namespace": raise RuntimeError("Prerequisite requires namespace fixture")
                s.before()
            if m["kind"]=="ResourceQuota":
                lab.kubectl(c,"-n",m["metadata"]["namespace"],"wait","--for=jsonpath={.status.hard.pods}="+m["spec"]["hard"]["pods"],"resourcequota/"+m["metadata"]["name"],"--timeout=60s",timeout=80)
            if m["kind"]=="CustomResourceDefinition":
                lab.kubectl(c,"wait","--for=condition=Established","crd",m["metadata"]["name"],"--timeout=90s",timeout=110)
        for m in s.task.manifests:
            if m["kind"]=="Deployment" and s.key not in broken and not getattr(s,"broken",False):
                lab.kubectl(c,"-n",m["metadata"]["namespace"],"rollout","status","deploy/"+m["metadata"]["name"],"--timeout=180s",timeout=200)
        for args in s.waits: lab.kubectl(c,*args,timeout=200)
    for s in scenarios:
        for node,args in s.actions: lab.guest(node,*args,timeout=120)
        if s.key=="L17": b._inject_legacy_fault(fault)
        if s.key in ("L17","T25"):
            def notready():
                node=lab.get("b","get","node","b-worker")
                return not any(x.get("type")=="Ready" and x.get("status")=="True" for x in node.get("status",{}).get("conditions",[]))
            poll(notready,"Worker fault did not produce NotReady",200)
        if getattr(s,"after",None): s.after()
    return [s.task for s in scenarios]
