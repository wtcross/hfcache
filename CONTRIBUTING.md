# Contributing

Contributions are welcome when they preserve the archive’s safety boundaries,
the documented contracts and existing execution history. Start with the task
you intend to change, not with a broad cleanup.

## Before you change code

1. Read [the development guide](docs/development.md) and install the locked
   environment.
2. Read the contracts that govern the affected behavior. [The documentation
   index](docs/README.md) routes by task; `docs/` is normative.
3. Keep credentials, private archive paths, live receipts and other sensitive
   operational data out of issues, pull requests, tests and commits.
4. If the change affects a durable format, archive transaction, authentication
   boundary or deployment profile, state the compatibility and rollback impact
   in the change description. Do not infer compatibility from a package version
   or schema number alone.

## Validate a focused change

Run the smallest relevant check first. Examples are in [focused contributor
checks](docs/development.md#focused-contributor-checks). Documentation changes
must pass `scripts/check-docs.py`; browser changes need the relevant web checks;
Python behavior needs its focused tests plus lint, formatting and types.

Before proposing a commit, run one full-gate alternative from [the full gate
alternatives](docs/development.md#full-gate-alternatives). A stronger variant
already includes the backend checks, so it does not need to be run immediately
after a weaker one. Do not weaken a gate or skip a failing stage to obtain a
pass.

## Pull requests

- Keep one coherent change per commit and describe the reason, checks actually
  run, and any limitation or operator-only prerequisite.
- Preserve stable identifiers, anchors, executable examples and legal notices.
- Do not include generated credentials, live archive data or sensitive receipts.
- Do not deploy, mutate the live archive, or change host security as part of a
  source contribution. Deployment and release authority remain separate.
- If you find a vulnerability, follow [the security policy](SECURITY.md); do not
  put exploit details or sensitive evidence in a public issue or pull request.

Maintainers review and publish accepted changes. Contributors stop at a
reviewed, validated proposal.
