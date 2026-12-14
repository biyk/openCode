"""Тесты耐久ного outbox мутаций календаря."""

import pytest

from lib.google import gcal_outbox


@pytest.fixture
def outbox(tmp_path):
    path = tmp_path / "gcal_outbox.jsonl"
    gcal_outbox.clear(path)
    return path


def test_append_assigns_monotonic_seq(outbox):
    a = gcal_outbox.append("insert", {"summary": "a"}, path=outbox)
    b = gcal_outbox.append("patch", {"summary": "b"}, event_id="e1", path=outbox)
    assert b["seq"] > a["seq"]
    assert [r["seq"] for r in gcal_outbox.pending(path=outbox)] == [1, 2]


def test_pending_keeps_insertion_order(outbox):
    for op in ("insert", "patch", "delete", "insert"):
        gcal_outbox.append(op, {"op": op}, path=outbox)
    assert [r["op"] for r in gcal_outbox.pending(path=outbox)] == [
        "insert", "patch", "delete", "insert"]


def test_client_id_is_stable_32_hex():
    value = gcal_outbox.new_client_id()
    assert len(value) == 32
    assert all(c in "0123456789abcdef" for c in value)
    assert value != gcal_outbox.new_client_id()


def test_drop_removes_only_one_row(outbox):
    gcal_outbox.append("insert", {"n": 1}, path=outbox)
    gcal_outbox.append("insert", {"n": 2}, path=outbox)
    gcal_outbox.drop(1, path=outbox)
    assert [r["body"]["n"] for r in gcal_outbox.pending(path=outbox)] == [2]


def test_bump_increments_attempts_without_reordering(outbox):
    gcal_outbox.append("insert", {"n": 1}, path=outbox)
    gcal_outbox.append("insert", {"n": 2}, path=outbox)
    gcal_outbox.bump(2, "timeout", path=outbox)
    rows = gcal_outbox.pending(path=outbox)
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[1]["attempts"] == 1
    assert rows[1]["last_error"] == "timeout"


def test_corrupt_line_does_not_break_journal(outbox):
    gcal_outbox.append("insert", {"n": 1}, path=outbox)
    with outbox.open("a", encoding="utf-8") as handle:
        handle.write("{broken\n")
    gcal_outbox.append("insert", {"n": 2}, path=outbox)
    assert gcal_outbox.count(path=outbox) == 2
