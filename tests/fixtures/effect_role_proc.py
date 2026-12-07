"""Kernel-only three-generation assay for the fixed cohort launcher in an ordinary local case."""

import errno
import json
import os
import runpy
import sys
import time
import traceback
from pathlib import Path

SELF = Path(__file__).resolve()
SETPRIV = "/usr/bin/setpriv"
PYTHON = "/usr/bin/python3.12"


def emit(path, value):
    pending = path.with_suffix(".partial")
    pending.write_text(json.dumps(value))
    pending.rename(path)


def await_file(path):
    deadline = time.monotonic() + 15
    while not path.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError
        time.sleep(0.01)
    return json.loads(path.read_text())


def assay(case, role, entry):
    pid = os.getpid()
    phase = (
        entry[4]
        if "hfcache.job_effect_leaf_bootstrap" in entry
        else ("supervisor" if "--effect-tree" in entry else "slot")
    )
    own = Path("/proc/self")
    rfd, wfd = os.pipe()
    try:
        names = ("stat", "status", "uid_map", "cgroup", "mountinfo", f"fdinfo/{rfd}")
        assert all((own / name).read_bytes() for name in names)
        assert Path("/proc/thread-self/mountinfo").read_bytes()
        assert len(list((own / "task").iterdir())) == 1
        assert (own / "fd" / str(wfd)).is_symlink()
        children = [int(n) for n in (own / "task" / str(pid) / "children").read_text().split()]
        emit(case / f"actor-{phase}.json", [pid, os.getppid(), children, phase])
        others = await_file(case / "actors.json")
        for other in others:
            if other == pid:
                continue
            for field in ("stat", "status", "mountinfo"):
                try:
                    (Path("/proc") / str(other) / field).read_bytes()
                except OSError as exc:
                    assert exc.errno == errno.EACCES  # noqa: PT017 - restricted stdlib-only entry
                else:
                    raise AssertionError
        emit(case / f"tested-{phase}.json", [pid, others])
        await_file(case / "join.json")
        for original in children:
            assert os.waitpid(original, 0) == (original, 0)
    finally:
        os.close(rfd)
        os.close(wfd)


def run(case, role, launcher, layout):
    native = runpy.run_path(str(launcher))
    globals_ = native["_slot"].__globals__
    mask = native["_HANDLED"]
    profile = [SETPRIV, "--no-new-privs", "--landlock-access", mask]
    inputs = [
        ("execute,read-file", "/usr"),
        ("read-file", "/etc/ld.so.cache"),
        ("read-file", "/proc/self"),
        ("read-file", str(SELF)),
        ("read-file,write-file,make-reg,remove-file,refer", str(case)),
    ]
    for access, path in inputs:
        profile.extend(("--landlock-rule", f"path-beneath:{access}:{path}"))

    def probe(policy, entry, _role):
        os.execv(SETPRIV, [*policy, PYTHON, "-ISB", str(SELF), "actor", str(case), role, *entry])

    globals_["_exec"] = probe
    entry = [PYTHON, "-IB", "-m", "hfcache.job_worker_bootstrap", "--effect-slots", "1"]
    if layout != "cohort":
        entry.extend(["--effect-unit", layout])
    native["_launch"](profile, entry, role, 1)


if __name__ == "__main__":
    mode, name, selected, *command = sys.argv[1:]
    if mode == "actor":
        try:
            assay(Path(name), selected, command)
        except Exception:
            # The fixed launcher closes stderr. Preserve this actor's traceback
            # in the owned test directory before the original process exits.
            emit(Path(name) / f"error-{os.getpid()}.json", traceback.format_exc())
            raise
    else:
        run(Path(name), selected, Path(command[0]), command[1] if len(command) > 1 else "cohort")
