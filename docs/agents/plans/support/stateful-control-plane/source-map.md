# Source map and baseline limitations

## Review basis

Repository: `wtcross/hfcache`. Planning baseline:
`2488e71025eba5e3e2c9015fa46676148e17dcf3` on main, observed 2026-11-10.
The earlier architectural response used a different snapshot; these plans use the
current planning-preservation rules instead. The current selector at this baseline
has no active plan. Read the actual checkout again before activation.

Repository files were inspected through the live GitHub connector. A container clone
attempt could not resolve the GitHub host, so no local full checkout or application
gate was available during bundle preparation. The packaging validation is limited
to the new plan files and their internal structure. It is not a repository test run.

The supplied generic `AGENT-WORKFLOW-BOOTSTRAP.md` is background guidance on progressive
loading and plan/task ownership. Its instruction to adapt to the existing repository
rather than create a competing system is followed here. It is not an instruction to
install a new workflow, replace the current selector or delete retained history.

## Current repository policy sources

The following are pinned review references. Revalidate the corresponding local files
before changing them; do not load the full history by default.

| ID | Reference | Why it matters |
| --- | --- | --- |
| R1 | [AGENTS.md](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/AGENTS.md) | Progressive context router, environment limits and contract/gate requirements |
| R2 | [Planning](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/planning.md) | Repository plans/selectors/task-status ownership and preservation |
| R3 | [Workflow](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/workflow.md) | Coherent changes, actual validation and separate publication scope |
| R4 | [Agent invariants](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/invariants.md) | Preserve agent records; human requirements have their own authority |
| R5 | [Technical-record policy](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/technical-record-policy.md) | Stable invariant/ADR IDs, supersession and document audience boundaries |
| R6 | [Environment](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/environment.md) | No production archive, mount, credential or confinement changes from implementation authority |
| R7 | [Current selector](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/agents/plans/current.md) | Reviewed idle state; extraction must not overwrite newer local work |
| R8 | [Development and validation](https://github.com/wtcross/hfcache/blob/2488e71025eba5e3e2c9015fa46676148e17dcf3/docs/development.md) | Actual backend/web/build commands, real-fixture distinctions and generated contracts |

## Application context router

Unless a Python path is fully qualified, task references to modules such as
`services/queries.py` mean paths beneath `src/hfcache/`. Proposed new persistence,
provider or Kubernetes paths are implementation choices, not claims that those
modules already exist. Locate current tests by the behavior/module under change;
record the exact executed test paths in each task when implementation creates them.

| Concern | Current source/contract starting points |
| --- | --- |
| Catalog construction and semantics | `src/hfcache/services/catalog_queries.py`, `catalog_inventory.py`, `catalog_storage.py`, `catalog_query_models.py`; `docs/discovery.md` |
| Inventory/status/manifests/reports | `src/hfcache/services/queries.py`, `services/mcp_queries.py`, `metadata.py`, `manifests.py`, `reporting.py`; API/MCP/consumer contracts |
| Local operation state and runner | `src/hfcache/api/operations.py`, `api/runner.py`, `api/intents.py`; `docs/job-recovery.md`, `docs/adr/decision-114.md`, `decision-115.md`, `decision-164.md` and current amendments |
| Configuration and protected effects | `src/hfcache/config.py`, `server_config.py`, `api/configuration.py`, host helper/authorization modules; configuration/server/security/web configuration guides |
| Archive correctness and ownership | `src/hfcache/paths.py`, `locking.py`, command/publication/recovery/verification implementations; `docs/architecture.md`, `docs/storage-requirements.md`, `docs/adr/ad-12.md`, `ad-17.md` |
| Browser views and recovery | `web/src/library/`, `web/src/repository/`, `web/src/configuration/`, `web/src/operations/`, `web/src/state/operation-registry.ts`; `docs/web-ui/` |
| Transport schema and tests | `src/hfcache/wire_registry.py`, `scripts/export-web-contracts.py`, `web/src/wire/`; `docs/development.md` |
| Deployment | `packaging/`, `docs/containers.md`, `docs/server.md`, `docs/deployment-centos-stream-10.md`, `docs/web-ui/deployment.md` |

Current source facts motivating the proposal: catalog search/facets assemble scoped
filesystem snapshots before paging; status includes storage inspection; operation
receipts are durable local files but executable work is held in the runner; the
normal configuration editor uses managed preview/application; the archive layout
and global lock assume one installed root/writer. These are design inputs from the
review, not benchmarks or authority to change production. Inspect them again at the
relevant stage because earlier implementation can move these seams.

## External primary sources

Checked on 2026-11-10. These sources establish platform behavior, not evidence that
hfcache already meets the proposed design. Recheck version-specific prerequisites
when implementing a later stage. The plans intentionally avoid pinning a future
Kubernetes/CSI release before its execution environment is known.

| ID | Primary reference | Constraint used |
| --- | --- | --- |
| S1 | [SQLite WAL](https://www.sqlite.org/wal.html) | WAL access/concurrency and checkpoint constraints; relevant runtime fixes |
| S2 | [SQLite over a network](https://www.sqlite.org/useovernet.html) | Keep SQL file I/O local to its application owner, not shared among remote workers |
| S3 | [SQLite PRAGMA reference](https://www.sqlite.org/pragma.html) | Explicit, verified settings for durability, constraints and bounded busy behavior |
| S4 | [SQLite Online Backup API](https://www.sqlite.org/backup.html) | A supported consistent backup path through database-aware operations |
| S5 | [Kubernetes persistent volumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) | Filesystem versus raw block mode, access modes and CSI prerequisites |
| S6 | [Force-deleting StatefulSet pods](https://kubernetes.io/docs/tasks/run-application/force-delete-stateful-set-pod/) | Forced deletion can violate one-instance assumptions; fencing must protect external effects |
| S7 | [Kubernetes Jobs](https://kubernetes.io/docs/concepts/workloads/controllers/job/) | Program execution can be duplicated despite a single-completion configuration |
| S8 | [NFS CSI driver](https://github.com/kubernetes-csi/csi-driver-nfs) | Existing NFS service requirement and provisioning behavior; no NAS server creation implied |
| S9 | [SQLite 3.51.3 release notes](https://www.sqlite.org/releaselog/3_51_3.html) | WAL-reset corruption fix; check the actually linked runtime and supported fixed/backported builds |

The reviewed SQLite WAL page identifies the WAL-reset fix in 3.51.3 and backports
3.44.6/3.50.7. Treat that as a minimum relevant fix check, not a recommendation to
freeze a vulnerable or outdated runtime indefinitely. Prefer a reviewed current
supported build at implementation time and record its exact linked library version.

No source claims that a database lease fences NFS writes, that a StatefulSet is
inherently an HA database, or that static manifest validation proves a real deployment.
Those would be invalid inferences; the plans require independent ownership and
storage evidence instead.
