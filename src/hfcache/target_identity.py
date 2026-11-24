"""Storage identity grammar and registry bound shared with isolated readers (INV-026)."""

from typing import Annotated

from pydantic import Field

MAX_STORAGE_TARGETS = 256
TargetId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$", strict=True)]
