"""Bound local job diagnostics to package source locations."""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import TracebackType


def refusal_locations(trace: TracebackType | None) -> tuple[str, ...]:
    package = Path(__file__).parent
    sites: deque[str] = deque(maxlen=2)
    while trace is not None:
        path = Path(trace.tb_frame.f_code.co_filename)
        if path.parent == package and re.fullmatch(r"[a-z][a-z0-9_]{0,63}\.py", path.name):
            sites.append(f"{path.name}:{trace.tb_lineno}")
        trace = trace.tb_next
    return tuple(sites)
