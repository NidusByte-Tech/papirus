"""Short-lived storage for previews and the desktop save hand-off.

Items are :class:`~pavrelio.spool.Blob` objects: small ones live in RAM, large ones in the
private spool folder (see ``spool.py``). Entries are evicted LRU-first when the bytes held in
RAM or on disk, or the item count, exceed the budgets; an evicted or popped item has its spool
file deleted. Everything disappears when the process exits.
"""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from .spool import Blob


@dataclass
class StoredItem:
    blob: Blob
    name: str
    extras: dict[str, object] = field(default_factory=dict)

    @property
    def data(self) -> bytes:
        """The whole content as bytes (for small items; large ones should use ``blob``)."""
        return self.blob.read()


class MemoryStore:
    """``max_bytes`` budgets the bytes held in RAM, ``max_disk_bytes`` those spooled to disk."""

    def __init__(
        self, max_bytes: int, max_items: int = 64, max_disk_bytes: int | None = None
    ) -> None:
        self._items: OrderedDict[str, StoredItem] = OrderedDict()
        self._max_bytes = max_bytes
        self._max_items = max_items
        self._max_disk_bytes = max_disk_bytes
        self._ram = 0
        self._disk = 0
        self._lock = threading.Lock()

    def _victim(self, newest: str) -> str | None:
        """Oldest item (never ``newest``) whose removal helps with a budget that is exceeded."""
        over_items = len(self._items) > self._max_items
        over_ram = self._ram > self._max_bytes
        over_disk = self._max_disk_bytes is not None and self._disk > self._max_disk_bytes
        if not (over_items or over_ram or over_disk):
            return None
        for key, item in self._items.items():
            if key == newest:
                continue
            if (
                over_items
                or (over_ram and item.blob.ram_size)
                or (over_disk and item.blob.disk_size)
            ):
                return key
        return None

    def _forget(self, item: StoredItem) -> None:
        self._ram -= item.blob.ram_size
        self._disk -= item.blob.disk_size

    def put(self, data: bytes | Blob, name: str, **extras: object) -> str:
        """Store ``data``; a :class:`Blob` is owned by the store from now on."""
        blob = data if isinstance(data, Blob) else Blob.from_bytes(data)
        key = secrets.token_urlsafe(12)
        evicted: list[StoredItem] = []
        with self._lock:
            self._items[key] = StoredItem(blob, name, dict(extras))
            self._ram += blob.ram_size
            self._disk += blob.disk_size
            while (victim := self._victim(key)) is not None:
                item = self._items.pop(victim)
                self._forget(item)
                evicted.append(item)
        for item in evicted:
            item.blob.close()
        return key

    def get(self, key: str) -> StoredItem | None:
        with self._lock:
            item = self._items.get(key)
            if item is not None:
                self._items.move_to_end(key)
            return item

    def pop(self, key: str, *, release: bool = True) -> StoredItem | None:
        """Remove an item and (unless ``release`` is False) delete its spool file.

        ``item.data`` keeps working for in-memory items; disk-backed ones are gone afterwards,
        so copy them out with ``release=False`` first and call ``item.blob.close()`` yourself.
        """
        with self._lock:
            item = self._items.pop(key, None)
            if item is not None:
                self._forget(item)
        if item is not None and release:
            item.blob.close()
        return item

    def clear(self) -> None:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
            self._ram = 0
            self._disk = 0
        for item in items:
            item.blob.close()

    def __len__(self) -> int:
        return len(self._items)
