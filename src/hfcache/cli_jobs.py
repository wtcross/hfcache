"""API-backed jobs-v1 commands preserve admission and read evidence (INV-006/025)."""

import sys
from typing import TYPE_CHECKING, Annotated, Literal, NoReturn

import typer

from hfcache import cli_client
from hfcache.client_errors import UncertainSubmission
from hfcache.client_jobs import DurableJobClient
from hfcache.errors import ConfigurationError, HfcacheError
from hfcache.identity import parse_run_id
from hfcache.job_models import (
    MAX_JOB_ITEMS,
    JobHeader,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.models import serialize
from hfcache.redaction import is_sanitized_json, redact_text

if TYPE_CHECKING:
    from hfcache.cli import GlobalOptions
    from hfcache.client_jobs import DurableSubmission, JobRead

jobs_app = typer.Typer(
    name="jobs", help="Submit durable work and read server-owned jobs.", no_args_is_help=True
)
submit_app = typer.Typer(
    name="submit",
    help="Retain saved intent as a durable job; returns admission only.",
    no_args_is_help=True,
)
jobs_app.add_typer(submit_app)


def _options(ctx: typer.Context) -> GlobalOptions:
    from hfcache.cli import _options as root_options  # noqa: PLC0415 - root graph loads this group

    return root_options(ctx)


def _started_at() -> str:
    from hfcache.cli import utc_now  # noqa: PLC0415 - defer root callback binding

    return utc_now()


def _fail(
    ctx: typer.Context,
    command: str,
    started_at: str,
    error: HfcacheError,
    data: dict[str, str] | None = None,
) -> NoReturn:
    from hfcache.cli import _report_failure  # noqa: PLC0415 - defer root callbacks

    _report_failure(ctx, command, started_at, error, data)


def _show[DataT](
    ctx: typer.Context, read: JobRead[DataT], *, lines: dict[str, str], rows: tuple[str, ...] = ()
) -> None:
    from hfcache.cli import _show_result  # noqa: PLC0415 - exact server Envelope, no new invocation

    _show_result(ctx, read.response.envelope, lines=lines, rows=rows)


def _check(options: GlobalOptions, *, submitting: bool = False) -> None:
    cli_client.check_job_options(options, submitting=submitting, scope_read=not submitting)
    if options.wait_timeout is not None:
        message = "jobs commands do not wait; --wait-timeout is not accepted"
        raise ConfigurationError.single(message, code="HFARG002")


def _selection(values: list[str] | None) -> JobSubmission:
    try:
        return JobSubmission.model_validate(
            {"schema_version": 1, "namespace": "jobs-v1", "selectors": values or []}
        )
    except ValueError, HfcacheError:
        message = "jobs require at most 100 whole-repository selectors without SHA suffixes"
        raise ConfigurationError.single(message, code="HFARG002") from None


def _identifier(value: str) -> str:
    try:
        return parse_run_id(value)
    except HfcacheError, ValueError:
        message = "jobs require a canonical job ID"
        raise ConfigurationError.single(message, code="HFARG002") from None


def _verification(values: list[str] | None) -> JobVerificationSubmission:
    message = "jobs verification requires one immutable revision selector"
    if values is None or len(values) != 1:
        raise ConfigurationError.single(message, code="HFARG002")
    try:
        return JobVerificationSubmission.model_validate(
            {
                "schema_version": 1,
                "namespace": "jobs-v1",
                "mode": "revision",
                "revision": values[0],
            }
        )
    except ValueError, HfcacheError:
        raise ConfigurationError.single(message, code="HFARG002") from None


def _admission(submitted: DurableSubmission) -> str:
    payload = {
        "schema_version": 1,
        "kind": "job_admission",
        "idempotency_key": submitted.key,
        "acceptance": submitted.acceptance.model_dump(mode="json"),
    }
    if not is_sanitized_json(payload):
        route = "/api/v2/jobs/" + {
            "sync": "syncs",
            "plan": "plans",
            "verify": "verifications",
        }.get(submitted.acceptance.job.command.value, "")
        raise UncertainSubmission(submitted.key, route)
    return serialize(payload, indent=None)


def _submit(
    ctx: typer.Context, command: Literal["sync", "plan", "verify"], selectors: list[str] | None
) -> None:
    started_at = _started_at()
    options = _options(ctx)
    job_id = None
    try:
        _check(options, submitting=True)
        body = _verification(selectors) if command == "verify" else _selection(selectors)
        with cli_client.connect(options) as api:
            submitted = DurableJobClient(api).submit(
                command,
                body,
                key=options.idempotency_key,
                on_key=lambda key: typer.echo("Idempotency key: " + redact_text(key), err=True),
            )
        job_id = submitted.acceptance.job.job_id
        encoded = _admission(submitted)
    except HfcacheError as error:
        safe_id = job_id if job_id is not None and redact_text(job_id) == job_id else None
        if safe_id is not None:
            typer.echo("Job: " + safe_id, err=True)
        _fail(
            ctx,
            "jobs submit " + command,
            started_at,
            error,
            {"job_id": safe_id} if safe_id else None,
        )
    typer.echo("Job: " + redact_text(job_id), err=True)
    if options.json_output:
        sys.stdout.write(encoded)
    elif not options.quiet:
        acceptance = submitted.acceptance
        label = (
            "Accepted"
            if acceptance.created
            else ("Coalesced with" if acceptance.coalesced else "Existing")
        )
        typer.echo(f"{label} job {job_id} ({acceptance.job.state.value})")


@submit_app.command("sync")
def submit_sync(
    ctx: typer.Context,
    selectors: Annotated[
        list[str] | None,
        typer.Argument(help="Saved whole-repository selectors; omit for all enabled entries."),
    ] = None,
) -> None:
    """Admit Sync using saved versions. Returning does not imply execution success."""
    _submit(ctx, "sync", selectors)


@submit_app.command("plan")
def submit_plan(
    ctx: typer.Context,
    selectors: Annotated[
        list[str] | None,
        typer.Argument(help="Saved whole-repository selectors; no candidate file."),
    ] = None,
) -> None:
    """Admit a Plan of saved intent and return its durable job identity."""
    _submit(ctx, "plan", selectors)


@submit_app.command("verify")
def submit_verify(
    ctx: typer.Context,
    revision: Annotated[str, typer.Argument(help="Archived TYPE:ID@SHA to verify offline.")],
) -> None:
    """Admit exact revision verification in the private offline executor."""
    _submit(ctx, "verify", [revision])


def _header_lines(header: JobHeader) -> dict[str, str]:
    lines = {"job": header.job_id, "command": header.command.value, "state": header.state.value}
    if header.terminal is not None and header.terminal.domain_run_id is not None:
        lines["domain run"] = header.terminal.domain_run_id
        lines["exit code"] = str(header.terminal.exit_code)
    return lines


@jobs_app.command("list")
def jobs_list(
    ctx: typer.Context,
    limit: Annotated[
        int | None,
        typer.Option("--limit", min=1, max=MAX_JOB_ITEMS, help="Maximum jobs in one page."),
    ] = None,
    after: Annotated[
        str | None, typer.Option("--after", help="Last job ID from the previous page.")
    ] = None,
) -> None:
    """Read one bounded current page; never reconstruct from browser storage."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        cursor = _identifier(after) if after is not None else None
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).list(limit=limit, after=cursor)
    except HfcacheError as error:
        _fail(ctx, "jobs list", started_at, error)
    lines = {"jobs": str(len(read.data.jobs))}
    if read.data.next_cursor is not None:
        lines["next cursor"] = read.data.next_cursor
    rows = tuple(
        f"{header.job_id}  {header.command.value}  {header.state.value}"
        for header in read.data.jobs
    )
    _show(ctx, read, lines=lines, rows=rows)


@jobs_app.command("show")
def jobs_show(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Read frozen intent and current authoritative state for one job."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).detail(identifier)
    except HfcacheError as error:
        _fail(ctx, "jobs show", started_at, error)
    _show(ctx, read, lines=_header_lines(read.data.job))


@jobs_app.command("history")
def jobs_history(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Read retained events and compact outcome; expired history never submits work."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).history(identifier)
    except HfcacheError as error:
        _fail(ctx, "jobs history", started_at, error)
    lines = {"job": read.data.job_id, "history": "expired" if read.data.expired else "retained"}
    if read.data.summary is not None:
        lines["state"] = read.data.summary.state
    rows = tuple(
        f"{event.sequence}  {event.kind}  {event.at.isoformat()}" for event in read.data.events
    )
    _show(ctx, read, lines=lines, rows=rows)


@jobs_app.command("lookup")
def jobs_lookup(
    ctx: typer.Context,
    key: Annotated[
        str, typer.Argument(help="Original nonsecret key; use -- before option-like keys.")
    ],
) -> None:
    """Observe the current principal's original binding, without any POST."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).lookup(key)
    except HfcacheError as error:
        _fail(ctx, "jobs lookup", started_at, error)
    _show(ctx, read, lines=_header_lines(read.data))
