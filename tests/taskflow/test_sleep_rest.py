"""Тесты списания отдыха за сон (lib/taskflow/sleep_rest).

Сон = отдых: минуты × ставка из файла настроек (дефолт 0.25 hero_money);
расчёт ставки — tests/taskflow/test_sleep_rate.py. Идемпотентность держат
маркер `fun_sleep` в description и жёлтая заливка (colorId=5); идущий сон и
уже списанный не трогаем.
"""

from datetime import datetime, timedelta, timezone

import pytest

from lib.taskflow import sleep_rest

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 9, 26, 10, 0, tzinfo=TZ)


@pytest.fixture(autouse=True)
def fixed_rate(monkeypatch):
    """Ставка из живого конфига устройства не должна влиять на юнит-тесты."""
    monkeypatch.setattr(sleep_rest, "current_rate", lambda: 0.25)


def iso(dt):
    return dt.isoformat()


def sleep_ev(start, end, description="", color="", event_id="s1"):
    return {"id": event_id, "summary": "СОН", "description": description,
            "colorId": color, "start": iso(start), "end": iso(end)}


class FakeGoogle:
    """Календарь-заглушка: отдаёт события и фиксирует правки цвета/описания."""

    def __init__(self, events=None):
        self.events = events or []
        self.colors = {}
        self.descriptions = {}

    def list_events_between(self, start, end):
        return self.events

    def set_event_color(self, event_id, color):
        self.colors[event_id] = color
        for ev in self.events:
            if ev.get("id") == event_id:
                ev["colorId"] = color
        return True

    def set_event_description(self, event_id, description):
        self.descriptions[event_id] = description
        for ev in self.events:
            if ev.get("id") == event_id:
                ev["description"] = description
        return True


class FakeSheet:
    def __init__(self, reward=True):
        self.reward = reward
        self.spent = []

    def find_reward(self, title):
        if not self.reward:
            return None
        return {"title": title, "reward_id": "r1", "cost": 1.0}

    def spend(self, reward, amount, now):
        self.spent.append(amount)
        return "claim-1"


def test_settles_completed_sleep_by_duration():
    start, end = NOW - timedelta(hours=8), NOW
    google = FakeGoogle([sleep_ev(start, end)])
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW) is True
    assert sheet.spent == [120]                      # 8 ч = 480 мин * 0.25
    assert google.colors["s1"] == sleep_rest.SLEEP_REST_COLOR
    assert sleep_rest.SLEEP_REST_MARKER in google.descriptions["s1"]


def test_running_sleep_is_not_charged():
    google = FakeGoogle([sleep_ev(NOW - timedelta(hours=1),
                                  NOW + timedelta(hours=1))])
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW) is False
    assert sheet.spent == []


def test_already_marked_sleep_is_not_charged():
    ev = sleep_ev(NOW - timedelta(hours=8), NOW,
                  description=f"что-то {sleep_rest.SLEEP_REST_MARKER}")
    google = FakeGoogle([ev])
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW) is False
    assert sheet.spent == []


def test_yellow_sleep_is_not_charged():
    ev = sleep_ev(NOW - timedelta(hours=8), NOW,
                  color=sleep_rest.SLEEP_REST_COLOR)
    google = FakeGoogle([ev])
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW) is False
    assert sheet.spent == []


def test_paint_false_keeps_color_but_writes_marker():
    ev = sleep_ev(NOW - timedelta(hours=8), NOW)
    google = FakeGoogle()
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW, ev=ev, paint=False)
    assert google.colors == {}                       # цвет 7 не трогаем
    assert sleep_rest.SLEEP_REST_MARKER in google.descriptions["s1"]
    assert sheet.spent == [120]


def test_no_reward_means_no_charge_and_no_marker():
    google = FakeGoogle([sleep_ev(NOW - timedelta(hours=8), NOW)])
    sheet = FakeSheet(reward=False)
    assert sleep_rest.settle_sleep(google, sheet, NOW) is False
    assert sheet.spent == []
    assert google.descriptions == {}


def test_marker_written_before_spend_prevents_double_charge():
    start, end = NOW - timedelta(hours=8), NOW
    google = FakeGoogle([sleep_ev(start, end)])
    sheet = FakeSheet()
    assert sleep_rest.settle_sleep(google, sheet, NOW, paint=False)
    # Повтор (маркер уже записан) — без второго списания.
    assert sleep_rest.settle_sleep(google, sheet, NOW) is False
    assert sheet.spent == [120]


def test_settle_after_wake_never_raises():
    class Broken:
        pass

    assert sleep_rest.settle_after_wake(Broken(), NOW, {}) is False


def test_settle_after_complete_never_raises_on_broken_calendar():
    assert sleep_rest.settle_after_complete(object(), NOW) is False


def test_task_complete_hook_settles_sleep(monkeypatch):
    """Закрытие задачи зовёт списание сна (триггер 2)."""
    from lib import task_complete

    called = {}
    monkeypatch.setattr(task_complete, "settle_after_complete",
                        lambda gcal, now: called.update(gcal=gcal))
    monkeypatch.setattr(task_complete, "stop_task",
                        lambda u, api=None, now=None: {"ok": True,
                                                       "elapsed_minutes": 5})
    monkeypatch.setattr(task_complete, "mark_task_done",
                        lambda u, api=None, now=None: {"ok": True,
                                                       "time_spent": 3})
    handler = task_complete.TaskCompleteHandler.__new__(
        task_complete.TaskCompleteHandler)
    handler.now = NOW
    handler.gcal = object()
    handler.api = _FakeApi()
    handler._finder = _FakeFinder()
    handler.complete_task("задача")
    assert "gcal" in called


class _FakeApi:
    def find_running_task(self):
        return {"row": 3, "uuid": "u-1", "title": "Задача"}

    def find_task_row(self, task_uuid):
        return 3, ["Задача"] + [""] * 19


class _FakeFinder:
    def find_task_event(self, name):
        return {"summary": "Задача", "description": "uuid u-1"}

    def event_uuid(self, event):
        return "u-1"
