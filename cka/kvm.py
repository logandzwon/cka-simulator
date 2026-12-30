"""QEMU/KVM deployment backend. Runs ONLY inside the dedicated Compose service."""
from __future__ import annotations
import hashlib, ipaddress, json, os, platform, shlex, shutil, socket, subprocess, time, uuid
from pathlib import Path
import yaml
from . import lab

BRIDGE="cka-br"
NETWORK=ipaddress.ip_network("192.168.247.0/24")
GATEWAY=str(NETWORK.network_address+1)
USER="student"
BULK=lab.ROOT/"cache"
VMS=lab.STATE/"kvm-vms"
IMAGE_URL="https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img"
PREPARED=BULK/"base-images"
KEY=lab.STATE/"kvm-host-key"
KNOWN=lab.STATE/"kvm-known-hosts"
GiB=1024**3

def confined():
    if (os.environ.get("CKA_BACKEND")!="kvm" or
        os.environ.get("CKA_COMPOSE_CONTAINER")!="1" or
        not Path("/.dockerenv").exists() or platform.system()!="Linux" or
        platform.machine() not in ("x86_64","amd64")):
        raise RuntimeError("KVM backend must run inside the AMD64 Compose service, never directly on the host.")

def run(*args,**kw):
    confined()
    return lab.run(args,**kw)

def index(node):
    lab.name(node)
    return lab.MACHINES.index(node)

def ip(node): return str(NETWORK.network_address+10+index(node))
def mac(node): return f"52:54:00:ca:03:{10+index(node):02x}"
def tap(node): return f"cka-tap{index(node)}"
def ram(node): return 4096 if node.endswith("-cp") else 3072 if node.endswith("-worker") else 2048
def path(node): return VMS/lab.name(node)

def doctor():
    confined()
    for dev in ("/dev/kvm","/dev/net/tun"):
        if not os.access(dev,os.R_OK|os.W_OK): raise RuntimeError(f"Unavailable device: {dev}")
    for cmd in ("qemu-system-x86_64","qemu-img","ip","iptables","cloud-localds","ssh","scp","skopeo","ansible-playbook"):
        if not shutil.which(cmd): raise RuntimeError(f"Missing image dependency: {cmd}")
    for directory,min_free in ((lab.STATE,8),(BULK,20)):
        if not directory.is_mount() or directory.is_symlink():
            raise RuntimeError(f"Required dedicated bind mount absent: {directory}")
        free=shutil.disk_usage(directory).free/GiB
        print(f"{directory}: {free:.1f} GiB free")
        if free<min_free: raise RuntimeError(f"Insufficient free space: {directory}")
    print("KVM device present; actual acceleration verified at VM launch (-accel kvm).")

def network():
    confined()
    # Never operate on a pre-existing interface not created by our namespace.
    out=json.loads(run("ip","-j","route",capture=True).stdout)
    for route in out:
        dst=route.get("dst")
        if dst and dst!="default" and route.get("dev")!=BRIDGE:
            try: overlap=NETWORK.overlaps(ipaddress.ip_network(dst,strict=False))
            except ValueError: continue
            if overlap: raise RuntimeError(f"Guest network overlaps container route {dst}")
    if run("ip","link","show",BRIDGE,capture=True,check=False).returncode:
        run("ip","link","add",BRIDGE,"type","bridge")
        run("ip","addr","add",GATEWAY+"/24","dev",BRIDGE)
    run("ip","link","set",BRIDGE,"up")
    # Filter only inside this container's private network namespace.
    def rule(table,chain,*args,prepend=False):
        base=("iptables","-w","-t",table)
        if run(*base,"-C",chain,*args,check=False,capture=True).returncode:
            run(*base,"-I" if prepend else "-A",chain,*args)
    # Guest->container only replies to simulator-initiated connections.
    rule("filter","INPUT","-i",BRIDGE,"-j","DROP",prepend=True)
    rule("filter","INPUT","-i",BRIDGE,"-m","conntrack","--ctstate","ESTABLISHED,RELATED","-j","ACCEPT",prepend=True)
    # Forward guests to public IPv4 only; no private LAN, host, link-local or multicast.
    rule("filter","FORWARD","-i",BRIDGE,"-j","DROP",prepend=True)
    rule("filter","FORWARD","-i",BRIDGE,"-o","eth0","-j","ACCEPT",prepend=True)
    for net in ("0.0.0.0/8","10.0.0.0/8","100.64.0.0/10","127.0.0.0/8","169.254.0.0/16","172.16.0.0/12","192.168.0.0/16","224.0.0.0/3"):
        rule("filter","FORWARD","-i",BRIDGE,"-o","eth0","-d",net,"-j","DROP",prepend=True)
    rule("filter","FORWARD","-i",BRIDGE,"-o",BRIDGE,"-j","ACCEPT",prepend=True)
    rule("filter","FORWARD","-o",BRIDGE,"-m","conntrack","--ctstate","ESTABLISHED,RELATED","-j","ACCEPT",prepend=True)
    rule("filter","FORWARD","-i","eth0","-o",BRIDGE,"-m","conntrack","--ctstate","NEW","-j","DROP",prepend=True)
    rule("nat","POSTROUTING","-s",str(NETWORK),"-o","eth0","-j","MASQUERADE")
    if Path("/proc/sys/net/ipv4/ip_forward").read_text().strip()!="1":
        raise RuntimeError("Compose must enable IPv4 forwarding in the container namespace.")

def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def cloud_image():
    root=BULK/"cloud-images"; root.mkdir(parents=True,exist_ok=True)
    image=root/"noble-amd64.qcow2"; checksum=root/"noble-amd64.sha256"
    if image.exists() and checksum.exists() and digest(image)==checksum.read_text().strip(): return image
    if image.exists(): raise RuntimeError("Cloud image integrity mismatch. Move the damaged cloud image and checksum aside only after cka destroy.")
    sums=run("curl","-fsSL","--retry","3",IMAGE_URL.rsplit("/",1)[0]+"/SHA256SUMS",capture=True,timeout=90).stdout
    filename=IMAGE_URL.rsplit("/",1)[1]
    expected=next((line.split()[0] for line in sums.splitlines() if len(line.split())==2 and line.split()[1].lstrip("*")==filename),None)
    if not expected: raise RuntimeError("Ubuntu checksum not found")
    temp=root/"noble-amd64.partial"
    try:
        run("curl","-fL","--retry","3","-o",temp,IMAGE_URL,timeout=1800)
        if digest(temp)!=expected: raise RuntimeError("Ubuntu image checksum mismatch")
        if json.loads(run("qemu-img","info","--output=json",temp,capture=True).stdout)["format"]!="qcow2":
            raise RuntimeError("Unexpected Ubuntu image format")
        temp.chmod(0o444); temp.replace(image); checksum.write_text(expected+"\n")
    finally: temp.unlink(missing_ok=True)
    return image

def seed_data(node,public_key):
    dns=os.environ.get("CKA_GUEST_DNS","1.1.1.1,8.8.8.8").split(",")
    if not all(ipaddress.ip_address(x).version==4 for x in dns): raise RuntimeError("Guest DNS must be IPv4 addresses")
    user={"hostname":node,"manage_etc_hosts":True,"ssh_pwauth":False,
          "disable_root":True,"users":[{"name":USER,"shell":"/bin/bash","sudo":"ALL=(ALL) NOPASSWD:ALL","groups":["sudo"],"lock_passwd":True,"ssh_authorized_keys":[public_key]}]}
    meta={"instance-id":"cka-"+node+"-"+uuid.uuid4().hex,"local-hostname":node}
    net={"version":2,"ethernets":{"examnet":{"match":{"macaddress":mac(node)},"set-name":"examnet","dhcp4":False,"dhcp6":False,"accept-ra":False,"addresses":[ip(node)+"/24"],"routes":[{"to":"default","via":GATEWAY}],"nameservers":{"addresses":dns}}}}
    return "#cloud-config\n"+yaml.safe_dump(user),yaml.safe_dump(meta),yaml.safe_dump(net)

def create_disk(node,base,prepared=False):
    p=path(node); p.mkdir(mode=0o700,parents=True,exist_ok=False)
    run("qemu-img","create","-f","qcow2","-F","qcow2","-b",base,p/"disk.qcow2","25G")
    if not prepared:
        for f,data in zip(("user-data","meta-data","network-config"),seed_data(node,KEY.with_suffix(".pub").read_text().strip())):
            (p/f).write_text(data)
        run("cloud-localds","--network-config="+str(p/"network-config"),p/"seed.iso",p/"user-data",p/"meta-data")

def args(node):
    p=path(node)
    a=["qemu-system-x86_64","-name",lab.name(node),"-accel","kvm","-cpu","host","-machine","q35","-m",str(ram(node)),"-smp","2","-display","none","-monitor","none","-serial","file:"+str(p/"serial.log"),"-daemonize","-pidfile",str(p/"pid"),"-qmp","unix:"+str(p/"qmp.sock")+",server=on,wait=off","-drive","file="+str(p/"disk.qcow2")+",format=qcow2,if=virtio,cache=writeback","-netdev","tap,id=net0,ifname="+tap(node)+",script=no,downscript=no","-device","virtio-net-pci,netdev=net0,mac="+mac(node)]
    if (p/"seed.iso").exists(): a+=["-drive","file="+str(p/"seed.iso")+",format=raw,media=cdrom,readonly=on"]
    return a

def alive(node):
    p=path(node)
    # PID file is an optimization, not the only guard against deleting live disks.
    # Inspect the private container PID namespace for the exact QEMU disk argument.
    try: candidates=[Path("/proc")/str(int((p/"pid").read_text()))]
    except (OSError,ValueError): candidates=[]
    candidates.extend(x for x in Path("/proc").iterdir() if x.name.isdecimal() and x not in candidates)
    marker=("file="+str(p/"disk.qcow2")+",").encode()
    for candidate in candidates:
        try: parts=(candidate/"cmdline").read_bytes().split(b"\0")
        except OSError: continue
        if (parts and b"qemu-system-x86_64" in parts[0] and
            any(part.startswith(marker) for part in parts) and lab.name(node).encode() in parts):
            return True
    return False

def start(node):
    if alive(node): raise RuntimeError(f"Already running: {node}")
    p=path(node)
    for name in ("pid","qmp.sock"): (p/name).unlink(missing_ok=True)
    if run("ip","link","show",tap(node),capture=True,check=False).returncode:
        run("ip","tuntap","add","dev",tap(node),"mode","tap")
    run("ip","link","set",tap(node),"master",BRIDGE)
    run("ip","link","set",tap(node),"up")
    run(*args(node),timeout=60)
    if not alive(node): raise RuntimeError(f"QEMU failed to start {node}; see {p/'serial.log'}")
    if not qmp(node,"query-kvm").get("enabled"): raise RuntimeError(f"Hardware KVM acceleration inactive: {node}")

def qmp(node,command):
    if not alive(node): return
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10); s.connect(str(path(node)/"qmp.sock"))
        with s.makefile("rwb") as f:
            json.loads(f.readline())
            for cmd in ("qmp_capabilities",command):
                f.write(json.dumps({"execute":cmd}).encode()+b"\r\n"); f.flush()
                while True:
                    line=f.readline()
                    if not line: raise RuntimeError("QMP disconnected")
                    result=json.loads(line)
                    if "error" in result: raise RuntimeError(str(result["error"]))
                    if "return" in result: break
            return result["return"]

def stop_all(force=False):
    for node in lab.MACHINES:
        if alive(node): qmp(node,"system_powerdown")
    deadline=time.monotonic()+100
    while any(alive(n) for n in lab.MACHINES) and time.monotonic()<deadline: time.sleep(2)
    for node in lab.MACHINES:
        if alive(node):
            if not force: raise RuntimeError("Guest failed graceful shutdown; prepared snapshot not created.")
            qmp(node,"quit")
    deadline=time.monotonic()+15
    while any(alive(n) for n in lab.MACHINES) and time.monotonic()<deadline: time.sleep(.5)
    if any(alive(n) for n in lab.MACHINES): raise RuntimeError("VM still running; refusing disk deletion")

def ssh_options():
    return ["-i",str(KEY),"-o","IdentitiesOnly=yes","-o","BatchMode=yes","-o","StrictHostKeyChecking=accept-new","-o","UserKnownHostsFile="+str(KNOWN),"-o","ConnectTimeout=5","-o","ForwardAgent=no","-o","ClearAllForwardings=yes"]

def guest(node,*command,**kwargs):
    lab.name(node)
    if not alive(node): raise RuntimeError(f"Exam VM {node} is not running; use cka reset.")
    return run("ssh",*ssh_options(),"-T",USER+"@"+ip(node),shlex.join(str(a) for a in command),**kwargs)

def copy(src,dst,**kwargs):
    def endpoint(x):
        x=str(x)
        if ":" in x:
            name,remote=x.split(":",1)
            if name not in [lab.name(n) for n in lab.MACHINES]: raise ValueError("Unknown copy target")
            node=name[4:]
            if not alive(node): raise RuntimeError(f"VM {node} not running")
            return USER+"@"+ip(node)+":"+remote
        return x
    return run("scp",*ssh_options(),endpoint(src),endpoint(dst),**kwargs)

def shell():
    if not alive("terminal"): raise RuntimeError("Terminal not running")
    run("ssh",*ssh_options(),"-tt",USER+"@"+ip("terminal"),"cd ~/exam && exec bash -i")

def wait_ssh():
    remaining=set(lab.MACHINES); deadline=time.monotonic()+420
    while remaining and time.monotonic()<deadline:
        for node in list(remaining):
            r=guest(node,"true",capture=True,check=False,timeout=12)
            if r.returncode==0: remaining.remove(node)
        if remaining: time.sleep(3)
    if remaining: raise RuntimeError(f"SSH boot timeout: {sorted(remaining)}; inspect .state/kvm-vms/*/serial.log")

def inventory(config):
    hosts={n:{"exam_ip":ip(n),"guest_home":"/home/"+USER,"ansible_host":ip(n),"ansible_user":USER,"ansible_ssh_common_args":shlex.join(ssh_options()),"ansible_python_interpreter":"/usr/bin/python3"} for n in lab.MACHINES}
    inv={"all":{"hosts":hosts,"vars":config,"children":{"nodes":{"hosts":{n:{} for n in lab.NODES}},"control_planes":{"hosts":{"a-cp":{},"b-cp":{}}},"workers":{"hosts":{"a-worker":{"control_plane":"a-cp"},"b-worker":{"control_plane":"b-cp"}}}}}}
    return hosts,inv

from subprocess import CalledProcessError, TimeoutExpired

def validate_clusters():
    for n in lab.NODES:
        lab.output("terminal","bash","-c",'timeout 5 bash -c "echo >/dev/tcp/$1/22"',"_",ip(n))
    for c in ("a","b"):
        print(f"Waiting for cluster {c} API server...", flush=True)
        deadline = time.monotonic() + 300
        while True:
            try:
                lab.kubectl(c, "get", "--raw=/readyz", timeout=20)
                break
            except (CalledProcessError, TimeoutExpired) as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"Cluster {c} API did not become ready"
                    ) from exc
                time.sleep(5)
        lab.kubectl(c,"wait","--for=condition=Ready","nodes","--all","--timeout=240s",timeout=260)
        lab.kubectl(c,"-n","kube-system","rollout","status","deploy/coredns","--timeout=240s",timeout=260)
        nodes=lab.get(c,"get","nodes")["items"]
        if {n["metadata"]["name"] for n in nodes}!={c+"-cp",c+"-worker"}: raise RuntimeError("Unexpected cluster membership")
        lab.output("terminal","kubectl","--context=exam-"+c,"get","nodes")

def fingerprint():
    h=hashlib.sha256()
    for p in (lab.CONFIG,lab.ROOT/"ansible/prepare.yml",lab.ROOT/"cka/lab.py",Path(__file__),lab.ROOT/"cka/imagecache.py",KEY.with_suffix(".pub")):
        h.update(p.read_bytes())
    h.update(os.environ.get("CKA_GUEST_DNS","1.1.1.1,8.8.8.8").encode())
    return h.hexdigest()

def prepared_dir():
    p=PREPARED/fingerprint()
    manifest=p/"ready.json"
    if not manifest.is_file(): return None
    if time.time()-manifest.stat().st_mtime>30*86400: return None
    if not (p/"known_hosts").is_file() or not all((p/(lab.name(n)+ext)).is_file() for n in lab.MACHINES for ext in (".qcow2",".iso")): return None
    return p

def clear_disks():
    if VMS.is_symlink(): raise RuntimeError("Symlink VM root")
    if any(alive(n) for n in lab.MACHINES): raise RuntimeError("Refusing to delete live disks")
    for n in lab.MACHINES:
        p=path(n)
        if p.is_symlink(): raise RuntimeError("Symlink VM directory")
        if p.exists(): shutil.rmtree(p)
    KNOWN.unlink(missing_ok=True)

def capture_baseline():
    stop_all()
    PREPARED.mkdir(parents=True,exist_ok=True)
    final=PREPARED/fingerprint()
    # Existing stale generation is never replaced while a guest is running.
    staged=PREPARED/(".partial-"+uuid.uuid4().hex); staged.mkdir(mode=0o700)
    try:
        for n in lab.MACHINES:
            target=staged/(lab.name(n)+".qcow2")
            run("qemu-img","convert","-p","-f","qcow2","-O","qcow2",path(n)/"disk.qcow2",target,timeout=1800)
            target.chmod(0o444)
            # Preserve NoCloud seed and instance identity across subsequent boots.
            shutil.copyfile(path(n)/"seed.iso",staged/(lab.name(n)+".iso"))
        (staged/"known_hosts").write_bytes(KNOWN.read_bytes())
        (staged/"ready.json").write_text(json.dumps({"fingerprint":fingerprint(),"created":time.time()}))
        if final.exists():
            old=PREPARED/(".old-"+uuid.uuid4().hex)
            final.rename(old); staged.rename(final); shutil.rmtree(old)
        else: staged.rename(final)
    finally:
        if staged.exists(): shutil.rmtree(staged)
    return final

def boot_prepared(base):
    clear_disks()
    shutil.copyfile(base/"known_hosts",KNOWN)
    for n in lab.MACHINES:
        create_disk(n,base/(lab.name(n)+".qcow2"),prepared=True)
        shutil.copyfile(base/(lab.name(n)+".iso"),path(n)/"seed.iso")
        start(n)
    wait_ssh(); validate_clusters()

def provision():
    doctor()
    if (lab.STATE/"lab.json").exists() or any(path(n).exists() for n in lab.MACHINES):
        raise RuntimeError("Existing or interrupted KVM lab; run cka reset.")
    if VMS.is_symlink(): raise RuntimeError("Symlink VM directory")
    VMS.mkdir(mode=0o700,exist_ok=True)
    if not KEY.exists(): run("ssh-keygen","-q","-t","ed25519","-N","","-f",KEY)
    network()
    config=yaml.safe_load(lab.CONFIG.read_text())
    config["guest_arch"]="amd64"
    hosts,inv=inventory(config)
    (lab.STATE/"inventory.yaml").write_text(yaml.safe_dump(inv))
    base=prepared_dir()
    if base:
        print("Booting fresh overlays from prepared five-VM baseline",flush=True)
        boot_prepared(base)
    else:
        if shutil.disk_usage(lab.STATE).free<22*GiB: raise RuntimeError("Cold provisioning requires at least 22 GiB free on writable storage; use a larger directory if necessary.")
        image=cloud_image()
        for n in lab.MACHINES: create_disk(n,image); start(n)
        wait_ssh()
        env={**os.environ,"ANSIBLE_CONFIG":str(lab.ROOT/"ansible/ansible.cfg"),"ANSIBLE_INVENTORY":str(lab.STATE/"inventory.yaml")}
        run("ansible-playbook","-i",lab.STATE/"inventory.yaml",lab.ROOT/"ansible/prepare.yml",env=env)
        lab.install_terminal(hosts)
        validate_clusters()
        print("Creating reusable, powered-off baseline on bulk storage...",flush=True)
        base=capture_baseline()
        boot_prepared(base)
    (lab.STATE/"lab.json").write_text(json.dumps({"hosts":hosts,"clean":True,"backend":"kvm"},indent=2))
    print("Two KVM clusters ready. Run cka start.")

def destroy():
    confined()
    if VMS.is_symlink(): raise RuntimeError("Symlink VM root")
    stop_all(force=True)
    clear_disks()
    for n in lab.MACHINES:
        if not run("ip","link","show",tap(n),check=False,capture=True).returncode:
            run("ip","link","delete",tap(n))
    (lab.STATE/"lab.json").unlink(missing_ok=True)
