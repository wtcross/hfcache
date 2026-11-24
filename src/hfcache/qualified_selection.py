"""Public storage read selector grammar, shared by API, client and MCP (INV-026)."""

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import RequestError
from hfcache.target_identity import TargetId

_TARGET_ID = TypeAdapter(TargetId)


def target_argument(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return _TARGET_ID.validate_python(value, strict=True)
    except ValidationError:
        raise RequestError from None
