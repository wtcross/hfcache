"""The bounded SQL capability shared by indexed metadata query modules (INV-024)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.errors import RequestError

if TYPE_CHECKING:
    from hfcache.read_database import ReadSnapshot
    from hfcache.read_health import IndexHealthView
    from hfcache.read_visibility import ReadVisibility
    from hfcache.server_config import ReadIndexConfig
    from hfcache.services.context import ServiceResult

type CursorPosition = int | str
_MAXIMUM_OFFSET = 1_000_000


@dataclass(frozen=True, slots=True)
class IndexedScope:
    snapshot: ReadSnapshot
    health: IndexHealthView
    config: ReadIndexConfig
    generation: int
    archive_root: str
    catalog_identity: str
    visibility: ReadVisibility


@dataclass(frozen=True, slots=True)
class PageWindow:
    limit: int
    position: CursorPosition = 0

    @property
    def offset(self) -> int:
        if type(self.position) is not int or not 0 <= self.position <= _MAXIMUM_OFFSET:
            raise RequestError
        return self.position

    def following(self, row_count: int) -> int | None:
        return self.offset + self.limit if row_count > self.limit else None


@dataclass(frozen=True, slots=True)
class IndexedSlice:
    result: ServiceResult
    next_position: CursorPosition | None = None
