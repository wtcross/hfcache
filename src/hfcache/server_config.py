"""Strict restart-only server policy and freshly loaded archive snapshots.

`docs/server.md`, server configuration authority and decision 112 separate transport/auth authority
from archive policy. This module neither starts a listener nor resolves secrets.
"""

import ipaddress
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, NoReturn, Self
from urllib.parse import urlsplit

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from hfcache.config import ApplicationConfig, load_config
from hfcache.errors import ConfigurationError, Problem

_CREDENTIAL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")
_HOST = re.compile(r"(?:[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?|\[[0-9a-fA-F:]+\])")
_MAX_WEB_ORIGIN_BYTES = 4096
_MAX_WEB_PREFIX_BYTES = 1024


def _invalid(message: str) -> NoReturn:
    raise ValueError(message) from None


def _path(value: object) -> Path:
    if not isinstance(value, str):
        _invalid("path must be an absolute normalized string")
    pure = PurePosixPath(value)
    if (
        not pure.is_absolute()
        or str(pure) != value
        or ".." in pure.parts
        or value == "/"
        or "\\" in value
        or any(not character.isprintable() for character in value)
    ):
        _invalid("path must be absolute, normalized and below the filesystem root")
    return Path(value)


def _array(value: object) -> object:
    return tuple(value) if isinstance(value, list) else value


def _schema(value: object) -> int:
    if type(value) is not int or value != 1:
        _invalid("schema_version must be integer 1")
    return value


def _socket_mode(value: object) -> int:
    if type(value) is not int:
        _invalid("socket_mode must be an integer POSIX mode")
    return value


def _basic_origin(value: object) -> str:
    """Require browser-canonical HTTPS origin text, never normalize authority silently."""
    if not isinstance(value, str) or not value.isascii() or any(c.isspace() for c in value):
        _invalid("Basic origin must be one canonical HTTPS origin")
    try:
        parsed = urlsplit(value)
        canonical = str(AnyHttpUrl(value)).removesuffix("/")
    except ValueError:
        _invalid("Basic origin must be one canonical HTTPS origin")
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or canonical != value
    ):
        _invalid("Basic origin must be one canonical HTTPS origin")
    return value


AbsolutePath = Annotated[Path, BeforeValidator(_path)]
StringArray = Annotated[tuple[str, ...], BeforeValidator(_array)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class CredentialSource(_Strict):
    """One explicit source, never a literal secret or ambient Hub discovery."""

    file: AbsolutePath | None = None
    systemd_name: str | None = None

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.file is None) == (self.systemd_name is None):
            _invalid("credential source requires exactly one file or systemd_name")
        if self.systemd_name is not None and (
            not _CREDENTIAL_NAME.fullmatch(self.systemd_name) or self.systemd_name in {".", ".."}
        ):
            _invalid("systemd credential name has invalid grammar")
        return self


class ServerCredentials(_Strict):
    writer: CredentialSource
    reader: CredentialSource | None = None
    mcp_reader: CredentialSource | None = None


class BasicConfig(_Strict):
    """One optional restart-only human provider; no plaintext or hash in server TOML."""

    origin: Annotated[str, BeforeValidator(_basic_origin)]
    administrator: CredentialSource


class TLSConfig(_Strict):
    certificate: AbsolutePath
    private_key: AbsolutePath


class ListenerConfig(_Strict):
    unix_enabled: bool = True
    unix_socket: AbsolutePath = Path("/run/hfcache/api.sock")
    socket_mode: Annotated[Literal[0o600, 0o660], BeforeValidator(_socket_mode)] = 0o660
    tcp_enabled: bool = True
    tcp_host: str = "127.0.0.1"
    tcp_port: int = Field(default=8787, ge=1, le=65535)
    tls: TLSConfig | None = None
    proxy_tls: bool = False
    allowed_hosts: StringArray = ("localhost", "127.0.0.1", "[::1]")
    allowed_origins: StringArray = ()
    trusted_proxies: StringArray = ()
    root_path: str = ""

    @model_validator(mode="after")
    def exposure_policy(self) -> Self:  # noqa: PLR0912 - coupled listener safety policy
        strings = (
            *self.allowed_hosts,
            *self.allowed_origins,
            *self.trusted_proxies,
            self.root_path,
            self.tcp_host,
        )
        if any(not character.isprintable() for value in strings for character in value):
            _invalid("listener strings cannot contain control characters")
        if not self.unix_enabled and not self.tcp_enabled:
            _invalid("at least one Unix or TCP listener must be configured")
        if not self.allowed_hosts or len(set(self.allowed_hosts)) != len(self.allowed_hosts):
            _invalid("allowed_hosts must contain distinct explicit host names")
        if any(not _HOST.fullmatch(host) for host in self.allowed_hosts):
            _invalid("allowed_hosts must contain host names without wildcard, port or URL")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            try:
                port = parsed.port
            except ValueError:
                _invalid("allowed_origins contains an invalid port")
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path
                or parsed.query
                or parsed.fragment
                or (port is not None and port < 1)
                or "*" in origin
                or any(character.isspace() for character in origin)
            ):
                _invalid("allowed_origins must be exact HTTP(S) origins without userinfo")
        for proxy in self.trusted_proxies:
            try:
                network = ipaddress.ip_network(proxy, strict=True)
            except ValueError:
                _invalid("trusted_proxies must contain explicit IP addresses or networks")
            if network.prefixlen == 0:
                _invalid("trusted_proxies cannot trust every address")
        if self.root_path and (
            not self.root_path.startswith("/")
            or self.root_path.startswith("//")
            or self.root_path.endswith("/")
            or str(PurePosixPath(self.root_path)) != self.root_path
            or ".." in PurePosixPath(self.root_path).parts
            or any(character in self.root_path for character in "?#\\%")
            or any(character.isspace() for character in self.root_path)
        ):
            _invalid("root_path must be empty or a normalized absolute URL path prefix")
        loopback = True
        try:
            loopback = ipaddress.ip_address(self.tcp_host).is_loopback
        except ValueError:
            _invalid("tcp_host must be an explicit IP address")
        if self.proxy_tls and (
            not self.tcp_enabled or not loopback or not self.trusted_proxies or self.tls is not None
        ):
            _invalid("proxy_tls requires loopback TCP, explicit trusted proxies and no direct TLS")
        if not loopback and self.tls is None:
            _invalid("off-host TCP requires direct TLS; a TLS proxy must connect over loopback")
        return self

    @property
    def unix_address(self) -> Path | None:
        """Effective Unix listener, disabled explicitly rather than with a path sentinel."""
        return self.unix_socket if self.unix_enabled else None

    @property
    def tcp_address(self) -> tuple[str, int] | None:
        """Effective TCP address; binding remains the server's API-006 responsibility."""
        return (self.tcp_host, self.tcp_port) if self.tcp_enabled else None


class ServerLimits(_Strict):
    max_request_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    max_page_size: int = Field(default=1000, ge=1, le=10000)
    metadata_workers: int = Field(default=4, ge=1, le=32)
    metadata_queue: int = Field(default=32, ge=1, le=1024)
    max_queued_operations: int = Field(default=16, ge=0, le=64)
    retained_terminal_operations: int = Field(default=1000, ge=1, le=100000)
    shutdown_timeout_seconds: int = Field(default=300, ge=1, le=86400)
    max_response_bytes: int = Field(default=8388608, ge=1024, le=67108864)
    max_artifact_bytes: int = Field(default=67108864, ge=1024, le=1073741824)
    max_scan_entries: int = Field(default=10000, ge=10, le=1000000)
    operation_max_receipt_bytes: int = Field(default=1048576, ge=4096, le=16777216)
    operation_max_result_bytes: int = Field(default=8388608, ge=1024, le=67108864)
    operation_max_events: int = Field(default=256, ge=1, le=10000)
    operation_max_event_bytes: int = Field(default=2048, ge=256, le=65536)
    operation_max_store_bytes: int = Field(default=268435456, ge=1048576, le=17179869184)
    operation_retention_days: int = Field(default=30, ge=1, le=36500)


class VerificationExecutorConfig(_Strict):
    unix_socket: AbsolutePath = Path("/run/hfcache/verification.sock")
    expected_peer_uid: int | None = Field(default=None, ge=0)
    expected_socket_owner_uid: int | None = Field(default=None, ge=0)
    timeout_seconds: float = Field(default=5.0, gt=0, le=60, allow_inf_nan=False)
    poll_seconds: float = Field(default=0.2, gt=0, le=60, allow_inf_nan=False)
    max_frame_bytes: int = Field(default=16777216, ge=1024, le=16777216)


class WebConfig(_Strict):
    """Explicit restart-only immutable artifact; disabled settings perform no I/O."""

    enabled: bool = False
    asset_root: AbsolutePath | None = None
    manifest_sha256: str | None = None

    @model_validator(mode="after")
    def indexed_artifact(self) -> Self:
        if (
            self.manifest_sha256 is not None
            and re.fullmatch(r"[a-f0-9]{64}", self.manifest_sha256) is None
        ):
            _invalid("web manifest_sha256 must be one lowercase SHA256")
        if self.enabled and (self.asset_root is None or self.manifest_sha256 is None):
            _invalid("enabled web requires an explicit asset_root and manifest_sha256")
        return self


class HostHelperConfig(_Strict):
    """Explicit fixed helper opt-in; no caller-selected socket or authority source."""

    enabled: bool = False
    profile: Literal["native", "rootless"] | None = None
    deployment_sha256: str | None = None
    api_host_gid: int | None = Field(default=None, ge=1, le=4294967294)

    @model_validator(mode="after")
    def explicit_binding(self) -> Self:
        values = (self.profile, self.api_host_gid)
        if self.enabled and any(value is None for value in values):
            _invalid("enabled host helper requires explicit profile and host group")
        if not self.enabled and (
            any(value is not None for value in values) or self.deployment_sha256 is not None
        ):
            _invalid("disabled host helper accepts no inactive authority parameters")
        if (
            self.deployment_sha256 is not None
            and re.fullmatch(r"[a-f0-9]{64}", self.deployment_sha256) is None
        ):
            _invalid("host helper deployment hash must be one lowercase SHA256")
        return self


class ReadIndexConfig(_Strict):
    """Restart-only local projection ownership; legacy mode opens no database."""

    profile: Literal["legacy", "indexed"] = "legacy"
    directory: AbsolutePath | None = None
    readers: int = Field(default=8, ge=1, le=32)
    writer_queue: int = Field(default=8, ge=1, le=128)
    busy_timeout_ms: int = Field(default=250, ge=1, le=5000)
    query_timeout_ms: int = Field(default=1000, ge=1, le=10000)
    startup_timeout_ms: int = Field(default=30000, ge=1, le=300000)
    max_result_rows: int = Field(default=10001, ge=1, le=100001)
    max_result_bytes: int = Field(default=8388608, ge=1024, le=67108864)
    wal_limit_bytes: int = Field(default=67108864, ge=1048576, le=1073741824)
    reconcile_interval_seconds: int = Field(default=60, ge=1, le=3600)
    collection_timeout_seconds: int = Field(default=30, ge=1, le=300)
    import_timeout_seconds: int = Field(default=30, ge=1, le=300)
    collection_max_entries: int = Field(default=100000, ge=1, le=1000000)
    collection_max_artifact_bytes: int = Field(default=67108864, ge=1024, le=1073741824)
    collection_max_total_bytes: int = Field(default=268435456, ge=1024, le=1073741824)

    @model_validator(mode="after")
    def explicit_directory(self) -> Self:
        if (self.profile == "indexed") != (self.directory is not None):
            _invalid("indexed profile requires an explicit local read-index directory")
        return self


class NativeHandoverConfig(_Strict):
    """Separately enrolled, host-local operator control for the native issuer."""

    socket: AbsolutePath
    approval_directory: AbsolutePath
    receipt_directory: AbsolutePath

    def require_separate_paths(self, protected: tuple[Path, ...]) -> None:
        paths = (self.socket, self.approval_directory, self.receipt_directory)
        for pos, path in enumerate(paths):
            if any(
                path.is_relative_to(other) or other.is_relative_to(path)
                for other in (*paths[:pos], *protected)
            ):
                _invalid("native handover paths must be separate from protected resources")


class JobConcurrencyConfig(_Strict):
    """Aggregate limits for the qualified two-slot native worker profile."""

    max_workflows: int = Field(default=1, ge=1, le=2)
    max_transfers: int = Field(default=1, ge=1, le=2)
    max_hashes: int = Field(default=1, ge=1, le=2)


class JobRuntimeConfig(_Strict):
    """Restart-only private worker bindings; never editable Library intent."""

    worker_secret: CredentialSource
    writer_socket: AbsolutePath
    verifier_socket: AbsolutePath
    companion_lock: AbsolutePath
    instance_lock_directory: AbsolutePath
    writer_uid: int = Field(ge=0)
    verifier_uid: int = Field(ge=0)
    qualification_file: AbsolutePath | None = None
    concurrency: JobConcurrencyConfig | None = Field(default=None, exclude_if=lambda v: v is None)
    handover: NativeHandoverConfig | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def separate_roles(self) -> Self:
        if self.concurrency is not None and self.handover is None:
            _invalid("concurrency limits require a commissioned native handover endpoint")
        paths = (self.writer_socket, self.verifier_socket, self.companion_lock)
        if len(set(paths)) != len(paths):
            _invalid("private worker endpoints and companion lock must be distinct")
        return self


def _selection_file() -> Path:
    from hfcache.authority_guard import DEFAULT_SELECTION_FILE  # noqa: PLC0415 - pure default

    return DEFAULT_SELECTION_FILE


def _stock_marker_enabled(value: object) -> Literal[True]:
    if value is not True:
        _invalid("stock marker projection must be explicitly enabled")
    return True


class AuthorityConfig(_Strict):
    """Explicit protected authority selection; absence never selects a database."""

    profile: Literal["legacy", "database"] = "legacy"
    selection_file: AbsolutePath = Field(default_factory=_selection_file)
    execution_mode: Literal["paused", "running"] = "paused"
    rootless_stock_marker: (
        Annotated[Literal[True], BeforeValidator(_stock_marker_enabled)] | None
    ) = None
    jobs: JobRuntimeConfig | None = None
    _source_selection_file: Path | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def explicit_runtime(self, info: ValidationInfo) -> Self:
        expected = _selection_file()
        if isinstance(info.context, dict) and "authority_selection_file" in info.context:
            expected = info.context["authority_selection_file"]
            from hfcache.authority_guard import (  # noqa: PLC0415 - private constructor context
                PRODUCTION_SELECTION_FILE,
            )

            if expected == PRODUCTION_SELECTION_FILE:
                _invalid("source fixture selection must remain outside the production control path")
            private = self.__pydantic_private__
            if private is None:
                _invalid("source fixture validation context is unavailable")
            private["_source_selection_file"] = expected
        if self.selection_file != expected:
            _invalid("all authority guards require the same fixed protected selection path")
        if self.profile == "legacy":
            if self.jobs is not None or self.execution_mode != "paused":
                _invalid("legacy authority cannot configure a database worker runtime")
        elif self.jobs is None or (
            self.execution_mode == "running" and self.jobs.qualification_file is None
        ):
            _invalid(
                "database authority requires explicit private worker bindings and qualification"
            )
        return self


class StorageTargetsConfig(_Strict):
    """Restart-only storage resources and explicit native provider selection."""

    profile: Literal["disabled", "database"] = "disabled"
    policy_file: AbsolutePath | None = None
    provider: Literal["disabled", "native"] = "disabled"
    execution: Literal["disabled", "native"] = Field(
        default="disabled", exclude_if=lambda value: value == "disabled"
    )

    @model_validator(mode="after")
    def explicit_policy(self) -> Self:
        if self.profile == "disabled" and self.policy_file is not None:
            _invalid("disabled storage targets accept no inactive provider policy")
        if self.execution == "native" and (
            self.provider != "native" or self.profile != "database" or self.policy_file is None
        ):
            _invalid(
                "native target execution requires the same selected native provider and policy"
            )
        if self.provider == "native" and (self.profile != "database" or self.policy_file is None):
            _invalid(
                "native storage provider requires database storage targets and a protected policy"
            )
        return self


class ServerConfig(_Strict):
    schema_version: Annotated[Literal[1], BeforeValidator(_schema)]
    archive_config: AbsolutePath = Path("/etc/hfcache/config.toml")
    state_directory: AbsolutePath = Path("/var/lib/hfcache/api")
    credentials: ServerCredentials
    basic: BasicConfig | None = None
    web: WebConfig = Field(default_factory=WebConfig)
    host_helper: HostHelperConfig = Field(default_factory=HostHelperConfig)
    read_index: ReadIndexConfig = Field(default_factory=ReadIndexConfig)
    authority: AuthorityConfig = Field(default_factory=AuthorityConfig)
    storage_targets: StorageTargetsConfig = Field(default_factory=StorageTargetsConfig)
    listener: ListenerConfig = Field(default_factory=ListenerConfig)
    limits: ServerLimits = Field(default_factory=ServerLimits)
    verification: VerificationExecutorConfig = Field(default_factory=VerificationExecutorConfig)
    maintenance_enabled: bool = False
    interactive_docs: bool = False
    mcp_enabled: bool = False
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    @model_validator(mode="after")
    def separate_authority(self) -> Self:
        authority = self.authority
        if authority.rootless_stock_marker is True and not (
            authority.profile == "database"
            and authority.execution_mode == "paused"
            and authority._source_selection_file is None  # noqa: SLF001 - exclude fixture selection
            and self.read_index.profile == "indexed"
            and self.host_helper.enabled
            and self.host_helper.profile == "rootless"
            and self.storage_targets.profile == "database"
            and self.storage_targets.provider == "disabled"
        ):
            _invalid("stock marker projection requires the paused, enrolled rootless controller")
        if authority.profile == "database" and self.read_index.profile != "indexed":
            _invalid("database authority requires the explicit indexed controller profile")
        if self.storage_targets.profile == "database" and (
            authority.profile != "database" or self.read_index.profile != "indexed"
        ):
            _invalid("storage targets require selected database authority and indexed reads")
        if self.storage_targets.execution == "native" and (
            self.host_helper.enabled or authority.jobs is None or authority.rootless_stock_marker
        ):
            _invalid(
                "native target job execution requires dedicated database workers and no host helper"
            )
        if self.storage_targets.provider == "native" and (
            (authority.execution_mode != "paused" and self.storage_targets.execution != "native")
            or self.host_helper.enabled
        ):
            _invalid(
                "native storage provider requires paused authority and disabled public host helper"
            )
        roots = [self.state_directory]
        if self.read_index.directory is not None:
            roots.append(self.read_index.directory)
        if any(authority.selection_file.is_relative_to(root) for root in roots):
            _invalid("authority selection must be outside database and operation state")
        jobs = authority.jobs
        if jobs is not None:
            if jobs.handover is not None:
                if (
                    jobs.qualification_file is None
                    or authority.execution_mode != "running"
                    or self.storage_targets.execution != "native"
                    or self.storage_targets.provider != "native"
                    or self.host_helper.enabled
                ):
                    _invalid("native handover requires qualified native job and provider execution")
                jobs.handover.require_separate_paths(
                    (
                        *roots,
                        authority.selection_file,
                        jobs.writer_socket,
                        jobs.verifier_socket,
                        jobs.companion_lock,
                        jobs.instance_lock_directory,
                        jobs.qualification_file,
                        self.archive_config,
                        self.listener.unix_socket,
                        self.verification.unix_socket,
                        *((self.web.asset_root,) if self.web.asset_root is not None else ()),
                    )
                )
            if any(
                path.is_relative_to(root)
                for path in (
                    jobs.writer_socket,
                    jobs.verifier_socket,
                    jobs.companion_lock,
                    jobs.instance_lock_directory,
                )
                for root in roots
            ):
                _invalid("private worker bindings must be outside database and operation state")
            sources = (
                self.credentials.writer,
                self.credentials.reader,
                self.credentials.mcp_reader,
            )
            if jobs.worker_secret in sources or (
                self.basic is not None and jobs.worker_secret == self.basic.administrator
            ):
                _invalid("worker secret source must be distinct from HTTP credentials")
        return self

    @model_validator(mode="after")
    def fixed_host_configuration(self) -> Self:
        if self.host_helper.enabled and self.archive_config != Path("/etc/hfcache/config.toml"):
            _invalid("host helper requires the fixed installed archive configuration")
        return self

    @model_validator(mode="after")
    def mcp_requires_credential(self) -> Self:
        if self.mcp_enabled and self.credentials.mcp_reader is None:
            _invalid("mcp_enabled requires a distinct mcp_reader credential source")
        return self

    @model_validator(mode="after")
    def basic_listener_policy(self) -> Self:
        if self.basic is not None:
            parsed = urlsplit(self.basic.origin)
            hostname = parsed.hostname or ""
            host = f"[{hostname}]" if ":" in hostname else hostname
            if self.basic.origin not in self.listener.allowed_origins or host not in {
                item.lower() for item in self.listener.allowed_hosts
            }:
                _invalid("Basic origin requires explicit matching listener Host and Origin policy")
        return self

    @model_validator(mode="after")
    def web_policy(self) -> Self:
        if self.web.enabled and (
            self.basic is None
            or len(self.basic.origin.encode("ascii")) > _MAX_WEB_ORIGIN_BYTES
            or len(self.listener.root_path.encode("utf-8")) > _MAX_WEB_PREFIX_BYTES
        ):
            _invalid("enabled web requires Basic and bounded origin/prefix metadata")
        return self


def validate_server_config_mapping(
    mapping: dict[str, Any], *, authority_selection_file: Path | None = None
) -> ServerConfig:
    """Validate without copying secret-like input values into diagnostic output."""
    try:
        context = (
            {"authority_selection_file": authority_selection_file}
            if authority_selection_file is not None
            else None
        )
        return ServerConfig.model_validate(mapping, context=context)
    except ValidationError as exc:
        problems = []
        for error in exc.errors(include_input=False, include_context=False):
            # Even unknown key names are untrusted. Diagnostics identify a known
            # schema location only, never echo caller-selected values/keys.
            location = ".".join(str(item) for item in error["loc"] if isinstance(item, int))
            code = "HFCFG003" if error["type"] == "extra_forbidden" else "HFCFG005"
            if error["loc"] == ("schema_version",):
                code = "HFCFG004"
            problems.append(
                Problem(code, "invalid server configuration field", location=location or None)
            )
        raise ConfigurationError(problems) from None


def load_server_config(path: Path, *, authority_selection_file: Path | None = None) -> ServerConfig:
    """Load an operator-owned TOML file; syntax errors never echo source text."""
    try:
        raw = path.read_bytes()
    except OSError:
        message = "server configuration is missing or unreadable"
        raise ConfigurationError.single(message, code="HFCFG001") from None
    try:
        mapping = tomllib.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, tomllib.TOMLDecodeError:
        message = "server configuration is not valid UTF-8 TOML"
        raise ConfigurationError.single(message, code="HFCFG002") from None
    return validate_server_config_mapping(
        mapping, authority_selection_file=authority_selection_file
    )


@dataclass(frozen=True, slots=True)
class PolicySnapshot:
    """One immutable installed archive policy; safe for admission evidence."""

    config: ApplicationConfig
    fingerprint: str


@dataclass(frozen=True, slots=True)
class InstalledPolicy:
    """Reload per admission, while retaining the startup storage authority."""

    path: Path
    root: Path
    archive_id: str

    @classmethod
    def open(cls, server: ServerConfig) -> Self:
        policy = load_config(server.archive_config)
        return cls(server.archive_config, policy.storage.archive_root, policy.storage.archive_id)

    def snapshot(self) -> PolicySnapshot:
        config = load_config(self.path)
        if config.storage.archive_root != self.root or config.storage.archive_id != self.archive_id:
            message = "archive root or UUID changed; restart the server before new archive work"
            raise ConfigurationError.single(message, code="HFCFG005")
        return PolicySnapshot(config, config.fingerprint())
