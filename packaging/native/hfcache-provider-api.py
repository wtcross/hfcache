"""Fixed public serve entry for the approved native API capsule (ADR177)."""

# ruff: noqa: INP001 - installed as a standalone, sealed service entry.
import os
import sys
from pathlib import Path


def main() -> None:
    script = Path(__file__)
    artifact = script.parent.parent
    if (
        not script.is_absolute()
        or artifact.parent != Path("/opt/hfcache/storage-provider/issuer-artifacts")
        or script != artifact / "libexec/hfcache-provider-api.py"
        or not sys.flags.isolated
        or not sys.flags.no_site
        or not sys.dont_write_bytecode
        or sys.flags.optimize
        or os.geteuid() == 0
        or os.getresuid() != (os.geteuid(),) * 3
        or Path(sys.prefix) != artifact
        or Path(sys.executable) != artifact / "bin/python3.14"
        or sys.argv != [str(script), "serve", "--server-config", "/etc/hfcache/server.toml"]
        or any(not value or artifact not in Path(value).parents for value in sys.path)
    ):
        message = "native-provider-api-entry-unavailable"
        raise SystemExit(message)

    sys.path.append(str(artifact / "lib/python3.14/site-packages"))
    from hfcache.cli import app  # noqa: PLC0415 - only import the approved installed capsule

    app(prog_name="hfcache")


if __name__ == "__main__":
    main()
