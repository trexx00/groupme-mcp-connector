import asyncio

import pytest

from groupme_mcp.pending import MemoryPendingStore, PendingSend

ACTION = PendingSend(kind="group", target_id="1", text="hi", source_guid="g")
pytestmark = pytest.mark.anyio


async def test_a_code_works_exactly_once():
    store = MemoryPendingStore()
    code = await store.put(ACTION, 60)
    assert await store.take(code) == ACTION
    assert await store.take(code) is None


async def test_unknown_and_expired_codes_are_refused():
    store = MemoryPendingStore()
    assert await store.take("made-up") is None
    code = await store.put(ACTION, -1)  # already expired
    assert await store.take(code) is None


async def test_codes_are_unique():
    store = MemoryPendingStore()
    codes = {await store.put(ACTION, 60) for _ in range(200)}
    assert len(codes) == 200


async def test_send_slots_are_capped_even_when_claimed_at_once():
    store = MemoryPendingStore()
    results = await asyncio.gather(*(store.reserve_send(3) for _ in range(5)))
    assert sum(r is not None for r in results) == 3
    assert await store.sent_today() == 3


async def test_a_failed_send_gives_its_slot_back():
    store = MemoryPendingStore()
    day = await store.reserve_send(1)
    assert day
    assert await store.reserve_send(1) is None
    await store.release_send(day)
    assert await store.reserve_send(1)


async def test_a_failure_from_yesterday_cannot_free_a_slot_today(monkeypatch):
    import groupme_mcp.pending as pending

    monkeypatch.setattr(pending, "_today", lambda: "2026-12-05")
    store = MemoryPendingStore()
    old_day = await store.reserve_send(1)
    monkeypatch.setattr(pending, "_today", lambda: "2026-12-06")
    assert await store.reserve_send(1) == "2026-12-06"  # new day, new slot
    await store.release_send(old_day)  # the old send failed after midnight
    assert await store.reserve_send(1) is None
