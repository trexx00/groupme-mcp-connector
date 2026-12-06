"""Preview-then-confirm.

send_message never posts right away. It stores exactly what would be posted
under a one-time code and returns a preview. Only confirm_action with that code
carries it out, and the code works once, then is gone. confirm_action takes
nothing but the code, so what is posted is exactly what was previewed.

This store also counts messages posted today, for the daily send limit.

It keeps everything in memory, which is right for the local server (one
long-running process). On AWS Lambda each request may run in a fresh copy, so
a later step swaps this for a DynamoDB table with the same interface.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class PendingSend:
    #: "group" posts to a group, "direct" sends a direct message to one person.
    kind: Literal["group", "direct"]
    #: Group id, or the other person's user id.
    target_id: str
    text: str
    #: Sent with the message so GroupMe ignores an accidental repeat.
    source_guid: str
    preview: dict[str, Any] = field(default_factory=dict)
    #: Set on a retry after an uncertain send: the daily slot it already holds.
    slot_day: str | None = None


class PendingStore(Protocol):
    async def put(self, action: PendingSend, ttl_seconds: float) -> str: ...

    async def take(self, code: str) -> PendingSend | None:
        """Returns the action and removes it, so a code can only be used once."""
        ...

    async def sent_today(self) -> int: ...

    async def reserve_send(self, limit: int) -> str | None:
        """Claims one of today's send slots. Returns the UTC day the slot belongs to,
        or None when the limit is reached."""
        ...

    async def release_send(self, day: str) -> None:
        """Gives a slot back when the send definitely failed. Only that day's count
        changes, so a failure just after midnight can't free a slot in the new day."""
        ...


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class MemoryPendingStore:
    def __init__(self) -> None:
        self._actions: dict[str, tuple[PendingSend, float]] = {}
        self._day = _today()
        self._count = 0

    async def put(self, action: PendingSend, ttl_seconds: float) -> str:
        self._drop_expired()
        code = secrets.token_hex(6)  # 12 characters, hard to guess
        self._actions[code] = (action, time.monotonic() + ttl_seconds)
        return code

    async def take(self, code: str) -> PendingSend | None:
        self._drop_expired()
        entry = self._actions.pop(code, None)
        return entry[0] if entry else None

    async def sent_today(self) -> int:
        self._roll_day()
        return self._count

    async def reserve_send(self, limit: int) -> str | None:
        # No await between the check and the increment, so this can't interleave.
        self._roll_day()
        if self._count >= limit:
            return None
        self._count += 1
        return self._day

    async def release_send(self, day: str) -> None:
        if self._day == day and self._count > 0:
            self._count -= 1

    def _roll_day(self) -> None:
        if self._day != _today():
            self._day, self._count = _today(), 0

    def _drop_expired(self) -> None:
        now = time.monotonic()
        for code in [c for c, (_, expires) in self._actions.items() if expires <= now]:
            del self._actions[code]
