"""Тесты проигрывания отложенных мутаций в порядке прихода."""

import pytest

from lib.google import gcal_outbox
from lib.google.gcal_replay import replay


class _Resp:
    def __init__(self, status):
        self.status = status


class _HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.resp = _Resp(status)


class _Req:
    def __init__(self, result=None, error=None):
        self._result = result
        self._error = error

    def execute(self):
        if self._error:
            raise self._error
        return self._result


class _Events:
    def __init__(self, failures=None):
        self.failures = failures or {}
        self.calls = []

    def _call(self, op, **kw):
        self.calls.append((op, kw))
        err = self.failures.get(len(self.calls) - 1)
        return _Req({"id": "created"}, err)

    def insert(self, **kw):
        return self._call("insert", **kw)

    def update(self, **kw):
        return self._call("update", **kw)

    def patch(self, **kw):
        return self._call("patch", **kw)

    def delete(self, **kw):
        return self._call("delete", **kw)


class _Service:
    def __init__(self, events):
        self._events = events

    def events(self):
        return self._events


class _Gcal:
    def __init__(self, events):
        self._calendar_service = _Service(events)
        self._calendar_id = "primary"
        self.ready = False

    def _ensure_ready(self):
        self.ready = True


@pytest.fixture
def outbox(tmp_path):
    path = tmp_path / "gcal_outbox.jsonl"
    gcal_outbox.clear(path)
    return path


def _queue(path, ops):
    for op, body, eid in ops:
        gcal_outbox.append(op, body, event_id=eid, path=path)


def test_replay_applies_in_seq_order(outbox):
    _queue(outbox, [
        ("insert", {"summary": "a"}, None),
        ("patch", {"colorId": "7"}, "e1"),
        ("delete", {}, "e2"),
    ])
    events = _Events()
    res = replay(gcal=_Gcal(events), path=outbox)
    assert [op for op, _ in events.calls] == ["insert", "patch", "delete"]
    assert res == {"processed": 3, "applied": 3, "left": 0}


def test_replay_stops_on_network_failure_and_keeps_order(outbox):
    _queue(outbox, [
        ("insert", {"summary": "a"}, None),
        ("patch", {"colorId": "7"}, "e1"),
        ("delete", {}, "e2"),
    ])
    events = _Events(failures={1: TimeoutError("again")})
    res = replay(gcal=_Gcal(events), path=outbox)
    assert [op for op, _ in events.calls] == ["insert", "patch"]
    assert res["stopped"] == "network"
    assert res["left"] == 2
    assert [r["op"] for r in gcal_outbox.pending(path=outbox)] == [
        "patch", "delete"]
    assert gcal_outbox.pending(path=outbox)[0]["attempts"] == 1


def test_replay_counts_already_applied_as_success(outbox):
    _queue(outbox, [
        ("insert", {"id": "cid"}, None),
        ("delete", {}, "e2"),
    ])
    events = _Events(failures={0: _HttpError(409), 1: _HttpError(404)})
    res = replay(gcal=_Gcal(events), path=outbox)
    assert res["applied"] == 2
    assert res["left"] == 0
    assert gcal_outbox.count(path=outbox) == 0


def test_replay_stops_on_auth_failure(outbox):
    _queue(outbox, [
        ("patch", {"colorId": "7"}, "e1"),
        ("delete", {}, "e2"),
    ])
    events = _Events(failures={0: _HttpError(401)})
    res = replay(gcal=_Gcal(events), path=outbox)
    assert res["stopped"] == "auth"
    assert res["left"] == 2
    assert [op for op, _ in events.calls] == ["patch"]


def test_replay_empty_outbox_is_noop(outbox):
    res = replay(gcal=_Gcal(_Events()), path=outbox)
    assert res == {"processed": 0, "applied": 0, "left": 0}
