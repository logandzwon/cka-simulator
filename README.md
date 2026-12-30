# Local CKA Simulator — v0.2.0

A free, independent, performance-based CKA practice environment for an Apple Silicon
Mac. It uses **actual kubeadm clusters** in native Ubuntu ARM64 virtual machines, not
Kind, k3s, emulation or the existing home lab. All questions are original; this is
not an official CNCF/Linux Foundation examination or an exam dump.

## Install on macOS

Requirements: Apple Silicon (target: M2 Max, 64 GB RAM), macOS 13.5 or newer
(macOS 15 recommended), Homebrew, Internet access, and preferably 60+ GiB free
disk initially. The virtual disks are sparse but may grow to 125 GiB. The current
Lima release (2.3 or newer) is recommended. Do not run the simulator as root.
The packages, VM images, Kubernetes and container images are downloaded on first
use; no cloud account or subscription is required.

Download the ZIP from the conversation, then in Terminal:

```bash
mkdir -p ~/Documents/Lab
cd ~/Documents/Lab
# Don't overwrite an existing project. Pick a new directory if this exists.
test ! -e cka-simulator && unzip ~/Downloads/cka-simulator.zip
cd cka-simulator
./install.sh
source .venv/bin/activate
cka doctor
cka provision
```

Provisioning downloads Ubuntu, creates five VMs, runs the Ansible playbook,
joins both workers, waits for cluster readiness, and installs the terminal
kubeconfigs and node SSH aliases. The first run may take a while. Output from
Lima and Ansible is intentionally visible for troubleshooting.

## Start the first exam

**Mac terminal 1** (question panel, timer, marking, scoring):

```bash
cd ~/Documents/Lab/cka-simulator
source .venv/bin/activate
cka start --mode exam
```

This prepares the 17 task environments, preloads the workload images and injects
the worker fault *before* starting the 120-minute clock. Wait for the question
panel before opening terminal 2.

**Mac terminal 2** (candidate Ubuntu shell):

```bash
cd ~/Documents/Lab/cka-simulator
source .venv/bin/activate
cka shell
```

The shell opens inside the disposable Ubuntu terminal VM. It has kubectl, Helm,
Vim, jq, Bash completion, the task chart and SSH aliases. The Mac's actual
kubeconfig and home directory are not mounted. Work from this shell, not directly
on your Mac:

```bash
kubectl config get-contexts
kubectl config use-context exam-a
kubectl get nodes
ssh a-cp
# To leave a node: exit
# To return to the Mac: exit again
```

The other exam context is `exam-b`. Node aliases are `a-cp`, `a-worker`, `b-cp`,
and `b-worker`; sudo is available on the disposable nodes. Follow the context
printed in each task. The terminal starts in ~/exam.

In the panel, use the question list or keyboard shortcuts:

| Shortcut | Action |
|---|---|
| n / p | Next / previous question |
| f | Flag for review |
| d | Mark done (self-reported, not a live score) |
| h | Hint (study/practice only) |
| g | Check current question (study/practice only) |
| s twice | Confirm final submission |
| q | Leave panel, preserving timer and progress |

After submission, stop editing the exam cluster. The panel exits once grading
finishes. On the Mac:

```bash
cka review
cka history
cka review --id 1
```

The report shows weighted partial credit, a breakdown by domain, check-level
outcomes and model solutions. The simulator uses 66/100 as a practice passing
benchmark; this is not a prediction or guarantee of certification performance.
Checks are based on the live workload configuration/status, not a transcript of
the user's commands. Most questions accept equivalent results; a few deliberately
require a specific object name or explicit method specified in the prompt.
Unexpected API/SSH errors produce a **provisional** result, not a silently
authoritative pass/fail.

## Modes and lifecycle

| Mode | Time limit | Help | Scoring |
|---|---|---|---|
| study | None | Hint + solution | Immediate per question or final |
| practice | None by default; optional timer | Hints; solution after checking | Immediate or final |
| exam | 120 min | None in panel | Final only |

```bash
cka status
cka resume                       # restart panel; elapsed time is not reset
cka reset                        # confirms deletion of simulator VMs and rebuilds clean
cka start --mode study
# After submission / exit, reset before a different mode or seed:
cka reset --yes
cka start --mode practice --minutes 60
cka reset --yes
cka start --mode exam --seed 271828
cka destroy                      # confirms deletion; leaves SQLite scores/history
```

Reset is deliberately **destroy/recreate**, not a snapshot rollback, for the
first version. This takes time and downloads may recur (Lima caches base images).
It cannot reset an existing cluster or arbitrary Lima VM. An interrupted
provision or question setup requires reset. If grading is interrupted, partial
results remain in SQLite, but no completed score is issued; reset and retry.

The deadline and flags persist in SQLite. Leave the question panel open:
it initiates final grading automatically at timeout. A timer that expires while
the panel is closed is marked expired on resume, without retrospective grading.
Mac sleep does not pause elapsed wall-clock time. A timed practice question check
in progress at expiry can similarly invalidate the run. The timer is an honest
practice aid, **not a secure proctor**: it cannot prevent an already-open SSH
shell from editing resources or accessing external sources during grading.
For a realistic timed exam, stop typing as soon as time expires or submission
begins. Do not inspect the source question bank/answers or use AI; use only
permitted documentation if practicing under exam conditions. This version does
not provide a documentation allowlist or browser.

## Architecture / resource allocation

| VM (actual Lima name) | vCPU | RAM | Sparse disk |
|---|---:|---:|---:|
| cka-terminal | 2 | 2 GiB | 25 GiB |
| cka-a-cp | 2 | 4 GiB | 25 GiB |
| cka-a-worker | 2 | 3 GiB | 25 GiB |
| cka-b-cp | 2 | 4 GiB | 25 GiB |
| cka-b-worker | 2 | 3 GiB | 25 GiB |
| Total | 10 | 16 GiB | 125 GiB max |

Two independent single-control-plane clusters, each with its own worker and
stacked etcd. Cluster A contains the healthy task environments and broken
namespaced workloads. Cluster B contains the node-level fault and etcd task.
Both use containerd, Calico and kubeadm. The host grader uses private Lima
connections and explicit guest admin kubeconfig paths, not candidate shell
credentials. All VMs are native ARM64, with no host mounts, no imported
~/.ssh public keys or forwarded SSH agent, and no automatic service port
forwarding. Guest egress to the Internet/LAN is still possible; do not treat
this as a hardened multi-tenant security sandbox.

```text
Mac
  cka CLI + Textual + SQLite
  Ansible over private Lima SSH
  .state/lima (separate LIMA_HOME)
    cka-terminal --> exam-a --> a-cp + a-worker
                 --> exam-b --> b-cp + b-worker
```

The project never invokes host kubectl, reads ~/.kube/config, edits your GitOps
repositories, or issues commands to existing lab nodes. The only host packages
it installs are free Homebrew/Python dependencies. The private Lima home is
created beneath the project, not ~/.lima. Its deletion commands are limited to
five explicit simulator VM names. No LAN bridge or changes to the UniFi
configuration are required.

### Network notes

Default is Apple VZ NAT; nodes use the second NIC, examnet, with distinct private
addresses. Provisioning performs a guest-to-guest SSH reachability preflight
before initializing Kubernetes and verifies access to both APIs afterward.
No use of the LAN/VLAN ranges from your production lab. If a Mac/VZ release
does not provide guest-to-guest reachability, **do not proceed**. An optional
`network: shared` in config.yaml selects the Lima managed shared network
(socket_vmnet) instead. That requires installing the root-owned socket_vmnet
helper and configuring its limited sudoers permissions for the project-specific
LIMA_HOME following the official Lima managed-network instructions:
https://lima-vm.io/docs/config/network/managed/macos/
This optional system configuration is not performed automatically. After the
network is configured, run cka reset. No changes to your external Kubernetes
lab are needed.

To diagnose, from the project root (Mac), with the venv activated:

```bash
LIMA_HOME="$PWD/.state/lima" limactl list
LIMA_HOME="$PWD/.state/lima" limactl shell cka-a-cp sudo kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes -o wide
LIMA_HOME="$PWD/.state/lima" limactl shell cka-a-cp sudo journalctl -u kubelet -n 80 --no-pager
```

The second and third commands are **administrator diagnostics**; don't use them
to inspect the environment during a blind exam. Do not manually start or stop
an individual exam VM mid-session; DHCP addresses can change. Keep the Mac
awake while the session is running.

## First exam coverage

| Domain | Tasks | Points |
|---|---:|---:|
| Cluster architecture, installation/configuration | 4 | 25 |
| Workloads and scheduling | 3 | 15 |
| Services and networking | 4 | 20 |
| Storage | 2 | 10 |
| Troubleshooting | 4 | 30 |
| Total | 17 | 100 |

The source bank contains 17 task templates plus seeded variations of namespace,
names, replicas, ports, storage sizes, CPU targets, image errors and three
different kubelet faults. Reusing a seed regenerates the same tasks/faults.
Different seeds vary parameters, not the core competency mix; this is **one full
mock exam family**, not 100 individually authored questions. The initial exam
does not comprehensively assess every competency (including cluster upgrades,
Gateway API/controllers, Kustomize, dynamic CSI, etcd restore and HA control-plane
recovery). It checks NetworkPolicy and HPA configuration, not all runtime policy
flows or metrics behavior; the HPA task explicitly omits Metrics Server.
Expanding the bank is a subsequent step.

Versions default to Kubernetes 1.37 and Calico 3.33.0, matching the curriculum
target and compatibility matrix at creation time. Use config.yaml for version
changes, then reset. The Kubernetes patch and Ubuntu image are resolved at
provisioning time, so this version is reproducibly configured but not a
byte-for-byte identical frozen image.

Curriculum and reference links:
- https://github.com/cncf/curriculum/tree/main/cka
- https://training.linuxfoundation.org/training/certified-kubernetes-administrator-cka/
- https://v1-37.docs.kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/
- https://docs.tigera.io/calico/latest/getting-started/kubernetes/requirements
- https://lima-vm.io/docs/config/network/vznat/

## Repository and tests

```text
cka-simulator/
  install.sh           Homebrew + Python virtual environment
  pyproject.toml       dependencies, cka command
  config.yaml          versions, VM networking mode
  ansible/
    prepare.yml        OS/runtime/bootstrap/worker join
    ansible.cfg       private inventory execution settings
  cka/
    cli.py             orchestration and command-line entry point
    lab.py             private Lima lifecycle, kubeconfig, cluster calls
    questions.py       original tasks, seeded setup, checks and solutions
    session.py         SQLite persistence, timer and grading
    ui.py              Textual question panel
  tests/               offline unit and headless UI smoke tests
  .state/              created locally; private VMs, generated inventory, database
```

After installation:
```bash
python -m unittest discover -s tests -v
ansible-playbook --syntax-check -i localhost, ansible/prepare.yml
```

Development validation: Python compilation, deterministic task weighting and
seed variation, mocked state grading and error handling, session timing,
progress persistence, isolation guards, headless Textual navigation, and
Ansible syntax. These have been tested in a Linux development workspace.
Actual Apple VZ provisioning, Kubernetes package downloads, Calico connectivity,
fault injection and every live scoring path have **not yet been exercised on
your Mac**. Treat this as the initial implementation, not an end-to-end
qualified production release. The first live smoke test is cka provision,
followed by a study session; record any exact error for targeted fixes.

All generated lab state is gitignored. You can initialize your own Git repository
after extracting; do not commit .state, guest admin credentials, SSH keys or
SQLite results if you later publish the project.

## Portable container image cache

`cache/images/` is a local, regenerable ARM64 image archive cache outside
`.state/lima/`. Git ignores the entire cache directory. It is **not** needed
to clone or install this repository. Do not commit archives, VM disks,
credentials or exam history.

```bash
cka cache status
cka cache warm      # save required images from running simulator nodes
cka cache clear     # removes only local image archives (asks for confirmation)
cka cache clear --yes
cka provision       # automatically fills a missing cache and imports images
cka reset           # retains the cache across VM recreation
cka destroy         # retains cache and SQLite history
```

If the console entry point causes import problems, use `python -m cka` from
the project root instead. Normal provisioning fills missing images once, then
imports the verified local archives into the remaining simulator nodes.
`cka cache warm` uses an already provisioned or partially provisioned set of
four running nodes; for a clean clone or after destruction, just run provision.
It uses the installed kubeadm version, the configured Calico version, the
runtime sandbox image, and the exam workload images. Image downloads use
the original registry references, not arbitrary third-party mirrors.
Cache hits are keyed by image reference/platform and verified with SHA-256
before import. Tags remain pinned to the cached content until cache clear;
clear the cache if you deliberately need a refreshed mutable tag. Kubernetes
and Calico releases use versioned references. Container image archives are
not a substitute for upstream signatures or a content-digest lockfile.

Ansible installs the runtime first, invokes the cache step on the Mac, then
initializes kubeadm at its installed patch version. Images imported into
containerd's k8s.io namespace can satisfy kubeadm and kubelet's IfNotPresent
pull policy. Exam setup reuses the same cache instead of forcing a network
pull on every node.

The cache does not make the entire installation air-gapped: Ubuntu base images,
APT repositories, Helm and the pinned Calico manifest still have their normal
download requirements. It also does not clear the separate Lima base-image
download cache or the disks of running VMs. No services in the external
Kubernetes lab are used.

If provisioning is interrupted, retain the VMs and cache rather than resetting
immediately. Once base configuration is complete, the Ansible
`Prime and distribute simulator container images` task can be used as the
resume point, followed by the normal cluster and exam-terminal setup.
