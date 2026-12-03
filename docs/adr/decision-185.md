# Consumer serving is loopback-only unless wider exposure is explicit

- Decision identity: 185.
- Date: 2026-12-02.
- Status: Accepted for the optional consumer serving helper.

## Context

The optional vLLM launcher is copied into consumer deployments and starts an
OpenAI-compatible service without configuring authentication. Publishing host
port 8000 on every interface by default makes a first-time copy reachable from
the network even when the operator only intended local use. The launcher also
passes all GPUs, shares host IPC and relabels the read-only model and YAML binds.

## Decision

Publish the serving port on `127.0.0.1` by default. A non-loopback address is
accepted only through the explicit `--publish-host HOST` option, and the help
and consumer guide state the authentication, firewall and monitoring review
required before using it. The guide explains image pulls, GPU access, host IPC
and SELinux relabeling before the command, shows a digest-pinned image pattern
without claiming a particular digest, and keeps copying and verification
independent of vLLM.

## Rationale and alternatives

Loopback is the smallest useful default for a helper that does not implement
authentication. **Rejected:** publishing on all interfaces by default, because a
copy-pasted command would silently broaden exposure. **Rejected:** requiring a
separate reverse proxy or authentication service for the example, because that
adds deployment-specific runtime dependencies and credentials outside
hfcache's consumer contract. An operator can still place a reviewed proxy in
front of an explicitly published service.

## Consequences

Local clients use `127.0.0.1:8000`. Remote clients require an explicit bind
address plus separately provisioned network and authentication controls. The
helper does not claim that a non-loopback bind is safe by itself, and it does
not replace complete publication verification. Model-store preparation remains
a worked example rather than a generic manager.

## Governing evidence

Amends [decision 100](decision-100.md), which established the read-only
verified-tree serving boundary.

Current guide: [docs/consumers.md](../consumers.md#serve-a-verified-local-model-optional).

Implementation: [scripts/consumer-serve-hfcache-model.sh](../../scripts/consumer-serve-hfcache-model.sh).

Verification: [tests/unit/test_consumer_serve_script.py](../../tests/unit/test_consumer_serve_script.py).
