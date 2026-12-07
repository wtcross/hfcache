# Abort a captured first realization before validator launch

Accepted December 7, 2026. Amends [176](decision-176.md) and [180](decision-180.md).

A mounted target can outlive validation input preparation. Only the original
actor can distinguish a preparation exception before the call to the executor
from an exception after that call. The latter can leave a live process even
when the caller receives no handle.

The original actor latches the former disposition and offers an abort to its
registered controller. Version 2 of the captured cleanup approval explicitly
authorizes ordinary withdrawal for this case. The controller binds its drain to
the original operation, owner and request. Preparation runs once. After acceptance
the sole actor journals the prelaunch disposition, then uses the first-realization
withdrawal helper, its physical absence proof and the original SQL ACK path.
The unavailable result has no validator PID, measurements or archive identity.
Previously issued cleanup approvals retain their wrong-sentinel scope.

Automatic validation retry could repeat an effect or use changed inputs.
Reconstructing a reservation on restart would lose the actual mount description
and helper fence. Unknown launches, terminal evidence from another owner and
failed withdrawals retain the original custody. A permanently fenced disposable
installation can be retired separately with operator authority and its stores
preserved. See [provider security](../storage-provider.md#abort-a-first-realization-before-validation-starts)
and [recovery](../recovery.md#retire-a-disposable-provider-installation).
