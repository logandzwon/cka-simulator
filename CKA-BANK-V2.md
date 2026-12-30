# CKA simulator bank v2
Independent, original exercises. This is not a reproduction of official exam questions.

## Use
Run inside your existing simulator repository with its virtual environment activated.
```sh
python -m cka bank
python -m cka history
python -m cka question-history
python -m cka reset --yes
python -m cka start --mode exam
```
Use the second terminal's existing `python -m cka shell` workflow. The timer starts
after fixture provisioning and stays at 120 minutes in exam mode. To practice with
hints and checks, use `--mode practice`; use `--mode study` for answers and adaptive
sampling. All modes still sample 17 tasks with the exact official domain weights.
`start --mode exam --seed 12345` repeats the same objective selection and parameter
values. Study selections use current history and are persisted; they can differ
for the same seed if history changes. `start --legacy` runs the original bank.
Do not preview questions for a seed you plan to use in a blind exam.

## What is included
108 objectives (17 original bank tasks + 91 additional tasks).
CNCF CKA v1.37 published curriculum, source: https://github.com/cncf/curriculum/blob/main/cka/README.md
and https://github.com/cncf/curriculum/blob/main/CKA_Curriculum_v1.37.pdf
(verified December 29, 2026).

| Domain | Objective pool | Exam points |
| --- | ---: | ---: |
| Architecture | 27 | 25 |
| Workloads | 18 | 15 |
| Networking | 21 | 20 |
| Storage | 11 | 10 |
| Troubleshooting | 31 | 30 |

Question IDs Lxx/Axx/Wxx/Nxx/Sxx/Txx are stable objective IDs; randomized Qxx
are only per-exam navigation labels. Exams sample uniformly within domains except
for excluding incompatible node-level tasks. Study weights prior misses and
unseen objectives, using completed non-provisional sessions only. Old Qxx
results map to Lxx. No telemetry leaves your Mac. The bank does not record
intermediate hint usage or time per question. Each successful submission records
individual criteria, the objective ID, prompt, solution and context.

Fixtures use separate generated namespaces and explicitly scoped
exam-a / exam-b helpers. Node-level fault injection happens after healthy
fixtures are ready. The existing ARM64 VMs, Skopeo archive cache, database,
and Ansible provisioning are not replaced. Only nginx and busybox cache entries
are needed for new workload fixtures; selected Gateway tasks download the pinned
Gateway API standard-channel CRDs once into cache/ (no new controller images).
The image cache's existing clear command clears image archives, not this small
CRD file. Delete cache/gateway-api-v1.4.1.yaml separately to regenerate it.

## Boundaries
- Gateway API, Ingress, LoadBalancer, CSI driver registration and HA/upgrade
  configuration tasks explicitly assess API/configuration, not real external
  traffic, storage provisioning, or an actual multi-control-plane upgrade.
- Full operator installation, real HA failover, actual Kubernetes minor-version
  upgrades and etcd disaster recovery need additional isolated infrastructure
  and are not claimed as complete coverage. Metrics-server is not added; HPA
  configuration remains assessed. NetworkPolicy checks inspect policy rules;
  not all tasks do traffic probes.
- Criteria are evaluated from Kubernetes API state, node state or selected
  command output. Some tasks require a particular resource name, manifest field
  or configuration file as specified. Not every possible equivalent solution
  is recognized. Missing candidate objects should lose points; unexpected API
  failures produce provisional grades. Grading is not official CKA scoring.
- Only offline smoke tests were possible when creating this upgrade; run the
  first selected mock on the Mac to validate live fixture setup and controller
  behavior. If provisioning a task fails, keep its seed and exact error; the
  timer has not started and the old results DB is unaffected. Reset before retry.
- Existing cache/new CRD cache, VM disks, and SQLite history are local artifacts;
  do not commit them to Git. Commit the source modules, tests, and this README
  along with your existing project if you want portability. Your new bank
  requires the existing imagecache module; no new Python dependency.

## Targeted smoke tests
```sh
python -m unittest discover -s tests -p 'test_bank_v2.py' -v
python -m cka bank
python -m cka history
python -m cka question-history
```
For the original full suite:
```sh
python -m unittest discover -s tests -v
```
Keep the upgrade installer output showing the backup directory in .state/upgrade-backups/.
The installer refuses active sessions or unexpected source anchors instead
of replacing locally edited files. It modifies only cka/cli.py, cka/session.py,
cka/ui.py and adds two modules, a test file, and this document. The SQLite
migration adds an independent session_plans table on the first CLI DB access;
it never deletes or rewrites earlier results. Keep the new modules and table
if you want to review/resume v2 sessions.
