# Normal database UI acceptance

Run `scripts/check-web-database-fixture.py` with an explicit owned workspace,
Caddy binary, `certutil` binary and provisioned Playwright browser cache. Use
the locked Python environment with the `server` and `mcp` extras, and the locked
web dependencies. A short owned local `--runtime-parent` may be necessary for
Chromium and worker Unix sockets. The quality gate validates the provisioned tools
and passes their resolved paths; it does not install them.

The wrapper builds the normal `web/src/main.tsx` application, copies its complete
artifact and serves it through actual Caddy TLS and protected Basic credentials.
It prepares a fresh archive fixture through the real root/service/root cutover
before starting the selected schema-12 database authority. There is no test app
entry, injected SQL service, public qualification switch, installed-package claim
or access to an existing archive.

The browser exercises saved Library configuration, policy Settings and durable
Jobs with browser-storage getters and methods throwing. Response-loss faults
occur only after `route.fetch` has submitted a real request and received its
actual committed response. Concurrent version conflicts use independent real
browser sessions. The worker subprocess uses production typed IPC and production
job execution with inert Hub bytes, measured first-transfer barriers, and the
existing fixture prohibition on database access from workers.

Both the empty URL prefix and `/management` run the complete journey. A separate
API process then reopens the same selected database after the previous API, SQL
owner and worker children have stopped normally. A fresh browser follows the
original job without replaying admission. The wrapper also checks fresh CLI
watch/progress/events, the fourteen read-only MCP tools, protected bootstrap
files, keyboard navigation, 320 CSS-pixel layout, real 200% browser zoom and axe.

A separate paused fixture admits a known job through REST, stops the API and
backs up through the private root/service/root parser handoff. It then accepts a
newer job and policy version, stops again and restores the older image through
the same protected handoff. The normal browser checks the actual restore hold,
the preserved known job, and 503 for the newer missing job. It leaves the hold in
place; no release or schedule activation is performed.

Every attempt gets a fresh workspace. API, Caddy, build, browser, cutover, imported
source hashes and process-closure evidence remain in it on failure. Acceptance
requires sandboxed Chromium with trusted fixture TLS and normal closure of its
recorded process birth identity, API and SQL owner, private controls, typed worker
children and Caddy. A forced cleanup or absent proof fails the check.
The short runtime remains intact after an incomplete or failed attempt.

This is an owned local source fixture. Synthetic mount observations and the
constructor-owned local read collector do not qualify NFS, installed deployment
confinement, host administration, live schedules or production rollout.
