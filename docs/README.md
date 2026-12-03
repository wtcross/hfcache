# hfcache documentation

Choose a guide by the work you need to do. API metadata access and NFS payload
copying are separate paths.

| Audience | Start here | Reference |
| --- | --- | --- |
| Discovery reader/curator | [Tags and local discovery](discovery.md), [browser Library](web-ui/library.md), [exact repository details](web-ui/repository-details.md) | [Configuration](configuration.md), [CLI](cli.md), [REST](api.md), [MCP](mcp.md) |
| API reader | [Quickstart](quickstart.md) | [Client settings and reconnect](api-client.md), [CLI](cli.md), [REST API](api.md) |
| Writer administrator | [Storage targets](storage-targets.md), [deployment profiles](deployment-centos-stream-10.md), [operations](operations.md) | [Server](server.md), [database authority, backup and restore](database-authority.md), [local database](database-operations.md), [archive policy](configuration.md), [recovery](recovery.md) |
| MCP client or administrator | [Connect and use fourteen metadata tools](mcp.md) | [Security](security.md), [consumer identity](consumers.md) |
| Model/dataset consumer | [Copy, verify and promote](consumers.md) | [Repository evidence and locator bases](web-ui/repository-details.md), [storage/export requirements](storage-requirements.md), [schemas](schemas.md) |
| Browser operator | [Web interface and sign-in](web-ui/README.md) | [Library search](web-ui/library.md), [administrator provisioning](web-ui/deployment.md), [host permissions](web-ui/administration.md), [configuration and tags](web-ui/configuration-and-tags.md), [maintenance](web-ui/maintenance.md), [Jobs and reconnect](web-ui/operations.md), [advanced legacy history](web-ui/operations.md#keep-the-original-handle), [access/read troubleshooting](web-ui/troubleshooting.md) |
| Developer | [Contributing](../CONTRIBUTING.md), [setup and validation](development.md) | [Script catalog](scripts.md), [indexed-read measurements](read-index-performance.md), [architecture](architecture.md), [invariants](invariants.md), [ADRs](adr/README.md), [security policy](../SECURITY.md) |

The [container contract](containers.md) covers pinned images, fixed roles,
listener readiness, credentials and executor drain. [Release notes](../CHANGELOG.md)
preserve breaking changes and rollback constraints.

For an explicitly selected database-authority installation, start with
[Save and Sync](web-ui/configuration-and-tags.md#save-and-sync-with-database-authority),
then [follow the same job](web-ui/operations.md#reconnect-without-replay). The
[durable job contract](jobs.md) defines intent and execution guarantees. Operators
use [Select and recover database authority](database-authority.md) for a separately
authorized transition, protected backup and fenced restore. Legacy installations
retain their profile-specific procedures and original history.
