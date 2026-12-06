"""The only place `huggingface_hub` is called, and the only place it is caught.

docs/security.md Hub adapter boundary asks for a narrow adapter over the public API, injectable so
tests can
use deterministic fakes rather than mock library internals. That narrowness is
a safety property, not a style preference:

* **Nothing above this module sees a library object.** Storage, retention, and
  verification receive `RepositoryFacts`, `TreeEntry`, and `CommitSha` — types
  this application owns. A `huggingface_hub` upgrade that changes a response
  shape breaks here, loudly, rather than somewhere that writes to the archive.

* **Every call passes `token=` explicitly.** Never `None`, which re-enables
  implicit discovery inside the library and would let a developer's cached
  credential silently change what a production run does (docs/security.md Hub adapter boundary,
  `docs/security.md` T-07). Anonymous means `token=False`.

* **Every exception becomes a coded problem.** The library raises a dozen
  different types for conditions an operator experiences as three or four, and
  translating them once here is what lets the rest of the application reason
  about `HFHUB###` codes instead of about someone else's exception hierarchy.

* **Private and gated repositories require explicit scope** (`AD-21`). A token
  resolved under `optional` still receives `HFHUB006`; only a required token
  authorizes restricted metadata and content.

Nothing here executes repository code, instantiates a model or a builder, or
shells out to `hf`, `git`, or `git-lfs` (docs/security.md Hub adapter boundary, `NG-*`). The Hub
is a source
of *files and metadata* and is treated as nothing else.
"""

import socket
import ssl
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, Self, final, overload
from urllib.parse import urlsplit

from huggingface_hub import HfApi, try_to_load_from_cache
from huggingface_hub.errors import (
    GatedRepoError,
    HfHubHTTPError,
    RepositoryNotFoundError,
    RevisionNotFoundError,
)
from huggingface_hub.utils import tqdm as hub_progress

from hfcache.errors import Problem, RetentionError, SynchronizationError
from hfcache.identity import CommitSha, parse_commit_sha
from hfcache.job_execution import (
    ExecutionCancelled,
    ExecutionControlLost,
    ExecutionProgress,
    check_transfer_source,
    require_download_control,
    transfer_progress,
)
from hfcache.locking import require_effect_owner
from hfcache.offline import OFFLINE_VARIABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator, Sequence

    from hfcache.credentials import ResolvedToken
    from hfcache.identity import RepositoryIdentity
    from hfcache.scoped_cache import JoinedCacheTransport
    from hfcache.scoped_hub import RepositoryTransport
    from hfcache.scoped_preparation import ScopedSyncPlan

__all__ = [
    "CONNECT_TIMEOUT_SECONDS",
    "FORBIDDEN",
    "NOT_FOUND",
    "OFFLINE_VARIABLE",
    "RATE_LIMITED",
    "TLS_PORT",
    "DownloadEstimate",
    "HubClient",
    "HubIdentity",
    "RepositoryFacts",
    "TreeEntry",
    "access_problems",
    "delete_cache_revision",
    "delete_cache_revisions",
    "download_estimate",
    "endpoint_host",
    "endpoint_port",
    "hub_problem",
    "identity_problems",
    "resolve_host",
    "tree_entries",
    "verify_tls",
]

NOT_FOUND: Final = 404
FORBIDDEN: Final = 403
RATE_LIMITED: Final = 429


@final
@dataclass(frozen=True, slots=True)
class HubIdentity:
    """Who the Hub says this run is, from `whoami` (docs/security.md Hub adapter boundary)."""

    name: str
    authenticated: bool

    def as_payload(self) -> dict[str, Any]:
        """Render for a `--json` payload. The name, never the credential."""
        return {"authenticated": self.authenticated, "name": self.name}


@final
@dataclass(frozen=True, slots=True)
class TreeEntry:
    """One file the Hub says a revision contains.

    `size` is the Hub's claim about the file and is used only for estimation
    (docs/cli.md sync contract) and for the completeness comparison. It never becomes a
    manifest's expected size: that comes from hashing the bytes that actually
    landed (`AD-18`).

    The three identifiers are the same kind of thing and are recorded for the
    same reason docs/schemas.md gives — they help explain a discrepancy later. A Git
    object id is a hash of a *pointer* for an LFS file, an LFS digest is
    upstream's claim rather than this archive's reading, and a Xet hash
    identifies a chunk assembly rather than a byte sequence. None of them is ever
    compared against or substituted for the digest this application computes.
    """

    path: str
    size: int
    git_oid: str | None = None
    lfs_sha256: str | None = None
    xet_hash: str | None = None
    lfs_pointer_size: int | None = None


@final
@dataclass(frozen=True, slots=True)
class DownloadEstimate:
    """What downloading one revision would cost, measured without downloading it.

    docs/cli.md sync contract asks for a download dry run before step 4 checks free-space
    headroom, so the two numbers it separates are the two an operator needs and
    they are not interchangeable. `logical_bytes` is how large the revision is;
    `new_bytes` is how much of it is not already in the private cache. A second
    sync of an unchanged repository has a large `logical_bytes` and a `new_bytes`
    of zero, and reporting only one of those would answer the wrong question.
    """

    file_count: int
    logical_bytes: int
    new_bytes: int

    @property
    def cached_bytes(self) -> int:
        """What the private Hub cache already holds, and a sync would reuse."""
        return self.logical_bytes - self.new_bytes


@final
@dataclass(frozen=True, slots=True)
class RepositoryFacts:
    """What one repository revision is, in this application's own terms.

    Deliberately not the library's `ModelInfo`: everything above this module
    works with these fields, so a library response shape can change without
    reaching code that writes to the archive.
    """

    identity: RepositoryIdentity
    commit_sha: CommitSha
    private: bool
    gated: bool
    last_modified: str | None = None

    def as_payload(self) -> dict[str, Any]:
        """Render for a `--json` payload."""
        return {
            "commit_sha": self.commit_sha,
            "last_modified": self.last_modified,
            "repository_id": self.identity.id,
            "repository_type": self.identity.type,
        }


class HubApi(Protocol):
    """The slice of `HfApi` this adapter uses.

    A protocol rather than the class, so a test supplies an object with these
    methods and no library machinery at all. That is what docs/security.md Hub adapter boundary
    means by
    "deterministic fakes without mocking library internals": the seam is an
    interface this application defines, not a patched attribute on someone
    else's module.

    `token` is typed as `HfApi` types it rather than as `str | Literal[False]`:
    the invariant this application enforces is that it is always *passed*, which
    `ResolvedToken.hub_argument` guarantees by never returning `None`.
    """

    endpoint: str
    """Where this client points. Read back so a test can prove the wiring."""

    # `FBT001` is right in general and wrong here: this signature is `HfApi`'s,
    # not one this application chose, and narrowing it would stop the real client
    # from satisfying the protocol.
    def whoami(self, token: str | bool | None = None) -> dict[Any, Any]:  # noqa: FBT001
        ...

    def repo_info(
        self,
        repo_id: str,
        *,
        repo_type: str,
        revision: str,
        token: str | bool | None = None,
    ) -> Any:  # noqa: ANN401 - a library response, narrowed to `RepositoryFacts` by `_facts`
        ...

    def list_repo_tree(
        self,
        repo_id: str,
        *,
        recursive: bool = False,
        revision: str | None = None,
        repo_type: str | None = None,
        token: str | bool | None = None,
    ) -> Iterable[Any]: ...

    # `PLR0913` counts arguments this application did not choose: every one of
    # these is something docs/security.md Hub adapter boundary requires be passed *explicitly*
    # rather
    # than defaulted, and dropping one would mean relying on a library default.
    #
    # Overloaded on `dry_run` because the library is: a dry run returns file
    # records and a real download returns the snapshot path. Declaring both is
    # what lets `estimate` and `download` each be typed for the answer it gets
    # rather than sharing an `Any` that neither of them means.
    @overload
    def snapshot_download(
        self,
        repo_id: str,
        *,
        repo_type: str,
        revision: str,
        cache_dir: str,
        max_workers: int,
        token: str | bool | None = None,
        dry_run: Literal[True],
    ) -> list[Any]: ...

    @overload
    def snapshot_download(
        self,
        repo_id: str,
        *,
        repo_type: str,
        revision: str,
        cache_dir: str,
        max_workers: int,
        token: str | bool | None = None,
        dry_run: Literal[False] = False,
        local_files_only: bool = False,
        tqdm_class: type[hub_progress] | None = None,
    ) -> str: ...


def scoped_member_url(plan: ScopedSyncPlan, member: str) -> str:
    from huggingface_hub import hf_hub_url  # noqa: PLC0415 - public SDK adapter

    return hf_hub_url(
        plan.scope.repository_id,
        member,
        repo_type=plan.scope.repository_type,
        revision=plan.scope.commit_sha,
        endpoint=plan.endpoint,
    )


def joined_snapshot(plan: ScopedSyncPlan, cache: Path, transport: JoinedCacheTransport) -> Path:
    """Use the public cache API with the original slot's joined, local-only transport."""
    import threading  # noqa: PLC0415

    import httpx  # noqa: PLC0415
    from huggingface_hub import (  # noqa: PLC0415
        close_session,
        set_client_factory,
        snapshot_download,
    )

    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415

    class JoinedProgress(hub_progress):
        monitor_interval = 0

    def revoked() -> httpx.Client:
        raise JobProtocolError

    before = set(threading.enumerate())
    # This is a single-use foreground slot. Revoke its SDK factory on every exit,
    # including failures, before the caller may advance publication.
    set_client_factory(
        lambda: httpx.Client(transport=transport, trust_env=False, follow_redirects=False)
    )
    try:

        def download(*, offline: bool) -> Path:
            local = snapshot_download(
                plan.scope.repository_id,
                repo_type=plan.scope.repository_type,
                revision=plan.scope.commit_sha,
                cache_dir=cache,
                endpoint=plan.endpoint,
                token=False,
                max_workers=1,
                local_files_only=offline,
                tqdm_class=JoinedProgress,
            )
            return _snapshot_path(local, identity=plan.scope.identity, cache_dir=cache)

        snapshot = download(offline=False)
        if snapshot != download(offline=True) or transport.refused:
            raise JobProtocolError
        return snapshot
    finally:
        set_client_factory(revoked)
        close_session()
        if set(threading.enumerate()) - before:
            raise JobProtocolError


def scoped_member_reader(
    plan: ScopedSyncPlan,
    transport: RepositoryTransport,
) -> Callable[[TreeEntry, Callable[[bytes], None]], None]:
    """Preload the no-cache public SDK reader in a dedicated single-use interpreter."""
    import httpx  # noqa: PLC0415
    from huggingface_hub import HfFileSystem, set_client_factory  # noqa: PLC0415

    from hfcache.scoped_stream import CHUNK  # noqa: PLC0415

    client = httpx.Client(transport=transport, trust_env=False)
    set_client_factory(lambda: client)
    scope = plan.scope
    prefix = "datasets/" if scope.repository_type == "dataset" else ""
    fixed_files = {
        f"{prefix}{scope.repository_id}@{scope.commit_sha}/{m.path}" for m in plan.members
    }

    class FrozenFileSystem(HfFileSystem):  # type: ignore[misc]  # upstream fsspec has no typing
        def isdir(self, path: str) -> bool:
            # The public filesystem's url() asks if its input is a directory.
            # Planning already froze these exact ordinary file names. A fresh
            # listing would admit a different set or an unbounded tree read.
            if path not in fixed_files:
                message = "Scoped SDK request differs from its immutable member set"
                raise SynchronizationError.single(message, code="HFSYN004")
            return False

    fs = FrozenFileSystem(endpoint=plan.endpoint, token=False, skip_instance_cache=True)

    def read(member: TreeEntry, consume: Callable[[bytes], None]) -> None:
        remaining = member.size
        path = f"{prefix}{scope.repository_id}@{scope.commit_sha}/{member.path}"
        with fs.open(
            path, mode="rb", revision=scope.commit_sha, block_size=0, cache_type="none"
        ) as source:
            while remaining:
                chunk = source.read(min(remaining, CHUNK))
                if not isinstance(chunk, bytes) or not chunk or len(chunk) > remaining:
                    message = "Scoped Hub member length differs from the frozen listing"
                    raise SynchronizationError.single(message, code="HFSYN003")
                consume(chunk)
                remaining -= len(chunk)
            if source.read(1):
                message = "Scoped Hub member exceeds its frozen length"
                raise SynchronizationError.single(message, code="HFSYN003")

    return read


class _ProgressSink:
    """Discard SDK display output without retaining raw descriptions or URLs."""

    def write(self, value: str) -> int:
        return len(value)

    def flush(self) -> None:
        pass


def _transfer_progress(
    identity: RepositoryIdentity, record: Callable[[ExecutionProgress], None]
) -> type[hub_progress]:
    class MeasuredProgress(hub_progress):
        def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401 - SDK constructor boundary
            self._transferred = kwargs.get("name") == "huggingface_hub.snapshot_download.transfer"
            kwargs["disable"], kwargs["file"] = True, _ProgressSink()
            super().__init__(*args, **kwargs)

        def update(self, n: float | None = 1) -> bool | None:
            if self._transferred and type(n) is int and n > 0:
                record(
                    ExecutionProgress(
                        repository_type=identity.type,
                        repository_id=identity.id,
                        metric="transferred_bytes",
                        delta=n,
                        total=None,
                    )
                )
            return super().update(n)

    return MeasuredProgress


def hub_problem(
    exc: Exception,
    *,
    identity: RepositoryIdentity | None = None,
    allow_restricted: bool = False,
) -> Problem:
    """Translate one library exception into the code an operator acts on.

    The ordering matters. `GatedRepoError` and `RepositoryNotFoundError` are both
    `HfHubHTTPError` subclasses, so the specific cases are matched first; a bare
    HTTP error is classified by status, and anything else is a transport failure,
    which from here is indistinguishable from the endpoint being unreachable.
    """
    where = identity.selector if identity else None
    if isinstance(exc, GatedRepoError):
        if allow_restricted:
            message = (
                f"{where or 'the repository'} is gated, but the resolved credential has not "
                "been granted access; accept the repository gate for that Hub account"
            )
            return Problem(code="HFHUB005", message=message, location=where)
        message = (
            f"{where or 'the repository'} is gated, but restricted repository scope is not "
            "enabled; set hub.token_mode = 'required' and supply an authorized credential"
        )
        return Problem(code="HFHUB006", message=message, location=where)
    if isinstance(exc, RepositoryNotFoundError):
        message = f"{where or 'the repository'} was not found on the Hub"
        return Problem(code="HFHUB004", message=message, location=where)
    if isinstance(exc, RevisionNotFoundError):
        message = f"the requested revision of {where or 'the repository'} could not be resolved"
        return Problem(code="HFHUB007", message=message, location=where)
    if isinstance(exc, HfHubHTTPError):
        return _http_problem(exc, where)
    message = f"the Hub could not be reached: {type(exc).__name__}: {exc}"
    return Problem(code="HFHUB001", message=message, location=where)


def _http_problem(exc: HfHubHTTPError, where: str | None) -> Problem:
    """Classify an HTTP failure by status, defaulting to unreachable.

    `HfHubHTTPError` requires a response to construct, so a status is always
    present; it is read defensively anyway, because this is the one place where
    being wrong about the library's shape would mean reporting the wrong code to
    an operator.
    """
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == NOT_FOUND:
        return Problem(
            code="HFHUB004",
            message=f"{where or 'the repository'} was not found on the Hub",
            location=where,
        )
    if status == FORBIDDEN:
        return Problem(
            code="HFHUB005",
            message=f"access to {where or 'the repository'} was forbidden by the Hub",
            location=where,
        )
    if status == RATE_LIMITED:
        message = (
            "the Hub rate-limited this run after the built-in retry budget was exhausted; "
            "the next scheduled run will resume from the same place"
        )
        return Problem(code="HFHUB010", message=message, location=where)
    message = f"the Hub returned {status}: {exc}"
    return Problem(code="HFHUB001", message=message, location=where)


@final
@dataclass(frozen=True, slots=True)
class HubClient:
    """Every Hub call this application makes.

    `token` is a `ResolvedToken` rather than a string, because the invariant that
    matters is not "the token is right" but "`token=` is always passed
    explicitly". `ResolvedToken.hub_argument` returns `False` for anonymous and
    never `None`, so implicit discovery cannot be reached from here.
    """

    api: HubApi
    token: ResolvedToken
    endpoint: str = "https://huggingface.co"
    transfer_api: Callable[[], HubApi] | None = None

    @classmethod
    def of(cls, token: ResolvedToken, *, endpoint: str) -> Self:
        """Build a client over the real `HfApi` for a configured endpoint."""

        def open_api() -> HubApi:
            return HfApi(endpoint=endpoint)

        return cls(api=open_api(), token=token, endpoint=endpoint, transfer_api=open_api)

    def cold_members(
        self,
        identity: RepositoryIdentity,
        commit_sha: CommitSha,
        tree: Sequence[TreeEntry],
        *,
        cache_dir: Path,
    ) -> bool:
        """Inspect only the frozen members through the SDK's read-only public cache API."""
        return all(
            try_to_load_from_cache(
                identity.id,
                entry.path,
                revision=commit_sha,
                repo_type=identity.type,
                cache_dir=cache_dir,
            )
            is None
            for entry in tree
        )

    def for_transfer(self) -> HubClient:
        """Give prefetch its own real SDK adapter. An injected shared API must be thread-safe."""
        api = self.api if self.transfer_api is None else self.transfer_api()
        return HubClient(api, self.token, self.endpoint)

    def _problem(self, exc: Exception, *, identity: RepositoryIdentity | None = None) -> Problem:
        """Classify a Hub failure against this client's configured access scope."""
        return hub_problem(
            exc,
            identity=identity,
            allow_restricted=self.token.allows_restricted_repositories,
        )

    def whoami(self) -> HubIdentity:
        """Ask the Hub who this run is (docs/security.md Hub adapter boundary).

        Anonymous access is a valid answer, not a failure: `token_mode =
        "optional"` means a missing credential is normal, and an anonymous run
        can archive public content perfectly well.
        """
        if not self.token.has_token:
            return HubIdentity(name="anonymous", authenticated=False)
        try:
            response = self.api.whoami(token=self.token.hub_argument)
        except Exception as exc:
            raise SynchronizationError([self._problem(exc)]) from exc
        return HubIdentity(name=str(response.get("name", "")), authenticated=True)

    def require_identity(self, expected_account: str) -> None:
        """Prove a configured Hub identity before repository access (docs/cli.md sync contract)."""
        if not expected_account:
            return
        identity = self.whoami()
        if problems := identity_problems(identity, expected_account):
            raise SynchronizationError(problems)

    def repository(self, identity: RepositoryIdentity, revision: str) -> RepositoryFacts:
        """Resolve one repository reference to facts this application owns.

        Private and gated content proceeds only when the token was resolved from
        `token_mode = "required"` (`AD-21`). An optional token remains public-only
        so credential installation cannot silently widen archive scope.
        """
        try:
            info = self.api.repo_info(
                identity.id,
                repo_type=identity.type,
                revision=revision,
                token=self.token.hub_argument,
            )
        except Exception as exc:
            raise SynchronizationError([self._problem(exc, identity=identity)]) from exc

        facts = _facts(identity, info)
        if problems := access_problems(
            facts, allow_restricted=self.token.allows_restricted_repositories
        ):
            raise SynchronizationError(problems)
        return facts

    def tree(self, identity: RepositoryIdentity, commit_sha: CommitSha) -> tuple[TreeEntry, ...]:
        """Every file one immutable revision contains (docs/security.md Hub adapter boundary).

        Always against a resolved commit SHA rather than a branch, so the listing
        describes the same immutable revision the download will fetch; a moving
        reference could enumerate one commit and download the next.

        The listing is drained inside the `try`, not after it. `list_repo_tree`
        returns a generator, so the request is made during iteration and a
        repository that disappears between resolution and enumeration raises
        there — outside the block, it would escape as a library exception rather
        than as a coded problem.
        """
        return tree_entries(list(self._tree_rows(identity, commit_sha)), identity=identity)

    def _tree_rows(self, identity: RepositoryIdentity, commit_sha: CommitSha) -> Generator[object]:
        try:
            yield from self.api.list_repo_tree(
                identity.id,
                recursive=True,
                revision=commit_sha,
                repo_type=identity.type,
                token=self.token.hub_argument,
            )
        except Exception as exc:
            raise SynchronizationError([self._problem(exc, identity=identity)]) from exc

    @contextmanager
    def scoped_tree(
        self,
        identity: RepositoryIdentity,
        commit_sha: CommitSha,
        *,
        maximum_rows: int,
        check_current: Callable[[], None],
        publication: bool = False,
    ) -> Iterator[Iterator[TreeEntry]]:
        """Stream normalized files while bounding all upstream rows, including directories."""

        def members(rows: Iterator[object]) -> Iterator[TreeEntry]:
            check_current()
            for count, row in enumerate(rows, 1):
                if count > maximum_rows:
                    message = "the tree exceeds the scoped planning row limit"
                    raise SynchronizationError.single(
                        message,
                        code="HFHUB008",
                        location=identity.selector,
                    )
                if entry := _tree_file(row, identity, publication=publication):
                    yield entry
                if count % 64 == 0:
                    check_current()
            check_current()

        with closing(self._tree_rows(identity, commit_sha)) as rows:
            yield members(rows)

    def estimate(
        self,
        identity: RepositoryIdentity,
        commit_sha: CommitSha,
        *,
        cache_dir: Path,
        max_workers: int,
    ) -> DownloadEstimate:
        """Cost one revision's download without performing it (docs/cli.md sync contract).

        A dry run reads the same cache a real download would write to, so it is
        given the same explicit cache path — an estimate against a different
        cache would report bytes as new that the sync would have reused. It
        creates nothing: an archive root that does not exist yet reports the
        whole revision as new, which is exactly right.

        No allow or ignore filters are passed, here or at the real download
        (docs/security.md Hub adapter boundary). The product contract is repository-complete, so an
        estimate over a subset would be an estimate of the wrong thing.
        """
        try:
            result = self.api.snapshot_download(
                identity.id,
                repo_type=identity.type,
                revision=commit_sha,
                cache_dir=str(cache_dir),
                max_workers=max_workers,
                token=self.token.hub_argument,
                dry_run=True,
            )
        except Exception as exc:
            raise SynchronizationError([self._problem(exc, identity=identity)]) from exc
        if not isinstance(result, list):
            message = (
                f"the dry run for {identity.selector} returned {type(result).__name__} rather "
                f"than a list of file records; `dry_run=True` is what keeps this call from "
                f"downloading, so an unrecognised result is refused rather than interpreted"
            )
            raise SynchronizationError.single(message, code="HFHUB009", location=identity.selector)
        return download_estimate(result)

    def download(
        self,
        identity: RepositoryIdentity,
        commit_sha: CommitSha,
        *,
        cache_dir: Path,
        max_workers: int,
    ) -> Path:
        """Fetch one complete immutable revision into the private cache.

        docs/cli.md sync contract, with every argument docs/security.md Hub adapter boundary
        requires be
        explicit rather than defaulted: the repository id and type, the resolved
        full commit SHA rather than the reference that produced it, the cache
        path, the configured worker count, and the token. No allow or ignore
        filters, because the product contract is repository-complete — there is
        no supported way to archive part of a repository, so there is no argument
        that would express it.

        Resumption is the library's, not this application's. `snapshot_download`
        into a cache that already holds part of this revision continues from what
        is there, which is why the canonical download store is the native Hub
        cache on NFS (`AD-09`) rather than a temporary directory: an interrupted
        run costs the bytes it had not yet fetched, not the whole revision.

        The snapshot path it returns is proven to be inside the cache root before
        it is handed back. Everything downstream — completeness, hashing,
        publication — treats that directory as the source of the revision's
        bytes, and `FS-15` requires a source be shown contained rather than
        assumed to be.
        """
        progress_arguments: dict[str, Any] = {}
        if (progress := transfer_progress(identity, commit_sha, cache_dir)) is not None:
            progress_arguments["tqdm_class"] = _transfer_progress(identity, progress)
        try:
            local = self.api.snapshot_download(
                identity.id,
                repo_type=identity.type,
                revision=commit_sha,
                cache_dir=str(cache_dir),
                max_workers=max_workers,
                token=self.token.hub_argument,
                dry_run=False,
                **progress_arguments,
            )
        except ExecutionControlLost, ExecutionCancelled:
            raise
        except Exception as exc:
            require_download_control()
            raise SynchronizationError([self._problem(exc, identity=identity)]) from exc
        require_download_control()
        return _snapshot_path(local, identity=identity, cache_dir=cache_dir)

    def verify_local(
        self,
        identity: RepositoryIdentity,
        commit_sha: CommitSha,
        *,
        cache_dir: Path,
    ) -> Path:
        """Ask the library to assemble the revision from the cache alone.

        docs/security.md Hub adapter boundary and the ingestion contract. `local_files_only=True`
        makes the
        same
        call the download made, with the network taken away: the library walks
        the revision it knows it fetched and resolves each file out of the cache,
        and reports `IncompleteSnapshotError` when any of them is not really
        there. That is a check this application could not write for itself
        without the thing docs/security.md Hub adapter boundary forbids — parsing the cache's
        private
        layout to find out what a blob or a partial download is called.

        It is deliberately *not* the whole completeness story.
        `hfcache.sync.completeness_problems` independently compares what landed
        against the Hub's tree metadata, because this call proves the library is
        satisfied and says nothing about whether what satisfied it is the path
        set the archive was promised.

        No `max_workers`: nothing is fetched, so there is nothing to parallelize.
        """
        check_transfer_source(identity, commit_sha, cache_dir)
        try:
            local = self.api.snapshot_download(
                identity.id,
                repo_type=identity.type,
                revision=commit_sha,
                cache_dir=str(cache_dir),
                max_workers=1,
                token=self.token.hub_argument,
                dry_run=False,
                local_files_only=True,
            )
        except Exception as exc:
            message = (
                f"the local-only completeness check for {identity.selector} failed: "
                f"{type(exc).__name__}: {exc}. The download reported success, so the cache "
                f"no longer holds every file of the revision it fetched"
            )
            raise SynchronizationError.single(
                message, code="HFSYN001", location=identity.selector
            ) from exc
        return _snapshot_path(local, identity=identity, cache_dir=cache_dir, code="HFSYN001")


def delete_cache_revision(cache_dir: Path, commit_sha: CommitSha) -> int:
    """Remove one revision from the private cache through the supported API.

    docs/security.md Hub adapter boundary and `FS-14`: cache blobs are never removed by path. This
    application does not know which blobs a revision uniquely owns — that is the
    library's bookkeeping, and a revision's blobs are routinely shared with
    revisions that are staying. `delete_revisions` computes the set and this
    executes it, which is the only way to shrink the cache without risking a blob
    another retained revision depends on.

    Returns the bytes the library expected to free, which is what a run report
    records. It is the library's estimate rather than a measurement, and is
    reported as such: on ZFS the space may not return until the snapshots holding
    it expire (the supported cache-retention contract).

    A cache that does not contain the revision is not an error. Prune step 2 is
    idempotent by design — a retried transaction finds it already gone — and
    `delete_revisions` on an absent revision frees nothing and raises nothing.
    """
    require_effect_owner()
    from huggingface_hub import scan_cache_dir  # noqa: PLC0415 - see below

    # Imported here rather than at module scope because `scan_cache_dir` walks
    # the whole cache on call and this is the only place that wants it; a
    # top-level import would suggest the adapter reaches into the cache
    # routinely, and it does not.
    try:
        strategy = scan_cache_dir(cache_dir).delete_revisions(commit_sha)
        strategy.execute()
    except Exception as exc:
        message = (
            f"the cache revision {commit_sha} could not be deleted: {type(exc).__name__}: {exc}. "
            f"Published hardlinks keep the bytes regardless, so the revision is preserved"
        )
        raise RetentionError.single(message, code="HFRET002", location=str(cache_dir)) from exc
    return int(strategy.expected_freed_size)


def delete_cache_revisions(cache_dir: Path, commit_shas: Sequence[CommitSha]) -> int:
    """Remove exact revisions from the private cache in one supported operation.

    Purge uses one cache strategy for the complete repository plan. This keeps
    the cache scan serialized and lets ``huggingface_hub`` account for blobs
    shared by two revisions before it removes anything (`FS-14`).
    """
    require_effect_owner()
    from huggingface_hub import scan_cache_dir  # noqa: PLC0415 - see below

    try:
        strategy = scan_cache_dir(cache_dir).delete_revisions(*commit_shas)
        strategy.execute()
    except Exception as exc:
        revisions = ", ".join(commit_shas)
        message = (
            f"the cache revisions {revisions} could not be deleted: "
            f"{type(exc).__name__}: {exc}. Published hardlinks keep the bytes "
            "regardless, so the revisions are preserved"
        )
        raise RetentionError.single(message, code="HFRET002", location=str(cache_dir)) from exc
    return int(strategy.expected_freed_size)


def _snapshot_path(
    local: object, *, identity: RepositoryIdentity, cache_dir: Path, code: str = "HFHUB009"
) -> Path:
    """Narrow one `snapshot_download` return into a proven snapshot directory.

    Four things are checked under one code, because to an operator they mean one
    thing: the call did not leave a usable snapshot behind. The code is the
    caller's — a download that produced nothing is `HFHUB009`, the same
    observation during the completeness check is `HFSYN001` — since the same
    fact means something different depending on which step noticed it.

    Containment is the one worth explaining. The path is resolved before it is
    compared, because the cache reaches its snapshots through symlinks, and it is
    compared against the resolved cache root this application chose rather than
    trusted as returned. A snapshot directory outside the cache root would be a
    source that the rest of the pipeline reads and publishes from, and `FS-15`
    requires containment be demonstrated rather than assumed — including when
    the value came from a library rather than from a repository.
    """
    where = identity.selector
    if not isinstance(local, str) or not local:
        message = (
            f"the snapshot call for {where} returned {type(local).__name__} rather than a "
            f"path; the revision's bytes are read from that directory, so an unrecognised "
            f"result is refused rather than interpreted"
        )
        raise SynchronizationError.single(message, code=code, location=where)

    snapshot = Path(local)
    try:
        resolved = snapshot.resolve(strict=True)
        root = cache_dir.resolve(strict=True)
    except OSError as exc:
        message = (
            f"the snapshot call for {where} reported {snapshot}, which could not be resolved "
            f"({exc.strerror}); a snapshot that is not there was not downloaded"
        )
        raise SynchronizationError.single(message, code=code, location=where) from exc

    if not resolved.is_relative_to(root):
        message = (
            f"the snapshot call for {where} reported {resolved}, which is outside the private "
            f"cache root {root}; every source the archive publishes from must be contained by "
            f"the root this run approved (`FS-15`)"
        )
        raise SynchronizationError.single(message, code=code, location=where)
    if not resolved.is_dir():
        message = (
            f"the snapshot call for {where} reported {resolved}, which is not a directory; a "
            f"snapshot is the tree the revision's files were written into"
        )
        raise SynchronizationError.single(message, code=code, location=where)
    return resolved


def _facts(identity: RepositoryIdentity, info: object) -> RepositoryFacts:
    """Read the fields this application needs out of one library response.

    A missing or unresolvable `sha` is `HFHUB007` rather than an attribute
    error: it is the one field the whole design depends on, since every path,
    manifest, and reference is keyed by the full commit SHA and an abbreviation
    never reaches disk.
    """
    raw = getattr(info, "sha", None)
    try:
        commit_sha = parse_commit_sha(raw, code="HFHUB007")
    except ValueError as exc:
        message = (
            f"the Hub did not return a full commit SHA for {identity.selector}: {exc}. "
            f"Every path and manifest is keyed by it, and an abbreviation never reaches disk"
        )
        raise SynchronizationError.single(
            message, code="HFHUB007", location=identity.selector
        ) from exc
    modified = getattr(info, "last_modified", None)
    return RepositoryFacts(
        identity=identity,
        commit_sha=commit_sha,
        private=bool(getattr(info, "private", False)),
        gated=bool(getattr(info, "gated", False)),
        last_modified=modified.isoformat() if modified is not None else None,
    )


def access_problems(facts: RepositoryFacts, *, allow_restricted: bool = False) -> list[Problem]:
    """Refuse restricted metadata unless configuration explicitly enabled it.

    Separated from the call so the policy is testable without a Hub. Public
    scope remains the default even when an optional credential exists; only the
    required-token path sets ``allow_restricted`` (`AD-21`).
    """
    if not (facts.private or facts.gated):
        return []
    if allow_restricted:
        return []
    kind = "private" if facts.private else "gated"
    message = (
        f"{facts.identity.selector} is {kind}, but restricted repository scope is not enabled; "
        "set hub.token_mode = 'required' and supply an authorized credential"
    )
    return [Problem(code="HFHUB006", message=message, location=facts.identity.selector)]


def tree_entries(
    raw: Sequence[object], *, identity: RepositoryIdentity | None = None
) -> tuple[TreeEntry, ...]:
    """Normalize a repository tree listing into this application's own type.

    Directories are dropped: the archive publishes files, and a directory in the
    listing is a container the path grammar reconstructs on its own.

    A file entry carrying no path is `HFHUB008` — "tree metadata missing or
    incomplete" — rather than an empty string. The listing is what docs/cli.md sync contract calls
    the exact repository path set, and every later step joins those
    names onto a filesystem path; an empty one would reach that join looking like
    a legitimate name for the tree's own root.

    An empty *listing* is not refused here. A repository with no files is a
    truthful answer to "what does this revision contain", and `plan` reports it
    as such; whether an empty revision is worth publishing is a question for the
    package that publishes one, not for the call that reads the metadata.
    """
    entries = (entry for item in raw if (entry := _tree_file(item, identity)) is not None)
    return tuple(sorted(entries, key=lambda entry: entry.path))


def _tree_file(
    item: object, identity: RepositoryIdentity | None, *, publication: bool = False
) -> TreeEntry | None:
    size = getattr(item, "size", None)
    if size is None:
        return None
    path = str(getattr(item, "path", "") or "")
    if not path:
        where = identity.selector if identity else None
        message = (
            f"the Hub returned a file entry with no path for {where or 'the repository'}; "
            f"the tree listing is the exact path set every later step is built from"
        )
        raise SynchronizationError.single(message, code="HFHUB008", location=where)
    lfs = getattr(item, "lfs", None)
    if (
        publication
        and lfs is not None
        and (
            not isinstance(getattr(lfs, "sha256", None), str)
            or type(getattr(lfs, "size", None)) is not int
            or lfs.size != size
        )
    ):
        message = "the immutable tree contains incomplete or inconsistent LFS metadata"
        raise SynchronizationError.single(message, code="HFHUB008", location=path)
    return TreeEntry(
        path=path,
        size=int(size),
        git_oid=_text(getattr(item, "blob_id", None)),
        lfs_sha256=_text(getattr(lfs, "sha256", None)),
        lfs_pointer_size=getattr(lfs, "pointer_size", None) if publication else None,
        xet_hash=_text(getattr(item, "xet_hash", None)),
    )


def _text(value: object) -> str | None:
    """One optional library string, normalised to `str | None`.

    The Hub supplies each identifier for some files and not others — `lfs` is
    absent on a small file, `xet_hash` on a repository not using Xet — so the
    absent case is the common one and must not become the string `"None"`.
    """
    return str(value) if value else None


def download_estimate(raw: Sequence[object]) -> DownloadEstimate:
    """Aggregate one `snapshot_download(dry_run=True)` result.

    Read through `getattr` for the same reason the rest of this module is: these
    are library records, and the three fields this application needs from them
    are named once, here. `will_download` is the library's own answer to "is
    this file already cached", which is a question about the cache's internal
    layout that docs/security.md Hub adapter boundary forbids this application from answering for
    itself by parsing directory names.
    """
    sizes = [
        (int(getattr(item, "file_size", 0) or 0), bool(getattr(item, "will_download", False)))
        for item in raw
    ]
    return DownloadEstimate(
        file_count=len(sizes),
        logical_bytes=sum(size for size, _ in sizes),
        new_bytes=sum(size for size, downloads in sizes if downloads),
    )


# --------------------------------------------------------------------------- #
# Reachability (`doctor` checks 15-17)
# --------------------------------------------------------------------------- #

TLS_PORT: Final = 443
CONNECT_TIMEOUT_SECONDS: Final = 10.0
"""Long enough for a slow network, short enough that `doctor` still answers.

`doctor` is what an operator runs when something is already wrong, so it must
finish. A scheduled sync has its own retry budget and does not depend on this.
"""


def endpoint_host(endpoint: str) -> str:
    """The host `hub.endpoint` names.

    Configuration has already proven the endpoint is a well-formed `https://`
    URL (`HFCFG014`), so this parses rather than validates.
    """
    return urlsplit(endpoint).hostname or ""


def endpoint_port(endpoint: str) -> int:
    """The configured HTTPS port, already validated by `HubConfig` (`HFCFG014`)."""
    port = urlsplit(endpoint).port
    return port if port is not None else TLS_PORT


def resolve_host(host: str) -> tuple[str, ...]:
    """Resolve a hostname, or report `HFHUB001`.

    DNS is separated from the TLS connection because they fail for unrelated
    reasons and an operator fixes them in different places: one is a resolver or
    a search domain, the other a certificate, a proxy, or a firewall.
    """
    try:
        infos = socket.getaddrinfo(host, TLS_PORT, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        message = f"{host} did not resolve: {exc.strerror or exc}"
        raise SynchronizationError.single(message, code="HFHUB001", location=host) from exc
    return tuple(sorted({str(info[4][0]) for info in infos}))


def verify_tls(
    host: str,
    *,
    port: int = TLS_PORT,
    timeout: float = CONNECT_TIMEOUT_SECONDS,
    context: ssl.SSLContext | None = None,
) -> str:
    """Connect and verify the certificate, or report `HFHUB002`.

    Verification is the default context's, with hostname checking on: the point
    is to prove the deployment's trust store and clock agree with the Hub's
    certificate, and a check that disabled verification would prove nothing.

    `port` selects the configured HTTPS authority. `context` lets a test perform
    a *real* handshake against a local server with its own certificate authority.
    Injecting the trust anchor rather than the answer keeps the test honest —
    the code under test still verifies against a CA the test created.
    """
    verifier = ssl.create_default_context() if context is None else context
    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            verifier.wrap_socket(raw, server_hostname=host) as secured,
        ):
            certificate = secured.getpeercert() or {}
            version = secured.version() or "unknown"
    except (OSError, ssl.SSLError) as exc:
        message = f"the TLS connection to {host} could not be verified: {exc}"
        raise SynchronizationError.single(message, code="HFHUB002", location=host) from exc
    return f"{version}, certificate valid until {certificate.get('notAfter', 'unknown')}"


def identity_problems(identity: HubIdentity, expected_account: str) -> list[Problem]:
    """Refuse a run whose Hub identity is not the one configured (`HFHUB003`).

    Only checked when `hub.expected_account` is set, which is what makes it
    optional. It exists so a credential swapped by mistake is caught before a
    scheduled run archives content under the wrong account's rate limits and
    permissions, rather than after.
    """
    if not expected_account or identity.name == expected_account:
        return []
    message = (
        f"the Hub reports this run as {identity.name!r}, but hub.expected_account is "
        f"{expected_account!r}; the credential in use is not the one configured"
    )
    return [Problem(code="HFHUB003", message=message, location="hub.expected_account")]
