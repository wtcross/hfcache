# Documentation maintenance and progressive disclosure

## Required in every work package

Documentation is part of acceptance, not an end-of-stage cleanup substitute. Each
task identifies the human pages to create, update, consolidate or retire along with
its code/tests. Record the actual disposition and rationale in the task. A no-change
finding is acceptable only with a reason tied to the affected behavior.

The user's documentation instruction applies across all five stages. Outside
`docs/agents/`, write for people operating, using, integrating with or maintaining
hfcache. Do not place task IDs, implementation checklists, agent instructions,
selector state or execution logs in human guides. Developer references are human
technical documentation too. Agent plans/status/evidence stay under `docs/agents/`.

## Progressive-disclosure structure

| Tier | Human reader's question | Owning surface |
| --- | --- | --- |
| 0 — Orientation | What is hfcache, and where do I start? | Root README and `docs/README.md`; short role/task navigation |
| 1 — Common task | How do I browse, add, sync, choose storage or recover? | Task-oriented user/operator how-to pages with prerequisites, steps, expected results and next action |
| 2 — Exact reference | What fields, limits, states and compatibility rules apply? | API, MCP, configuration, schema, jobs, storage and database references |
| 3 — Rationale and exceptional operations | Why this design, and how do I handle a rare failure? | Architecture/ADRs and linked recovery/troubleshooting sections |

Keep common task paths short. Link to exact headings rather than copying complete
reference tables into multiple guides. State critical prerequisites and warnings in
the task itself; progressive disclosure must not hide data-loss risks behind links.
Do not force a user to learn receipts, epochs or SQL before syncing a model.

Agent loading follows its own parallel route: `AGENTS.md` -> relevant stage/next task
-> only named support sections, contracts and ADRs. Add a concise router row only
when it helps discover implemented areas; never insert all five plans into startup.

## Stage-specific document disposition

| Stage | Update existing human documents | Create only if no suitable owner exists | Consolidate/retire after proof |
| --- | --- | --- | --- |
| 1 | `docs/discovery.md`, API/MCP/server references, web Library/details/troubleshooting, `docs/development.md`, schemas/invariants/architecture | Database/read-index operator section or `docs/database-operations.md`; concise indexed-read freshness reference | Duplicate per-page filesystem-scan advice for the indexed profile; retain clearly marked legacy-profile instructions |
| 2 | `docs/configuration.md`, operations/recovery/API/client/CLI, web configuration/jobs/admin guides, security/schemas/server | `docs/jobs.md` for durable job semantics; extend database backup/restore operations | Routine original-handle and whole-file edit ceremony only when corresponding paths are replaced; keep needed legacy history/host-outcome guidance |
| 3 | Storage requirements/configuration/consumers, web library/config/admin, API/MCP schemas, recovery | `docs/storage-targets.md` for register/test/select/disable destinations | Single-root examples that would mislead multi-target users; retain explicitly supported legacy/default-target instructions |
| 4 | Jobs/operations/storage/recovery, configuration/performance guidance, invariants/architecture | Narrow concurrency/ownership reference if existing architecture sections become unwieldy | Global-lock operating advice only where superseded; preserve safety rationale and legacy mode distinctions |
| 5 | Containers/security/server/development, web deployment, operations/recovery, docs indexes | `docs/deployment-kubernetes.md` plus packaging-local human README for manifest parameters | Duplicate platform-independent instructions; keep native/rootless guides while those profiles remain supported |

Names for new documents are proposals, not requirements to create overlapping
manuals. Locate the existing owner first. Record the final document map once in the
relevant task; do not create empty documents for stages that are still draft.

## Creating and updating

For a changed workflow, explain the user's action, actual side effects, required
permission, success evidence and a meaningful next step on failure. Document
observations honestly: last checked is not checked now; admission is not completion;
logical bytes are not physical free capacity. Keep typical examples small, synthetic
and free of tokens, production hosts and destructive copy-paste defaults.

API/CLI examples must match generated schemas and real implemented commands. Mark
proposed names as proposals until their contract task settles them. Test examples in
owned fixtures when practical. Do not hand-edit generated browser wire artifacts or
silence document-contract tests to make a stale page pass.

## Consolidating and removing unnecessary documents

Before retiring a human page or section, inventory its inbound links, supported
interfaces/profile users, unique requirements, examples, safety warnings and tests.
Move still-valid material to a canonical human owner, repair navigation and examples,
and retain a concise compatibility pointer when old users need one. Delete obsolete
content only after its replacement exists and supported workflows no longer depend
on it. Describe the reason and replacement in the agent task/change description.

This authorization to maintain human docs is not permission to delete agent histories,
snapshots, provenance manifests, ADR identities, licensing or unexplained evidence.
Amend/supersede ADRs while preserving useful rationale; do not renumber them. Human
contracts must not depend on agent records for their meaning. Do not relocate obsolete
human manuals wholesale into `docs/agents/` as a substitute for reviewing them.

## Validation and completion

Every task checks affected links/headings, exact examples, source/contract alignment,
and its document disposition. Every stage's final task runs a human-journey review:
from the README/docs index, can a new reader reach the common workflow without
loading agent plans or a giant reference? Can an operator find the exceptional
recovery rules without those details overwhelming the normal path?

Run the repository documentation checker through `scripts/check.sh`; for changed web
contracts also run the required browser/wire checks. Document removals require inbound
link/search checks and preservation of contract-test coverage. The stage cannot be
accepted with knowingly stale user instructions, newly orphaned pages or false claims
about installed acceptance. Record unperformed environment-dependent examples as
unverified, with a concrete prerequisite, not as successful documentation tests.
