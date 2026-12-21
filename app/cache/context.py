"""In-memory precomputed context loaded at process start.

Lookups are dictionary reads. The request path does not open files or
call external stores.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class UserContext:
    segments: tuple[str, ...] = ()
    frequency: dict[str, int] = field(default_factory=dict)
    quality: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class InventoryContext:
    brand_safety_flags: tuple[str, ...] = ()
    viewability: float | None = None


class ContextCache:
    def __init__(
        self,
        users: dict[str, UserContext] | None = None,
        inventory: dict[str, InventoryContext] | None = None,
    ) -> None:
        self._users = users or {}
        self._inventory = inventory or {}

    def user(self, match_key: str) -> UserContext | None:
        return self._users.get(match_key)

    def frequency(self, match_key: str, campaign_id: str) -> int | None:
        user = self._users.get(match_key)
        if user is None:
            return None
        if campaign_id not in user.frequency:
            return None
        return user.frequency[campaign_id]

    def quality(self, match_key: str, campaign_id: str) -> float | None:
        user = self._users.get(match_key)
        if user is None:
            return None
        return user.quality.get(campaign_id)

    def inventory(self, slot_id: str) -> InventoryContext | None:
        return self._inventory.get(slot_id)


def load_context(path: Path) -> ContextCache:
    raw = json.loads(path.read_text(encoding="utf-8"))
    users: dict[str, UserContext] = {}
    for match_key, payload in raw.get("users", {}).items():
        users[match_key] = UserContext(
            segments=tuple(payload.get("segments", [])),
            frequency={key: int(value) for key, value in payload.get("frequency", {}).items()},
            quality={key: float(value) for key, value in payload.get("quality", {}).items()},
        )
    inventory: dict[str, InventoryContext] = {}
    for slot_id, payload in raw.get("inventory", {}).items():
        viewability = payload.get("viewability")
        inventory[slot_id] = InventoryContext(
            brand_safety_flags=tuple(payload.get("brand_safety_flags", [])),
            viewability=None if viewability is None else float(viewability),
        )
    return ContextCache(users=users, inventory=inventory)
