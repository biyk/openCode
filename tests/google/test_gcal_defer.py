"""Тесты откладывания мутаций при сетевом сбое."""

import pytest

from lib.google import gcal_outbox
from lib.google.gcal_defer import defer, is_network_error


class _Resp:
    def __init__(self, status):
        self.status = status


class _HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.resp = _Resp(status)


@pytest.fixture
def outbox(tmp_path):
    path = tmp_path / "gcal_outbox.jsonl"
    gcal_outbox.clear(path)
    return path


def test_timeout_is_network_error():
    assert is_network_error(TimeoutError("read timed out")) is True
    assert is_network_error(OSError("WinError 10060")) is True
    assert is_network_error(_HttpError(500)) is True
    assert is_network_error(_HttpError(429)) is True


def test_auth_and_4xx_are_not_network_errors():
    assert is_network_error(_HttpError(401)) is False
    assert is_network_error(_HttpError(403)) is False
    assert is_network_error(_HttpError(404)) is False
    assert is_network_error(ValueError("bad body")) is False


def test_defer_timeout_queues_insert_and_returns_client_id(outbox):
    cid = gcal_outbox.new_client_id()
    result = defer("gcal.create", TimeoutError("timeout"), "insert",
                   {"summary": "молитва"}, "", client_id=cid, path=outbox)
    assert result == cid
    rows = gcal_outbox.pending(path=outbox)
    assert len(rows) == 1
    assert rows[0]["client_id"] == cid
    assert rows[0]["body"]["summary"] == "молитва"


def test_defer_does_not_queue_auth_error(outbox):
    result = defer("gcal.create", _HttpError(401), "insert",
                   {"summary": "x"}, "", client_id="cid", path=outbox)
    assert result == ""
    assert gcal_outbox.count(path=outbox) == 0


def test_defer_delete_queues_with_event_id(outbox):
    result = defer("gcal.delete", OSError("no network"), "delete",
                   {"eventId": "e1"}, False, event_id="e1", path=outbox)
    # Контракт delete — bool: при отложке возвращаем default, но запись жива
    assert result is False
    row = gcal_outbox.pending(path=outbox)[0]
    assert row["op"] == "delete"
    assert row["event_id"] == "e1"
