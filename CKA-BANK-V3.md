# CKA simulator v0.4.0 — exam realism bank v3

This release adds 35 original advanced objectives to the existing 108, for 143 total.
No actual exam questions, exam dumps, or third-party practice scripts are included.
The public practice repository was used only for comparing exercise structure.

## Profiles

* `standard` (default): 127 objectives, including 19 new ones. No newly introduced
  external component downloads or control-plane outages. Existing v2 node faults
  are still eligible. Five advanced, eight intermediate, four foundational questions.
* `full`: all 143 objectives, including 16 new experimental scenarios with new
  components, CNI and DNS disruption, maintenance, or control-plane outage. Use
  **study mode first** to validate the selected live fixtures on your platform.
* `v2`: unchanged 108-objective selection/fixture behavior. `--legacy`: original
  17-task exam. Existing version 2 and original plans/results remain readable.

All new exams are 17 questions, 100 points, with the original domain quotas
(25 / 15 / 20 / 10 / 30) and the existing 120-minute exam deadline. Seeded
selection is deterministic for exam/practice and persists the adaptive study
selection. Difficulty labels are our own design, not official CKA scoring.

```bash
cka bank
cka start --mode exam
cka start --mode study --profile full
cka start --mode practice --focus XW02
cka start --mode study --profile full --focus XT01
cka start --mode exam --profile v2
cka question-history
```

The optional focus selects one stable objective plus 16 other questions; it is
not a single-question session and cannot be used in exam mode. Reset between
sessions. On Linux prefix each command with `docker compose exec simulator`.
Use a second interactive terminal for `cka shell` (same prefix on Linux).

## New objectives

Architecture: XA01 CRD documentation discovery, XA02 RBAC identity repair,
XA03 conditional Helm template values, XA04 Kustomize image override, XA05 live
runtime inventory, XA06 persistent sysctl prerequisites, XA07 safe evacuation
(full), XA08 certificate expiry audit, XA09 CRI configuration discovery, XA10
short-lived bootstrap credentials, XA11 cert-manager issuance (full).

Workloads: XW01 functional logging sidecar, XW02 calculate requests/limits from
node allocatable resources, XW03 discover relative priority, XW04 HPA behavior
and live metrics (full), XW05 targeted resources without altering existing
requests, XW06 live container usage report (full).

Networking: XN01 least-privilege policy and positive/negative HTTP probes,
XN02 functional NodePort, XN03 functional Ingress (full), XN04 functional
Gateway API (full), XN05 migration from Ingress to Gateway API (full),
XN06 functional TLS protocol restriction (full).

Storage: XS01 retained data recovery, XS02 dynamic provisioning (full),
XS03 default dynamic StorageClass (full), XS04 stale retained claim,
XS05 shared persistent read-only consumer.

Troubleshooting: XT01 API/etcd endpoint failure, XT02 API TLS path failure,
XT03 etcd listener failure, XT04 scheduler failure, XT05 worker CNI failure,
XT06 CoreDNS domain failure (all full); XT07 broken nginx configuration.

New domain totals: architecture 38; workloads 24; networking 27; storage 16;
troubleshooting 38. Stable old IDs/definitions unchanged. History recognizes
both bank versions. Grades check actual outcomes where feasible; XW05 assesses
end state rather than proving the exact command was used.

## Optional infrastructure and isolation

At most one distinct optional controller add-on is selected per exam.
Full-profile additions are created only for selected questions, before the
exam timer. Existing architecture-aware imagecache handles new image imports.
Pinned upstream source manifests: Metrics Server v0.8.0, local-path-provisioner
v0.0.32, cert-manager v1.19.2. Traefik OSS chart 39.0.0 is downloaded to the
disposable terminal, stored in the existing cache, rendered with Ingress and
Gateway providers, and applied only to exam-a. Traefik requires the pinned
existing Gateway API CRDs and uses NodePorts 30980/30981 only inside the
exam network. Add-on manifests/chart are cached in `cache/v4-addons/`.
Clear that directory manually only when no provisioning is in progress.
`cka cache clear` retains current semantics (image archives only).

The Metrics Server insecure kubelet TLS argument is intentionally restricted
to this disposable kubeadm environment with self-signed kubelet serving
certificates. Never copy that exception to a production cluster.
TLS tasks generate fresh self-signed certificates in the guest.

Control-plane/CNI/DNS fault questions exclusively reserve exam-b. Other tasks
in the same exam must use exam-a, preventing a broken API from affecting their
scores. Fault injection occurs after ordinary fixtures are staged. Reset the
disposable lab if a fixture cannot enter its intended failed state; do not
attempt the fixture against your normal Kubernetes context. No host networking,
physical lab, Lima configuration, Ansible or KVM runtime source is modified by
this upgrade; prepared baseline fingerprint is unchanged.

## Validation/known boundaries

Offline tests include manifest/plan construction, exact quotas, seeded
determinism, compatibility/old-plan recovery, SQLite history and selected
grading/preparation paths. They do not establish live addon, controller,
storage, TLS or fault behavior. Versions are pinned but not live-validated on
Kubernetes 1.37 for this project. First full-profile test should be a study
session. In case of fixture setup error, retain the seed/error, reset and use
standard or v2 profile. Some new standard fixtures also still need live smoke
tests. No score is official or guaranteed equivalent to the CKA.

Still deferred: actual multi-control-plane HA/failover, full kubeadm minor
upgrade/rejoin, actual etcd snapshot restoration, installation of a replacement
CNI/CRI on a fresh node, and genuine third-party Helm operator installation
by the candidate. The new cert-manager exercise uses an installed operator,
the Helm exercise renders a supplied conditional chart, and CNI exercise
repairs an existing Calico installation; these do not claim those deferred
competencies. The functional migration exercise targets HTTP; the TLS
exercise independently verifies actual TLS protocol negotiation.

## Targeted offline tests

```bash
python -m unittest discover -s tests -p 'test_bank_v3.py' -v
python -m cka bank
python -m cka question-history
```

On Mac, commit the installer-generated source changes, not cache or state.
On Constitution, end any active session and destroy only simulator VMs
before recreating the image/container to avoid an ungraceful guest shutdown.
The persistent state and reusable baseline are deliberately not removed.
