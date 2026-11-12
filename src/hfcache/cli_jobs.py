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
    PhaseEventData,
)
from hfcache.models import serialize
from hfcache.redaction import is_sanitized_json, redact_text

if TYPE_CHECKING:
    from hfcache.cli import GlobalOptions
    from hfcache.client_jobs import DurableSubmission, JobRead
    from hfcache.job_models import JobEvent
    from hfcache.job_observation_models import JobEventPage, JobProgressSnapshot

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


def _check(options: GlobalOptions, *, submitting: bool = False, observing: bool = False) -> None:
    cli_client.check_job_options(
        options, submitting=submitting, observing=observing, scope_read=not submitting
    )
    if options.wait_timeout is not None and not observing:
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


def _admission(submitted: DurableSubmission, *, action_route: str | None = None) -> str:
    payload = {
        "schema_version": 1,
        "kind": "job_admission",
        "idempotency_key": submitted.key,
        "acceptance": submitted.acceptance.model_dump(mode="json"),
    }
    if not is_sanitized_json(payload):
        route = action_route or "/api/v2/jobs/" + {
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


@jobs_app.command("cancel")
def jobs_cancel(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Record cancellation; running work remains requested until proven safe."""
    started_at, options = _started_at(), _options(ctx)
    identifier = None
    try:
        _check(options, submitting=True)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            submitted = DurableJobClient(api).cancel(
                identifier,
                key=options.idempotency_key,
                on_key=lambda key: typer.echo("Idempotency key: " + redact_text(key), err=True),
            )
    except HfcacheError as error:
        _fail(
            ctx,
            "jobs cancel",
            started_at,
            error,
            {"job_id": identifier}
            if identifier is not None and redact_text(identifier) == identifier
            else None,
        )
    typer.echo(
        "Cancellation recorded: "
        + submitted.read.data.job.state.value
        + "; this does not prove running work stopped.",
        err=True,
    )
    _show(ctx, submitted.read, lines=_header_lines(submitted.read.data.job))


@jobs_app.command("retry-failed")
def jobs_retry_failed(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Admit a linked new job from failed items' original versions and SHAs."""
    started_at, options = _started_at(), _options(ctx)
    identifier = None
    try:
        _check(options, submitting=True)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            submitted = DurableJobClient(api).retry_failed(
                identifier,
                key=options.idempotency_key,
                on_key=lambda key: typer.echo("Idempotency key: " + redact_text(key), err=True),
            )
        encoded = _admission(submitted, action_route="/api/v2/jobs/retries")
    except HfcacheError as error:
        _fail(
            ctx,
            "jobs retry-failed",
            started_at,
            error,
            {"source_job_id": identifier}
            if identifier is not None and redact_text(identifier) == identifier
            else None,
        )
    typer.echo("Job: " + redact_text(submitted.acceptance.job.job_id), err=True)
    if options.json_output:
        sys.stdout.write(encoded)
    elif not options.quiet:
        typer.echo(
            "Retry job "
            + redact_text(submitted.acceptance.job.job_id)
            + " ("
            + submitted.acceptance.job.state.value
            + ")"
        )


@jobs_app.command("cancellation-lookup")
def jobs_cancellation_lookup(ctx: typer.Context, key: Annotated[str, typer.Argument()]) -> None:
    """Read the current principal's exact cancellation binding without POST."""
    started_at, options = _started_at(), _options(ctx)
    try:
        _check(options)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).cancellation_by_key(key)
    except HfcacheError as error:
        _fail(ctx, "jobs cancellation lookup", started_at, error)
    _show(ctx, read, lines=_header_lines(read.data.job))


@jobs_app.command("retry-lookup")
def jobs_retry_lookup(ctx: typer.Context, key: Annotated[str, typer.Argument()]) -> None:
    """Read the current principal's exact retry binding without POST."""
    started_at, options = _started_at(), _options(ctx)
    try:
        _check(options)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).retry_by_key(key)
    except HfcacheError as error:
        _fail(ctx, "jobs retry lookup", started_at, error)
    _show(ctx, read, lines=_header_lines(read.data))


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


def _measurement_rows(snapshot: JobProgressSnapshot) -> tuple[str, ...]:
    return tuple(
        f"{'revision' if value.item_ordinal is None else 'item ' + str(value.item_ordinal + 1)}"
        f"  {value.metric}  {value.value} bytes"
        f"  total {'unknown' if value.total is None else value.total}"
        for value in snapshot.measurements
    )


@jobs_app.command("progress")
def jobs_progress(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Read current phases, measured bytes and heartbeat without submitting work."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).progress(identifier)
    except HfcacheError as error:
        _fail(ctx, "jobs progress", started_at, error)
    lines = _header_lines(read.data.job)
    if read.data.attempt is not None:
        lines["heartbeat"] = read.data.attempt.heartbeat_at.isoformat()
    _show(ctx, read, lines=lines, rows=_measurement_rows(read.data))


@jobs_app.command("events")
def jobs_events(
    ctx: typer.Context,
    job_id: Annotated[str, typer.Argument()],
    after: Annotated[int, typer.Option("--after", min=0, max=9007199254740991)] = 0,
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 100,
    epoch: Annotated[
        str | None,
        typer.Option("--epoch", help="Execution identity from the last page, or unclaimed."),
    ] = None,
) -> None:
    """Read a finite ordered event page or an explicit resnapshot requirement."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).events(identifier, after=after, limit=limit, epoch=epoch)
    except HfcacheError as error:
        _fail(ctx, "jobs events", started_at, error)
    lines = {"job": read.data.job_id, "latest sequence": str(read.data.latest_sequence)}
    if read.data.resync is not None:
        lines["resnapshot required"] = read.data.resync
    if read.data.next_after is not None:
        lines["next after"] = str(read.data.next_after)
    rows = tuple(
        f"{event.sequence}  {event.kind}  {event.at.isoformat()}" for event in read.data.events
    )
    _show(ctx, read, lines=lines, rows=rows)


def _show_original[DataT](ctx: typer.Context, read: JobRead[DataT]) -> None:
    from hfcache.cli import _show_result  # noqa: PLC0415 - preserve original domain result

    envelope = read.response.envelope
    _show_result(
        ctx,
        envelope,
        lines={"command": envelope.command, "outcome": envelope.outcome, "run id": envelope.run_id},
    )


@jobs_app.command("outcome")
def jobs_outcome(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Read aggregate evidence without manufacturing an original domain result."""
    started_at, options = _started_at(), _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).outcome(identifier)
    except HfcacheError as error:
        _fail(ctx, "jobs outcome", started_at, error)
    _show(
        ctx,
        read,
        lines={
            "job": read.data.job_id,
            "state": read.data.state.value,
            "original result": read.data.original_availability,
        },
    )


@jobs_app.command("attempt-result")
def jobs_attempt_result(
    ctx: typer.Context,
    job_id: Annotated[str, typer.Argument()],
    attempt_id: Annotated[str, typer.Argument()],
) -> None:
    """Return one attempt's exact original, never relabel it as the whole job."""
    started_at, options = _started_at(), _options(ctx)
    try:
        _check(options)
        identifier, attempt = _identifier(job_id), _identifier(attempt_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).attempt_result(identifier, attempt)
    except HfcacheError as error:
        _fail(ctx, "jobs attempt result", started_at, error)
    typer.echo("Original result scope: attempt " + redact_text(attempt), err=True)
    _show_original(ctx, read)


@jobs_app.command("result")
def jobs_result(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Return the original committed domain Envelope and its original exit code."""
    started_at = _started_at()
    options = _options(ctx)
    try:
        _check(options)
        identifier = _identifier(job_id)
        with cli_client.connect(options) as api:
            read = DurableJobClient(api).result(identifier)
    except HfcacheError as error:
        _fail(ctx, "jobs result", started_at, error)
    _show_original(ctx, read)


def _watch_snapshot(ctx: typer.Context, snapshot: JobProgressSnapshot) -> None:
    if _options(ctx).quiet or not (sys.stdout.isatty() and sys.stderr.isatty()):
        return
    identifier = snapshot.job.job_id
    label = "Job " + identifier if redact_text(identifier) == identifier else "Job"
    typer.echo(label + ": " + snapshot.job.state.value, err=True)
    for row in _measurement_rows(snapshot):
        typer.echo(redact_text(row), err=True)


def _watch_resync(page: JobEventPage) -> None:
    typer.echo("Job event history requires a fresh snapshot: " + str(page.resync), err=True)


def _watch_event(ctx: typer.Context, event: JobEvent) -> None:
    if (
        _options(ctx).quiet
        or not (sys.stdout.isatty() and sys.stderr.isatty())
        or not isinstance(event.data, PhaseEventData)
    ):
        return
    ordinal = event.data.item_ordinal
    item = "revision" if ordinal is None else "item " + str(ordinal + 1)
    typer.echo(f"[{event.sequence}] {item}: {event.data.phase}", err=True)


@jobs_app.command("watch")
def jobs_watch(ctx: typer.Context, job_id: Annotated[str, typer.Argument()]) -> None:
    """Observe an existing job with GETs until its original result is committed.

    The shared wait deadline bounds observation. Accepted work may continue after
    timeout or interruption; reconnect with the same job ID.
    """
    started_at = _started_at()
    options = _options(ctx)
    identifier = None
    try:
        _check(options, observing=True)
        identifier = _identifier(job_id)
        if redact_text(identifier) == identifier:
            typer.echo("Job: " + identifier, err=True)
        with cli_client.connect(options) as api:
            observed = DurableJobClient(api).observe_terminal(
                identifier,
                timeout=options.wait_timeout,
                on_snapshot=lambda snapshot: _watch_snapshot(ctx, snapshot),
                on_event=lambda event: _watch_event(ctx, event),
                on_resync=_watch_resync,
            )
    except HfcacheError as error:
        _fail(
            ctx,
            "jobs watch",
            started_at,
            error,
            {"job_id": identifier}
            if identifier is not None and redact_text(identifier) == identifier
            else None,
        )
    if observed.original is not None:
        _show_original(ctx, observed.original)
    else:
        outcome = observed.outcome
        typer.echo(
            "Observed terminal job state: "
            + outcome.data.state.value
            + "; no whole-job original result ("
            + outcome.data.original_availability
            + "). This output is aggregate observation, not a domain exit.",
            err=True,
        )
        _show(
            ctx,
            outcome,
            lines={
                "job": outcome.data.job_id,
                "state": outcome.data.state.value,
                "original result": outcome.data.original_availability,
            },
        )
