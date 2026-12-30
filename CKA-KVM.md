# CKA simulator v0.3.0 — Linux AMD64 Compose/KVM
Same exam bank, grader, SQLite and Ansible as the Mac deployment. Five actual
Ubuntu 24.04 AMD64 VMs run in one QEMU management container (not five Kubernetes
containers). KVM is mandatory; no emulation fallback. No host network, exposed
ports, Docker socket, privileged container, host mounts other than two explicit
data directories, or changes to the existing Kubernetes lab.

## Constitution — first deployment
Apply the upgrade to the working **v0.2.0** repository on the Mac and commit the
source changes to Git. Clone/pull that repository on Constitution. Do not copy
the Mac's .state/lima or native ARM64 image archives.

On Constitution, in the cloned repository:
```sh
sudo install -d -m 0700 /srv/appdata/cka-simulator
sudo install -d -m 0700 /srv/storage/containers/cka-simulator
cp -n deploy/kvm/env.example .env
docker compose config -q
docker compose up -d --build
docker compose exec simulator cka doctor
docker compose exec simulator cka provision
```
Use sudo for Docker commands if your account requires it. Use a **dedicated,
empty** pair of directories, never an existing shared data directory. The
Compose image runs as root inside its own namespace and writes root-owned data.
On other hosts override CKA_FAST_DIR and CKA_BULK_DIR in .env. The mount points
inside the container remain fixed. No host QEMU/Ansible/Python installation.
Kubernetes package patch versions are resolved independently during the initial provisioning; the shared minor version and curriculum are unchanged. Guest DNS defaults to public IPv4 resolvers; use permitted public DNS servers
via CKA_GUEST_DNS if required by the network.

The first run downloads and verifies the Ubuntu cloud image against the upstream
HTTPS SHA256SUMS, boots five guests, runs shared Ansible, verifies both clusters,
shuts all five down gracefully, flattens the complete prepared disks to HDD, and
reboots them with fresh overlays on NVMe. Subsequent resets use the prepared
baseline if its configuration fingerprint and 30-day age permit. No live
snapshot is taken. Baselines retain guest SSH keys and Kubernetes PKI, and
must remain private. Older fingerprint directories remain on HDD; delete them
manually only after destroying the lab and confirming no backing references.
The base image and AMD64 Skopeo archives live under the bulk bind mount.
ARM64 caches on the Mac remain at their existing paths and are not migrated.

## Daily use (two SSH terminals)
```sh
docker compose exec simulator cka start --mode exam
# second SSH session, same checkout:
docker compose exec simulator cka shell
# after submit:
docker compose exec simulator cka review
docker compose exec simulator cka reset --yes
```
Use `cka start --mode study` or `--mode practice` for existing modes.
History and adaptive sampling are unchanged. To stop:
```sh
docker compose exec simulator cka destroy --yes
docker compose down
```
Do not call compose down mid-exam: it terminates the QEMU processes and the
existing timer continues. After accidental container termination, use reset
to discard the interrupted writable disks and start over. The SQLite history
and reusable base images remain. Rebuild the Compose image after source changes.

## Storage/backup
- NVMe: .state equivalent including SQLite, keys, five sparse writable overlays.
  16 GiB guest memory and 10 vCPUs. Each virtual disk is 25 GiB. The first
  provision requires at least 22 GiB free, but actual peak/overlay growth is not
  capped; monitor with df -h and du -sh. If space runs low, destroy and choose
  a bigger writable path (HDD is slower but valid). Never use a full filesystem.
- HDD: cloud image, prepared base sets and cache/images/amd64. Existing
  `cka cache status/warm/clear` operates on the AMD64 archives only.
- Copy history between platforms only when no session is running. For example,
  with CLI closed on Mac, `sqlite3 .state/results.sqlite3 ".backup /tmp/cka-history.sqlite3"`.
  Transfer to Constitution privately and, while its simulator is stopped,
  install it as /srv/appdata/cka-simulator/results.sqlite3 **only if no
  destination history exists**. Do not merge/overwrite DBs automatically.
  Never commit keys, state, image archives, or history. Back up history off
  Constitution separately; the HDD pool is nonredundant.

## Networking and safety
All VMs attach to cka-br inside the management container's network namespace,
with stable addresses on 192.168.247.0/24 (not a physical VLAN). NAT permits
public IPv4 egress, blocks common private/link-local destinations on the
uplink, and isolates guest-to-container new connections. Guest-to-guest and
simulator-initiated SSH are permitted. The service uses NET_ADMIN plus the two
devices, not privileged mode. KVM guests and the management container are
not a security sandbox for untrusted adversarial code. A different container
route overlapping the exam subnet causes a refusal.

## Validation and troubleshooting
```sh
docker compose exec simulator python -m unittest discover -s tests -p test_kvm_backend.py -v
docker compose exec simulator cka bank
docker compose exec simulator cka doctor
```
After provision verify shell can reach both contexts and run a blind mock.
Serial logs: /srv/appdata/cka-simulator/kvm-vms/cka-*/serial.log.
If initial provision fails, save the exact error and logs, use cka destroy
or reset; do not manually remove a live QCOW2 disk. 
This release is offline-tested only until live validation on Constitution.
The Mac native CLI continues to use Lima without environment settings.
