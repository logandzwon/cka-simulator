"""All infrastructure commands are scoped to a private Lima home."""
from __future__ import annotations
import json, os, platform, shlex, shutil, subprocess, sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".state"
LIMA = STATE / "lima"
NODES = ("a-cp", "a-worker", "b-cp", "b-worker")
MACHINES = ("terminal", *NODES)
CONFIG = ROOT / "config.yaml"

def run(args, *, capture=False, data=None, timeout=None, check=True, env=None):
    return subprocess.run([str(x) for x in args], input=data, text=True,
                          capture_output=capture, check=check, timeout=timeout,
                          env=env, cwd=ROOT)

def lima(*args, **kwargs):
    env = {**os.environ, "LIMA_HOME": str(LIMA)}
    # Never use a user's existing Lima home or Kubernetes config.
    env.pop("KUBECONFIG", None)
    return run(["limactl", *args], env=env, **kwargs)

def name(node):
    if node not in MACHINES:
        raise ValueError("Unknown exam machine")
    return "cka-" + node

def guest(node, *args, **kwargs):
    return lima("shell", "--tty=false", "--workdir=/tmp", name(node), *args, **kwargs)

def output(node, *args, timeout=35):
    return guest(node, *args, capture=True, timeout=timeout).stdout.strip()

def kubectl(cluster, *args, data=None, timeout=35):
    if cluster not in ("a", "b"):
        raise ValueError("Unknown cluster")
    return guest(cluster+"-cp", "sudo", "kubectl", "--kubeconfig=/etc/kubernetes/admin.conf",
                 "--request-timeout=15s", *args, data=data, capture=True, timeout=timeout).stdout.strip()

def get(cluster, *args):
    return json.loads(kubectl(cluster, *args, "-o", "json"))

def apply(cluster, *docs):
    return kubectl(cluster, "apply", "-f", "-", data=yaml.safe_dump_all(docs))

def write_guest(node, path, content, mode="600"):
    # Paths are fixed trainer-owned paths, not candidate input.
    guest(node, "bash", "-c", "umask 077; mkdir -p \"$(dirname \"$1\")\"; cat >\"$1\"; chmod \"$2\" \"$1\"",
          "_", path, mode, data=content)

def doctor():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Provisioning requires a native Apple Silicon Mac.")
    for cmd in ("limactl", "ansible-playbook", "ssh"):
        if not shutil.which(cmd):
            raise RuntimeError(f"Missing {cmd}; run ./install.sh and activate .venv")
    lima("--version")
    free = shutil.disk_usage(ROOT).free // (1024**3)
    print(f"Free filesystem space: {free} GiB (recommend >= 60 initially; sparse disks can grow).")
    if free < 35:
        raise RuntimeError("Insufficient free storage (need at least 35 GiB).")

def machine_config(node, config):
    return {
        "vmType": "vz", "arch": "aarch64", "cpus": 2,
        "memory": "4GiB" if node.endswith("-cp") else "3GiB" if node.endswith("-worker") else "2GiB",
        "disk": "25GiB", "images": [{"location": config["ubuntu_image"], "arch": "aarch64"}],
        "mounts": [], "containerd": {"system": False, "user": False},
        "networks": [{"vzNAT": True, "interface": "examnet"}] if config.get("network","vzNAT") == "vzNAT" else [{"lima":config["network"],"interface":"examnet"}],
        "portForwards": [{"guestIP": "0.0.0.0", "guestIPMustBeZero": False, "proto": "any", "ignore": True}],
        "ssh": {"loadDotSSHPubKeys": False, "forwardAgent": False},
        **({"networkOpts": {"hostLoopback": False}} if config.get("network") != "user-v2" else {}),
    }

def manifest():
    return json.loads((STATE / "lab.json").read_text())

def provision():
    doctor()
    STATE.mkdir(mode=0o700, exist_ok=True)
    if (STATE / "lab.json").exists() or any((LIMA / name(n)).exists() for n in MACHINES):
        raise RuntimeError("Lab already exists or a previous provision was interrupted. Run cka reset.")
    LIMA.mkdir(mode=0o700, exist_ok=True)
    config = yaml.safe_load(CONFIG.read_text())
    if config.get("network","vzNAT") not in ("vzNAT","shared","user-v2"): raise RuntimeError("network must be vzNAT or shared")
    hosts = {}
    for n in MACHINES:
        print(f"Creating {name(n)}...", flush=True)
        path = STATE / (name(n)+".yaml")
        path.write_text(yaml.safe_dump(machine_config(n, config)))
        lima("start", "--tty=false", "--name="+name(n), path)
        if config.get("network") == "user-v2":
            ip = json.loads(output(n, "ip", "-j", "-4", "route", "get", "192.168.104.1"))[0]["prefsrc"]
        else:
            ip = json.loads(output(n, "ip", "-j", "-4", "addr", "show", "dev", "examnet"))[0]["addr_info"][0]["local"]
        user = output(n, "id", "-un")
        home = output(n, "bash", "-c", "echo $HOME")
        hosts[n] = {"exam_ip": ip, "guest_home": home, "ansible_host": "lima-"+name(n), "ansible_user": user,
                    "ansible_ssh_common_args": f"-F {shlex.quote(str(LIMA / name(n) / 'ssh.config'))}",
                    "ansible_python_interpreter": "/usr/bin/python3"}
    if len({v["exam_ip"] for v in hosts.values()}) != len(hosts):
        raise RuntimeError("vzNAT did not allocate distinct addresses")
    for n in NODES:
        output("terminal", "bash", "-c", 'timeout 5 bash -c "echo >/dev/tcp/$1/22"', "_", hosts[n]["exam_ip"])
    inventory = {"all": {"hosts": hosts, "vars": config, "children": {
        "nodes": {"hosts": {n: {} for n in NODES}},
        "control_planes": {"hosts": {"a-cp": {}, "b-cp": {}}},
        "workers": {"hosts": {"a-worker": {"control_plane": "a-cp"}, "b-worker": {"control_plane": "b-cp"}}}}}}
    inv = STATE / "inventory.yaml"
    inv.write_text(yaml.safe_dump(inventory))
    env = {**os.environ, "ANSIBLE_CONFIG": str(ROOT / "ansible" / "ansible.cfg"), "ANSIBLE_INVENTORY": str(inv)}
    run(["ansible-playbook", "-i", inv, ROOT/"ansible"/"prepare.yml"], env=env)
    install_terminal(hosts)
    (STATE / "lab.json").write_text(json.dumps({"hosts": hosts, "clean": True}, indent=2))
    print("Two clusters ready. Run cka start.")

def install_terminal(hosts):
    # A separate exam-only SSH key is generated *inside* the terminal.
    guest("terminal", "bash", "-c", 'mkdir -p ~/.ssh ~/.kube ~/exam; chmod 700 ~/.ssh ~/.kube; ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/cka_exam')
    key = output("terminal", "cat", hosts["terminal"]["guest_home"]+"/.ssh/cka_exam.pub")
    ssh_config = ""
    for n in NODES:
        guest(n, "bash", "-c", 'umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys', data=key+"\n")
        ssh_config += f"Host {n}\n  HostName {hosts[n]['exam_ip']}\n  User {hosts[n]['ansible_user']}\n  IdentityFile ~/.ssh/cka_exam\n  IdentitiesOnly yes\n  StrictHostKeyChecking accept-new\n"
    home = hosts["terminal"]["guest_home"]
    write_guest("terminal", home+"/.ssh/config", ssh_config)
    combined = {"apiVersion":"v1","kind":"Config","clusters":[],"contexts":[],"users":[],"current-context":"exam-a"}
    for c in ("a","b"):
        cfg = yaml.safe_load(output(c+"-cp", "sudo", "cat", "/etc/kubernetes/admin.conf"))
        label = "exam-"+c
        combined["clusters"].append({"name":label,"cluster":cfg["clusters"][0]["cluster"]})
        combined["users"].append({"name":label,"user":cfg["users"][0]["user"]})
        combined["contexts"].append({"name":label,"context":{"cluster":label,"user":label}})
    write_guest("terminal", home+"/.kube/config", yaml.safe_dump(combined))
    output("terminal", "kubectl", "--context=exam-a", "get", "nodes")
    output("terminal", "kubectl", "--context=exam-b", "get", "nodes")
    output("terminal", "ssh", "-o", "BatchMode=yes", "b-worker", "true")
    guest("terminal", "bash", "-c", """cat >> ~/.bashrc <<'RC'
export KUBECONFIG="$HOME/.kube/config"
alias k=kubectl
source <(kubectl completion bash)
complete -o default -F __start_kubectl k
RC
""")

def destroy():
    if not LIMA.exists():
        return
    for n in reversed(MACHINES):
        if (LIMA / name(n)).exists():
            lima("stop", "--force", name(n), check=False)
            lima("delete", "--force", name(n))
    (STATE / "lab.json").unlink(missing_ok=True)

def mark_dirty():
    m = manifest()
    if not m["clean"]:
        raise RuntimeError("Lab already used. Run cka reset before a new exam.")
    m["clean"] = False
    (STATE / "lab.json").write_text(json.dumps(m, indent=2))

def shell():
    lima("shell", "--workdir=/tmp", name("terminal"), "bash", "-lc", 'cd ~/exam && exec bash -i')

# v0.3: deployment dispatch. The original Lima implementation above remains intact.
def is_kvm():
    return os.environ.get("CKA_BACKEND") == "kvm"

_lima_guest, _lima_copy, _lima_provision = guest, lima, provision
_lima_destroy, _lima_shell, _lima_doctor = destroy, shell, doctor

def guest(node, *args, **kwargs):
    if is_kvm():
        from . import kvm
        return kvm.guest(node, *args, **kwargs)
    return _lima_guest(node, *args, **kwargs)

def lima(*args, **kwargs):
    if is_kvm():
        # Compatibility adapter for the shared cache's existing file transfer API.
        # No Lima commands, host SSH or arbitrary machines allowed.
        from . import kvm
        if len(args)==3 and args[0]=="copy":
            return kvm.copy(args[1],args[2],**kwargs)
        raise RuntimeError("Lima command unavailable on KVM backend")
    return _lima_copy(*args, **kwargs)

def provision():
    if is_kvm():
        from . import kvm
        return kvm.provision()
    return _lima_provision()

def destroy():
    if is_kvm():
        from . import kvm
        return kvm.destroy()
    return _lima_destroy()

def shell():
    if is_kvm():
        from . import kvm
        return kvm.shell()
    return _lima_shell()

def doctor():
    if is_kvm():
        from . import kvm
        return kvm.doctor()
    return _lima_doctor()
