"""Тесты: вставка календаря при сетевом сбое уходит в outbox, не теряясь."""

from datetime import datetime, timedelta, timezone

import pytest

from lib.google import gcal_outbox
from lib.google_calendar import GoogleCalendar

TZ = timezone(timedelta(hours=4))
END = datetime(2026, 12, 9, 12, 0, tzinfo=TZ)


class _Req:
    def execute(self):
        raise TimeoutError("read timed out")


class _Events:
    def insert(self, **kw):
        self.last_insert = kw
        return _Req()

    def update(self, **kw):
        self.last_update = kw
        return _Req()


class _Service:
    def __init__(self):
        self._events = _Events()

    def events(self):
        return self._events


def _google():
    g = GoogleCalendar()
    g._calendar_service = _Service()
    g._ready = True
    return g


@pytest.fixture
def outbox(tmp_path):
    path = tmp_path / "gcal_outbox.jsonl"
    gcal_outbox.clear(path)
    return path


def test_put_done_event_timeout_returns_client_id(outbox, monkeypatch):
    monkeypatch.setattr(gcal_outbox, "OUTBOX_PATH", outbox)
    event_id = _google().put_done_event("Молитва", "uuid-1", 3, END)
    assert event_id
    rows = gcal_outbox.pending(path=outbox)
    assert len(rows) == 1
    assert rows[0]["client_id"] == event_id
    assert rows[0]["body"]["summary"] == "Молитва"


def test_create_task_event_timeout_returns_client_id(outbox, monkeypatch):
    monkeypatch.setattr(gcal_outbox, "OUTBOX_PATH", outbox)
    event_id = _google().create_task_event(
        "Зарядка", "uuid-2", END, END + timedelta(minutes=15))
    assert event_id
    rows = gcal_outbox.pending(path=outbox)
    assert len(rows) == 1
    assert rows[0]["body"]["id"] == event_id
    assert "colorId" not in rows[0]["body"]


def test_client_id_is_in_request_body(outbox, monkeypatch):
    """Insert обязан слать id в теле — иначе повтор создаст дубль."""
    monkeypatch.setattr(gcal_outbox, "OUTBOX_PATH", outbox)
    g = _google()
    event_id = g.put_done_event("Молитва", "uuid-1", 3, END)
    assert g._calendar_service.events().last_insert["body"]["id"] == event_id
