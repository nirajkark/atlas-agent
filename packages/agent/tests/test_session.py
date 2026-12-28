"""Tests for `tdaq_agent.session`: history, ring buffer, session store, and zero `readline`."""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import UTC, datetime

from tdaq_agent import cli, session


def test_record_history_turn_bounds_turns_filters_bad_and_stamps_live():
    now = datetime(2026, 12, 20, 9, 15, 0, tzinfo=UTC)
    hist: list[dict[str, str]] = []

    assert (
        session.record_history_turn(hist, "q", "[No answer: timeout]", stamp_live=True, now=now)
        is False
    )
    assert (
        session.record_history_turn(hist, "q", "[Unverified: no IS]\nRUNNING", stamp_live=True)
        is False
    )
    assert (
        session.record_history_turn(hist, "q", "Bad [Check: not found: 9]", stamp_live=True)
        is False
    )
    assert hist == []

    for i in range(8):
        assert (
            session.record_history_turn(hist, f"q{i}", f"reply {i}", stamp_live=True, now=now)
            is True
        )

    assert len(hist) == 2 * session.MAX_HISTORY_TURNS
    assert hist[0]["content"] == "q2"
    assert hist[-1]["content"].startswith("reply 7")
    assert "[Live snapshot at 2026-12-20 10:15:00 CET" in hist[-1]["content"]


def test_tool_result_ring_buffer_caps_ignores_non_dicts_and_clears():
    ring = session.ToolResultRingBuffer(max_turns=3)
    ring.append(["not-a-dict"])  # type: ignore[list-item]
    assert len(ring) == 0

    for i in range(5):
        ring.append([{"turn": i}])
    assert len(ring) == 3
    assert [d["turn"] for d in ring.flatten()] == [2, 3, 4]

    ring.clear()
    assert len(ring) == 0
    assert ring.flatten() == []


def test_in_memory_session_store_protocol_isolation_and_thread_safety():
    store = session.InMemorySessionStore(max_history_turns=4)
    assert isinstance(store, session.SessionStore)

    s1 = store.get("user-1")
    assert s1.history == [] and len(s1.tool_ring) == 0

    session.record_history_turn(s1.history, "Is ATLAS running?", "ATLAS is RUNNING.")
    s1.tool_ring.append([{"state": "RUNNING"}])
    store.save("user-1", s1)

    loaded_1 = store.get("user-1")
    assert loaded_1.history == s1.history
    assert loaded_1.tool_ring.flatten() == [{"state": "RUNNING"}]

    # Separate session IDs stay isolated.
    loaded_2 = store.get("user-2")
    assert loaded_2.history == [] and loaded_2.tool_ring.flatten() == []

    # Clearing removes only the requested session and is idempotent.
    store.clear("user-1")
    store.clear("never-existed")
    assert store.get("user-1").history == []

    # Concurrent saves across distinct sessions do not race or corrupt state.
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            sid = f"thread-{idx}"
            st = store.get(sid)
            session.record_history_turn(st.history, f"q-{idx}", f"a-{idx}")
            st.tool_ring.append([{"worker": idx}])
            store.save(sid, st)
            assert store.get(sid).tool_ring.flatten() == [{"worker": idx}]
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_cli_reexports_session_symbols_for_backward_compatibility():
    assert cli.MAX_HISTORY_TURNS == session.MAX_HISTORY_TURNS
    assert cli.record_history_turn is session.record_history_turn
    assert cli.ToolResultRingBuffer is session.ToolResultRingBuffer


def test_importing_session_does_not_load_readline():
    code = (
        "import sys; "
        "import tdaq_agent.session; "
        "assert 'readline' not in sys.modules, 'readline was imported!'; "
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.strip() == "OK"
