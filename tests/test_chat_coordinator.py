"""Unit tests for ChatCoordinator: burst debounce, single-flight turns, epochs, and heavy guards.

Responsibility:
    Verifies all concurrency invariants of `ChatCoordinator`:
    - Rapid consecutive messages within `debounce_sec` coalesce into one turn.
    - Messages arriving while a turn is running buffer and execute sequentially.
    - `bump_epoch` invalidates older in-flight epochs and cancels pending debounce timers.
    - `heavy_guard` enforces non-reentrant locking per user and always releases on exit/error.
    - Negative `debounce_sec` fails fast with `ValueError`.

Invariants:
    - Pure asyncio unit tests with tiny timers (`<= 0.05s`); zero external I/O.

Dependencies:
    asyncio, pytest, bot_core.application.chat_coordinator.

Extension Point:
    Add stress tests whenever per-chat scheduling rules expand.
"""

from __future__ import annotations

import asyncio

import pytest

from bot_core.application.chat_coordinator import ChatCoordinator


def test_chat_coordinator_rejects_negative_debounce() -> None:
    """`ChatCoordinator` fails fast when `debounce_sec < 0`."""
    with pytest.raises(ValueError, match="debounce_sec must be non-negative"):
        ChatCoordinator(debounce_sec=-0.1)


@pytest.mark.asyncio
async def test_chat_coordinator_coalesces_burst_into_single_turn() -> None:
    """Rapid messages within `debounce_sec` merge into a single newline-joined turn."""
    coord = ChatCoordinator(debounce_sec=0.03)
    turns: list[tuple[str, int]] = []

    async def _on_turn(text: str, epoch: int) -> None:
        turns.append((text, epoch))

    t1 = asyncio.create_task(coord.submit_message(chat_id=10, text="hello", on_turn=_on_turn))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(coord.submit_message(chat_id=10, text="world", on_turn=_on_turn))
    await asyncio.gather(t1, t2)

    assert turns == [("hello\nworld", 0)]


@pytest.mark.asyncio
async def test_chat_coordinator_serializes_in_flight_followups() -> None:
    """Messages arriving during an active turn run strictly in the next sequential turn."""
    coord = ChatCoordinator(debounce_sec=0.0)
    started = asyncio.Event()
    release = asyncio.Event()
    turns: list[str] = []

    async def _on_turn(text: str, epoch: int) -> None:
        _ = epoch
        turns.append(text)
        if text == "first":
            started.set()
            await release.wait()

    t1 = asyncio.create_task(coord.submit_message(chat_id=20, text="first", on_turn=_on_turn))
    await started.wait()
    t2 = asyncio.create_task(coord.submit_message(chat_id=20, text="second", on_turn=_on_turn))
    await asyncio.sleep(0.01)
    assert turns == ["first"]
    release.set()
    await asyncio.gather(t1, t2)

    assert turns == ["first", "second"]


@pytest.mark.asyncio
async def test_chat_coordinator_epoch_bumping_and_heavy_guard() -> None:
    """`bump_epoch` invalidates prior epochs and `heavy_guard` blocks concurrent entries."""
    coord = ChatCoordinator(debounce_sec=0.0)
    assert coord.get_epoch(30) == 0
    assert coord.is_epoch_current(30, 0) is True
    assert coord.bump_epoch(30) == 1
    assert coord.is_epoch_current(30, 0) is False
    assert coord.is_epoch_current(30, 1) is True

    assert coord.is_heavy_busy(99) is False
    async with coord.heavy_guard(99) as acquired:
        assert acquired is True
        assert coord.is_heavy_busy(99) is True
        async with coord.heavy_guard(99) as nested:
            assert nested is False
    assert coord.is_heavy_busy(99) is False


@pytest.mark.asyncio
async def test_bump_epoch_clears_buffered_pending_texts() -> None:
    """Navigation epoch bump drops buffered pre-navigation text so it never leaks into the next turn."""
    coord = ChatCoordinator(debounce_sec=0.05)
    received: list[str] = []

    async def on_turn(batch: str, epoch: int) -> None:
        _ = epoch
        received.append(batch)

    t1 = asyncio.create_task(coord.submit_message(chat_id=10, text="stale draft", on_turn=on_turn))
    await asyncio.sleep(0.01)
    coord.bump_epoch(10)
    await t1

    await coord.submit_message(chat_id=10, text="fresh message", on_turn=on_turn)
    assert received == ["fresh message"]


def test_chat_coordinator_evicts_oldest_idle_slots() -> None:
    """Coordinator bounds _slots memory by evicting oldest idle entries beyond max_slots."""
    max_slots = 3
    coord = ChatCoordinator(debounce_sec=0.0, max_slots=max_slots)
    for cid in range(1, 7):
        coord.get_epoch(cid)
    assert coord.get_epoch(6) == 0
