# Local CKA Simulator — v0.4.0

## v0.4.0 exam realism upgrade

The bank now contains 143 original objectives (108 retained + 35 advanced). See [CKA-BANK-V3.md](CKA-BANK-V3.md) for profiles, validation and limitations. The standard profile excludes unvalidated infrastructure-heavy tasks; `--profile full` opts into them. Older figures and bank-v2 examples below describe the prior version.


A free, independent, performance-based practice environment for the Certified
Kubernetes Administrator (CKA) examination. Practice on real Kubernetes clusters,
not a mock API, Kubernetes-in-Docker cluster, or an existing production lab.

The simulator provides **108 original objectives**, randomized domain-weighted
17-task exams, adaptive study, partial-credit grading, and a persistent local
history. The same examination engine runs on either of two deployment backends:

| Backend | Host | Virtualization | Guest OS |
|---|---|---|---|
| Lima | Apple Silicon macOS | Apple Virtualization (VZ) | Ubuntu 24.04 ARM64 |
| Docker Compose | Linux x86-64 | Hardware-accelerated QEMU/KVM | Ubuntu 24.04 AMD64 |

No cloud account, paid software, subscription, or existing Kubernetes cluster is
required. This is an independent training project, not an official CNCF/Linux
Foundation exam, exam dump, or guarantee of a passing examination score.

## Quick start

Clone or download this repository. Use a separate checkout from existing
Kubernetes infrastructure and never run the simulator against a production
kubeconfig. Choose **one** backend on each host.

### Apple Silicon macOS (Lima)

Requirements: Apple Silicon, Homebrew, reasonably current macOS and Lima with
Apple VZ support, Internet access, and adequate RAM/storage (see below).
Do not run the native Mac simulator as root.

From the repository directory:

```bash
./install.sh
brew install skopeo
source .venv/bin/activate
python -m cka doctor
python -m cka provision
```

The first provision downloads the guest image, creates five VMs, initializes
two clusters with kubeadm, and prepares the examination terminal. Subsequent
native Mac commands use the project-specific Lima home; they do not operate
on unrelated Lima instances. Keep the machine awake during timed sessions.

### Linux AMD64 (Docker Compose/KVM)

Requirements: Linux x86-64, Docker Engine with Compose, Intel VT-x or AMD-V,
working hardware virtualization, and accessible `/dev/kvm` and `/dev/net/tun`.
No host Python, Ansible, kubectl, Lima, or QEMU package installation is needed;
those dependencies used by the management service are included in its image.

Check the host:

```bash
uname -m
ls -l /dev/kvm /dev/net/tun
docker compose version
```

From the repository directory, create two dedicated private directories.
The defaults below assume fast writable storage under `/srv/appdata` and
bulk storage under `/srv/storage/containers`. Adjust them for your host.

```bash
sudo install -d -m 0700 /srv/appdata/cka-simulator
sudo install -d -m 0700 /srv/storage/containers/cka-simulator
cp -n deploy/kvm/env.example .env
```

If using other paths, set `CKA_FAST_DIR` and `CKA_BULK_DIR` in `.env` before
deployment, and create those directories instead. Do not bind-mount an entire
shared storage directory, home directory, or existing lab state.

```bash
docker compose config -q
docker compose up -d --build
docker compose exec simulator cka doctor
docker compose exec simulator cka provision
```

Use sudo for Docker commands if your account requires it. The management
container runs as root inside its own namespace and creates root-owned state.

The first provision prepares a reusable, clean five-VM baseline. It can take
several minutes or longer depending on downloads, CPU and disk performance.
Wait for both clusters to be ready before starting a session.

## Take an exam

Use two terminal windows. On a remote Linux server, open two SSH sessions to
the same host and change to the same repository directory in each.

**Terminal 1 — question panel, timer and grading:**

| macOS (activate .venv first) | Linux (Compose) |
|---|---|
| `python -m cka start --mode exam` | `docker compose exec simulator cka start --mode exam` |

Wait for the question panel. The clock starts after the selected fixtures have
been prepared.

**Terminal 2 — candidate Linux shell:**

| macOS | Linux |
|---|---|
| `python -m cka shell` | `docker compose exec simulator cka shell` |

On macOS, activate the same virtual environment in this second terminal.
The candidate shell is inside the dedicated Ubuntu VM, with bash completion,
kubectl, Helm, Vim, jq and SSH aliases. Follow the context and namespace printed
for each task:

```bash
kubectl config get-contexts
kubectl config use-context exam-a
kubectl get nodes
ssh a-cp
```

Available contexts are `exam-a` and `exam-b`. Node SSH aliases are `a-cp`,
`a-worker`, `b-cp`, and `b-worker`. The shell starts in `~/exam`; sudo is
available within the disposable guests.

### Modes

| Mode | Time limit | Assistance | Scoring |
|---|---|---|---|
| Study | Untimed | Hints and solutions; adaptive selection | On demand or final |
| Practice | Untimed by default | Hints, solutions after checking | On demand or final |
| Exam | 120 minutes | No hints or solutions in panel | Final only |

Use `start --mode study`, `start --mode practice`, or
`start --mode practice --minutes 60` with the appropriate command prefix.

Study mode emphasizes missed and unseen objectives using completed,
non-provisional history. Exam mode samples independently of past scores.
A fixed `--seed 271828` gives reproducible exam selection and parameters; adaptive
study additionally depends on history. `--legacy` selects the original bank.
Do not preview a seed that you intend to use for a blind exam.

### Question panel controls

| Key | Action |
|---|---|
| n / p | Next / previous question |
| f | Flag for review |
| d | Mark done (self-reported) |
| h | Hint (study/practice) |
| g | Check current question (study/practice) |
| s twice | Confirm final submission |
| q | Leave panel; preserve progress and deadline |

Follow the shortcuts displayed by your installed version. The timer persists
if the UI is closed; exiting the panel does not pause it. If the deadline
expires while the panel is closed, the run may expire without a score.
Do not continue modifying resources after final submission begins.

### Results and progress

Run these commands with `python -m cka` on macOS or
`docker compose exec simulator cka` on Linux:

| Command suffix | Purpose |
|---|---|
| `status` | Current session state |
| `resume` | Reopen the current question panel |
| `review` | Latest completed result and solutions |
| `review --id 1` | Review a particular session |
| `history` | Previous examination results |
| `bank` | Objective counts and domain weights |
| `question-history` | Per-objective performance and coverage |

Each completed exam has weighted partial credit, criterion-level outcomes,
a domain breakdown and explanations. The practice passing benchmark is 66/100.
Grading examines selected live API/VM state, not the candidate's command
transcript. Unexpected infrastructure failures can make a score provisional.

## Reset, stop, and update

Reset discards candidate changes and abandons an active session if necessary.
Submit the exam first if you want a recorded score. Exam history and reusable
caches remain intact.

**macOS:**

```bash
python -m cka reset --yes
python -m cka destroy --yes
```

Run reset to prepare a fresh lab, or destroy to remove the five exam VMs
and reclaim VM storage. The Lima backend recreates and provisions the guests;
it does not currently use the KVM prepared-baseline mechanism.

**Linux:**

```bash
docker compose exec simulator cka reset --yes
```

To shut down the simulator entirely:

```bash
docker compose exec simulator cka destroy --yes
docker compose down
```

On the next launch, run `docker compose up -d`, then `cka provision` via
Compose. If an interrupted deployment left old VM disks, use reset instead.
Do not stop/recreate the management container with live QEMU VMs unless you
have already stopped/destroyed the disposable lab. Container termination
interrupts the VMs, but does not delete separately mounted history or baselines.

To update from Git, shut down the lab gracefully, pull the source changes and
rebuild the management image using `docker compose up -d --build`. The source
is baked into the image, not bind-mounted. A change to fingerprinted inputs
may require a new prepared baseline. Do not automatically relabel old baselines:
only migrate one when an audited change affects host-only logic and leaves
the prepared guest contents compatible.

## Curriculum coverage

The bank targets CKA v1.37. The weights below match the published curriculum.
The 108 objectives comprise 17 original bank tasks and 91 additional tasks.

| Domain | Objective pool | Tasks per exam | Exam points |
|---|---:|---:|---:|
| Cluster architecture, installation and configuration | 27 | 4 | 25 |
| Workloads and scheduling | 18 | 3 | 15 |
| Services and networking | 21 | 4 | 20 |
| Storage | 11 | 2 | 10 |
| Troubleshooting | 31 | 4 | 30 |
| **Total** | **108** | **17** | **100** |

Each exam samples distinct objectives within the domain constraints and
excludes incompatible node-fault combinations. Stable objective IDs support
progress tracking; displayed question numbers are per-session. Existing legacy
exam results remain readable.

Exercises include RBAC, PKI, CRDs, Helm, Kustomize, kubeadm configuration,
scheduling, rollouts, NetworkPolicy, Gateway API, Ingress, Service routing,
PV/PVC binding, storage classes, workload faults and node-level troubleshooting.

**Scope:** Not every official exam competency is fully simulated. Some Gateway
API, Ingress, LoadBalancer, CSI and HA/upgrade tasks grade API/configuration
state rather than working external traffic or a real multi-control-plane
upgrade. Metrics Server is not required for the HPA configuration exercises.
Full operator installation, HA failover, version upgrades, etcd disaster
recovery and live validation of every grader remain future work.

There is no official proctoring or documentation allowlist. For realistic
exam practice, do not use AI, read the source answers, or consult unsupported
materials during a blind timed mock.

See [CKA-BANK-V2.md](CKA-BANK-V2.md) for bank and scoring internals.

## Architecture and resources

Both backends use the same topology, Kubernetes provisioning, question
engine and SQLite schema.

```text
Host: cka CLI + Textual + SQLite + shared Ansible
  Lima/VZ on macOS OR Compose/QEMU/KVM on Linux
    cka-terminal  (candidate shell, kubectl, Helm, SSH)
       ├── exam-a → cka-a-cp + cka-a-worker
       └── exam-b → cka-b-cp + cka-b-worker
```

| Virtual machine | vCPU | RAM | Virtual disk |
|---|---:|---:|---:|
| cka-terminal | 2 | 2 GiB | 25 GiB |
| cka-a-cp | 2 | 4 GiB | 25 GiB |
| cka-a-worker | 2 | 3 GiB | 25 GiB |
| cka-b-cp | 2 | 4 GiB | 25 GiB |
| cka-b-worker | 2 | 3 GiB | 25 GiB |
| **Total** | **10** | **16 GiB** | **125 GiB sparse capacity** |

Recommended host RAM is 32 GiB (16 GiB is allocated to guests, plus host and
hypervisor overhead). Plan for approximately 60 GiB or more available disk
space initially across the relevant storage locations; actual usage varies.
The virtual disk capacity is not the allocated physical size.

The default Kubernetes minor version is 1.37, with containerd and Calico.
Versions are controlled by project configuration and provisioning. Package
patch versions may resolve independently on the two platforms; this is not
a bit-for-bit frozen VM image.

### Linux fast-reset design

One management container launches **five actual QEMU/KVM VMs**. Hardware
acceleration is mandatory. QEMU TAP interfaces connect to a private bridge
inside that container's network namespace, providing NATed IPv4 egress.
Guest IPv4 addresses are on 192.168.247.0/24; they are not published on the
physical LAN.

Storage is split between two configurable bind mounts:

| Host path (default) | Contents |
|---|---|
| `/srv/appdata/cka-simulator` | Active QCOW2 overlays, SQLite, guest SSH state, inventory |
| `/srv/storage/containers/cka-simulator` | Ubuntu cloud image, prepared VM base images, AMD64 image archives, cached manifests |

All five guests are initially provisioned, validated, and gracefully powered
off before the full prepared disks are captured on bulk storage. Fresh writable
QCOW2 overlays are subsequently created on the fast filesystem from those
prepared disks. The base set is reused when compatible with the configuration
fingerprint and age policy (30 days based on the readiness manifest timestamp).
The post-boot API readiness retry waits for the control planes before checking
node readiness and CoreDNS.

The cold-provisioning guard requires at least 22 GiB free on writable storage;
this is a minimum, not a maximum or guarantee. Overlay growth is not capped
by that guard. Monitor `df -h` and `du -sh` on the configured data paths.

### Observed Linux benchmark

On December 30, 2026, the complete warm reset on an Intel i7-7700 host with about
30 GiB usable RAM, NVMe writable storage and HDD/ZFS bulk storage completed in
**65.719 seconds**. It recreated all five overlays, waited for both APIs and
successfully validated both clusters, without rerunning Ansible or downloading
images.

The initial prepared baseline occupied approximately **13 GiB** on bulk
storage. The measured writable state after initial use was **310 MiB**. These
are observations from that host, not guaranteed performance, minimum space
requirements or maximum overlay growth.

## Image cache and personal history

### Container image cache

Both backends maintain a persistent, reusable cache of container image
archives. The Mac's original ARM64 archive location is retained at
`cache/images/`. The KVM backend uses `cache/images/amd64/` inside its
bulk bind mount. Native images are not interchangeable merely because the
registry tag is the same.

Use your backend's command prefix to manage the archive cache:

```text
cka cache status
cka cache warm
cka cache clear
```

Warm requires a running provisioned lab. Clear removes regenerable image
archives, not the exam database, prepared VM disks or Ubuntu cloud-image
cache. Subsequent operations can refill the image cache. Older prepared
baseline directories consume bulk storage; remove them manually only after
destroying the exam VMs and confirming no backing references remain.

### History backup and cross-platform migration

The SQLite database is architecture-independent. Sessions, scores, objective
history and saved plans remain local. They do not synchronize automatically
between multiple installations.

| Backend | Database path |
|---|---|
| macOS | `.state/results.sqlite3` in repository |
| Linux | `$CKA_FAST_DIR/results.sqlite3` |

Close/submit every active session before backup or migration. On macOS, use
SQLite's consistent backup command:

```bash
sqlite3 .state/results.sqlite3 '.backup /tmp/cka-history.sqlite3'
```

Transfer that file privately to the destination. Before creating the first
lab on Linux (or after gracefully destroying its simulator VMs and stopping
the Compose service), install it into the fast-storage root **only if there
is no destination history**:

```bash
# Adjust CKA_FAST_DIR if your installation uses a different path.
CKA_FAST_DIR=/srv/appdata/cka-simulator
sudo test ! -e "$CKA_FAST_DIR/results.sqlite3" &&
  sudo install -o root -g root -m 0600 /tmp/cka-history.sqlite3 \
    "$CKA_FAST_DIR/results.sqlite3"
```

If a destination database already exists, back it up and decide whether to
keep it before replacing anything. There is no automatic history merge.

Only transfer the SQLite backup. Never copy platform-specific VM disks,
SSH keys, inventory, guest kubeconfigs or ARM64 cache archives to an AMD64
installation. Keep independent backups of history and do not commit any state,
credentials, .env files, disk images or caches to Git.

## Isolation and networking

- Host kubectl and host Kubernetes credentials are not used. Grading and
  provisioning use explicitly scoped simulator guest connections.
- Lima uses a private `LIMA_HOME` under the project, no imported host SSH
  agent or automatic service forwarding. Keep the working private-network
  configuration in `config.yaml`. If guest-to-guest SSH is unavailable,
  diagnose Lima networking before provisioning; supported managed networking
  options depend on the Lima version and the installed source. The optional
  `shared` network requires a properly configured socket_vmnet helper.
- Compose maps `/dev/kvm` and `/dev/net/tun`, adds NET_ADMIN in its private
  namespace and mounts only the two configured data directories. It does
  not use privileged mode, host networking, host Docker socket access or
  published ports. It blocks common private/link-local destinations on the
  guest uplink. Public IPv4 egress is needed for provisioning; set permitted
  public DNS resolvers in `CKA_GUEST_DNS` when needed.
- No physical VLAN, host storage topology, existing containers or external
  Kubernetes cluster should be changed by the simulator.

This is a trusted-user training environment, **not a hardened multi-tenant
sandbox** for hostile guests or untrusted workloads.

## Repository layout

```text
cka-simulator/
  install.sh             Native Mac installer
  pyproject.toml         Python dependencies and CLI
  config.yaml            Kubernetes and Lima settings
  compose.yaml           Linux KVM management service
  deploy/kvm/            Dockerfile and example environment
  ansible/               Shared guest provisioning
  cka/
    cli.py               Common CLI and review
    lab.py               Shared lifecycle/guest interface and Lima backend
    kvm.py               QEMU/KVM backend and prepared baselines
    imagecache.py        Common cache handling
    kvm_cache.py         AMD64 Skopeo cache
    questions.py         Original questions
    bank_v2.py           Expanded objective bank
    history_v2.py        Adaptive history
    session.py           SQLite persistence and timers
    ui.py                Textual interface
  tests/                 Offline unit and smoke tests
  CKA-BANK-V2.md          Question bank details
  CKA-KVM.md              KVM implementation details
  .state/                Generated local state (gitignored)
  cache/                 Regenerable local cache (gitignored)
```

## Testing and troubleshooting

**macOS (inside the virtual environment):**

```bash
python -m unittest discover -s tests -v
python -m cka bank
```

**Linux (inside the running management container):**

```bash
docker compose exec simulator python -m unittest discover -s tests -p test_kvm_backend.py -v
docker compose exec simulator cka bank
docker compose exec simulator cka doctor
```

Use `docker compose exec -T simulator ...` when feeding a script via stdin,
but keep normal TTY allocation for the interactive question panel and shell.

For native Lima diagnostics:

```bash
LIMA_HOME="$PWD/.state/lima" limactl list
```

For KVM diagnostics, check guest serial logs in
`$CKA_FAST_DIR/kvm-vms/cka-*/serial.log`. If a reset fails, capture the exact
error and relevant logs. Never remove or modify an active QCOW2 backing file.
If provisioning was interrupted, use the simulator's reset or destroy commands
rather than manipulating individual live VM files.

### Validation status (December 30, 2026)

- macOS: provisioning and scored examination workflow exercised on Apple Silicon.
- Linux: initial five-VM hardware-accelerated provisioning, SSH/NAT, AMD64 image
  caching, both clusters, study mode, prepared baseline, API readiness fix and
  warm reset exercised on an actual Linux KVM host.
- Offline development suite: 31 tests passed, one Textual UI test skipped due
  to unavailable dependency in the development environment.
- A complete scored Linux mock exam and live qualification of every expanded
  question/grader have not yet been established. History preservation should
  be confirmed with the history command after deployment/migration.

This README supersedes initial release-specific validation notes in the
older design documents.

## References

- [CNCF CKA curriculum](https://github.com/cncf/curriculum/tree/main/cka)
- [Linux Foundation CKA certification](https://training.linuxfoundation.org/training/certified-kubernetes-administrator-cka/)
- [Kubernetes documentation](https://kubernetes.io/docs/)
- [Lima documentation](https://lima-vm.io/docs/)
- [QEMU documentation](https://www.qemu.org/docs/master/)
- [Docker Compose documentation](https://docs.docker.com/compose/)
