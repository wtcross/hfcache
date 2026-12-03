# Security policy

## Reporting a vulnerability

Do not open a public issue or pull request containing exploit details,
credentials, tokens, private archive paths, host identities, sensitive receipts
or live operational data.

If the repository hosting service exposes a private vulnerability-reporting or
security-advisory channel, use it. This repository does not assert that such a
channel is enabled or name a private contact address. If no private channel is
available, open a minimal public issue asking the maintainers to provide one;
include only the affected area and the fact that you need a private channel,
not the vulnerability details.

In the private report, provide the affected hfcache version or exact artifact,
the deployment profile, a minimal reproduction using synthetic data, the
security impact, and any suggested mitigation. Do not test against a live
archive, production credentials, shared NFS storage or another operator’s
resources. Use a disposable fixture or an owned local environment.

## Scope and safe research

Security-relevant areas include the CLI and REST authentication boundary,
durable job and database authority, archive publication and manifest
verification, browser authentication and rendering, container/native helper
packaging, and documented consumer examples that could cause unsafe exposure.

Read [the threat model and controls](docs/security.md) for the intended
boundaries. Source inspection and read-only review of tracked content and history
are welcome. Do not access or publish real credentials, receipts or archive data.

The maintainers will coordinate review and remediation privately when a private
channel is available. No response-time or release commitment is asserted here.
