"""Private identity of the selected original-flock custodian (decision 184)."""

from pydantic import Field

from hfcache.job_contract import JobModel
from hfcache.job_protocol import ProcessIdentity  # noqa: TC001 - runtime Pydantic field
from hfcache.models import Sha256  # noqa: TC001 - runtime Pydantic field


class ArchiveCustodyIdentity(JobModel):
    """Comparison with protected enrollment and the authenticated live peer is required."""

    process: ProcessIdentity
    selection_digest: Sha256
    transition_digest: Sha256
    archive_device: int = Field(strict=True, ge=0)
    archive_inode: int = Field(strict=True, gt=0)
