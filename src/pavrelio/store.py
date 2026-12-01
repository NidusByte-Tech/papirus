"""Short-lived, in-memory storage for previews and desktop save hand-off.

Nothing here touches the disk. Entries are evicted by total size (LRU) and
everything disappears when the process exits.
"""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field


@dataclass
class StoredItem:
    data: bytes
    name: str
    extras: dict[str, object] = field(default_factory=dict)


class MemoryStore:
    def __init__(self, max_bytes: int, max_items: int = 64) -> None:
        self._items: OrderedDict[str, StoredItem] = OrderedDict()
        self._max_bytes = max_bytes
        self._max_items = max_items
        self._size = 0
        self._lock = threading.Lock()

    def put(self, data: bytes, name: str, **extras: object) -> str:
        key = secrets.token_urlsafe(12)
        with self._lock:
            self._items[key] = StoredItem(data, name, dict(extras))
            self._size += len(data)
            while self._items and (
                self._size > self._max_bytes or len(self._items) > self._max_items
            ):
                oldest_key = next(iter(self._items))
                if oldest_key == key:
                    break
                self._size -= len(self._items.pop(oldest_key).data)
        return key

    def get(self, key: str) -> StoredItem | None:
        with self._lock:
            item = self._items.get(key)
            if item is not None:
                self._items.move_to_end(key)
            return item

    def pop(self, key: str) -> StoredItem | None:
        with self._lock:
            item = self._items.pop(key, None)
            if item is not None:
                self._size -= len(item.data)
            return item

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._size = 0
