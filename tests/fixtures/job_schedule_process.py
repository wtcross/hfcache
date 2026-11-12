"""Owned scheduler crash boundary; never operates a host timer or an archive."""

import argparse
import json
import os
import sys
import threading
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from pathlib import Path

import hfcache
import hfcache.read_database as database
from tests.unit.test_job_schedule_runner import scheduled
from tests.unit.test_job_schedule_state import NOW


def emit(value):
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("phase", choices=("before-commit", "after-commit", "observe"))
    options = parser.parse_args(argv)
    directory = options.directory
    if not directory.is_absolute() or directory.resolve() != directory or not directory.is_dir():
        parser.error("owned existing absolute fixture directory required")
    if directory.stat().st_uid != os.getuid():
        parser.error("owned fixture required")
    with scheduled(directory, initialize=False) as (index, jobs, _controller, gate, state):
        original_submit = index.submit
        original_query = database.ReadSnapshot.query
        stopped = threading.Event()

        def boundary():
            if stopped.is_set():
                return
            stopped.set()
            emit(
                {
                    "phase": options.phase,
                    "pid": os.getpid(),
                    "source": hfcache.__file__,
                    "schema": index.runtime["schema_version"],
                }
            )
            # Parent owns this exact child and kills it after the real boundary.
            if not threading.Event().wait(25):
                message = "owned parent did not stop its crash-boundary child"
                raise RuntimeError(message)

        def query(self, sql, parameters=()):
            rows = original_query(self, sql, parameters)
            if options.phase == "before-commit" and "INSERT INTO job_schedule_decisions" in sql:
                boundary()
            return rows

        def submit(statements, **kwargs):
            if options.phase != "after-commit" or not any(
                "INSERT INTO job_schedule_decisions" in unit.sql for unit in statements
            ):
                return original_submit(statements, **kwargs)
            previous = kwargs.pop("guard", None)

            @contextmanager
            def observed_commit():
                with previous() if previous is not None else nullcontext():
                    yield
                # ReadIndex exits this guard after native COMMIT, before future/result ACK.
                boundary()

            return original_submit(statements, guard=observed_commit, **kwargs)

        database.ReadSnapshot.query = query
        index.submit = submit
        try:
            if options.phase == "observe":
                gate.proof = None
                result = state.run_due(now=NOW + timedelta(hours=3))
                emit(
                    {
                        "held": [value.reason for value in result.held],
                        "jobs": [value.job_id for value in jobs.list().jobs],
                        "decisions": [
                            value.job_id for value in state.decisions("1" * 32).decisions
                        ],
                    }
                )
            else:
                state.run_due(now=NOW + timedelta(hours=3))
                message = "requested source SQL boundary was not reached"
                raise RuntimeError(message)
        finally:
            database.ReadSnapshot.query = original_query
            index.submit = original_submit
    return 0


if __name__ == "__main__":
    sys.exit(main())
