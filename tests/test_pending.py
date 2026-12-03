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
    assert sum(results) == 3
    assert await store.sent_today() == 3


async def test_a_failed_send_gives_its_slot_back():
    store = MemoryPendingStore()
    assert await store.reserve_send(1)
    assert not await store.reserve_send(1)
    await store.release_send()
    assert await store.reserve_send(1)
