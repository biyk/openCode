"""Тесты cron-очистки при входе в СОН (lib/taskflow/sleep_cleanup.py)."""

from datetime import datetime, timedelta, timezone
import json

from lib.taskflow import sleep_cleanup

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 10, 2, 23, 5, tzinfo=TZ)
SLEEP_START = datetime(2026, 10, 2, 23, 0, tzinfo=TZ)
SLEEP_END = datetime(2026, 10, 3, 7, 0, tzinfo=TZ)
TOMORROW_START = datetime(2026, 10, 3, 0, 0, 1, tzinfo=TZ)
TODAY_MS = int(datetime(2026, 10, 2, 12, 0, tzinfo=TZ).timestamp() * 1000)
FUTURE_MS = int(datetime(2026, 10, 4, 12, 0, tzinfo=TZ).timestamp() * 1000)


def sleep_event():
    return {
        "summary": "СОН",
        "start": SLEEP_START.isoformat(),
        "end": SLEEP_END.isoformat(),
    }


class FakeGcal:
    def __init__(self, events):
        self.events = events

    def list_events_between(self, start, end):
        return list(self.events)


class FakeApi:
    def __init__(self, rows):
        self.rows = rows
        self.writes = []

    def read_all_tasks(self):
        return list(self.rows)

    def find_task_row(self, uuid):
        for i, r in enumerate(self.rows, start=2):
            if str(r.get("task_uuid")) == uuid:
                vals = [0] * 20
                vals[6] = r.get("start_date", 0)
                vals[14] = r.get("task_finish_date", 0)
                return i, vals
        return None

    def write_task_row(self, row_idx, values):
        self.writes.append((row_idx, list(values)))


def row(uuid, title, start_date=0, task_finish_date=0, task_date=TODAY_MS):
    return {"task_title": title, "task_uuid": uuid, "start_date": start_date,
            "task_finish_date": task_finish_date, "task_date": task_date}


def run(monkeypatch, tmp_path, events, rows, done_results=None, skip_results=None):
    monkeypatch.setattr(sleep_cleanup, "AUDIT_PATH", tmp_path / "audit.log")
    calls = {"done": [], "skip": []}

    def fake_done(uuid, api=None, now=None, once_per_day=True):
        calls["done"].append(uuid)
        return (done_results or {}).get(uuid, {"ok": True, "title": uuid})

    def fake_skip(uuid, api=None, now=None):
        calls["skip"].append(uuid)
        return (skip_results or {}).get(uuid, {"ok": True, "title": uuid})

    monkeypatch.setattr(sleep_cleanup, "mark_task_done", fake_done)
    monkeypatch.setattr(sleep_cleanup, "skip_task", fake_skip)
    res = sleep_cleanup.cleanup_on_sleep(
        now=NOW, gcal=FakeGcal(events), api=FakeApi(rows),
        state_path=tmp_path / "state.json")
    return res, calls


def audit_actions(tmp_path):
    path = tmp_path / "audit.log"
    if not path.exists():
        return []
    return [json.loads(line)["action"]
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def test_not_in_sleep_is_noop(monkeypatch, tmp_path):
    res, calls = run(monkeypatch, tmp_path, events=[], rows=[row("u1", "t")])
    assert res["in_sleep"] is False
    assert calls == {"done": [], "skip": []}
    assert "check" in audit_actions(tmp_path)


def test_enter_sleep_handles_paused_and_not_started_today(monkeypatch, tmp_path):
    rows = [
        row("p1", "пауза", start_date=0, task_finish_date=1),
        row("n1", "не начата", start_date=0, task_finish_date=0,
            task_date=TODAY_MS),
        row("r1", "запущена", start_date=123456, task_finish_date=0),
        row("f1", "будущая", start_date=0, task_finish_date=0,
            task_date=FUTURE_MS),
    ]
    res, calls = run(monkeypatch, tmp_path, [sleep_event()], rows)
    assert calls["done"] == ["p1"]
    assert calls["skip"] == ["n1"]
    assert {x["uuid"] for x in res["left"]} == {"r1", "f1"}
    assert res["ok"] is True
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["handled_sleep_start_ms"] == int(SLEEP_START.timestamp() * 1000)
    actions = audit_actions(tmp_path)
    assert "done_paused" in actions
    assert "skip_not_started_today" in actions
    assert "leave_running" in actions
    assert "summary" in actions


def test_second_minute_same_sleep_is_idempotent(monkeypatch, tmp_path):
    rows = [row("p1", "пауза", task_finish_date=1)]
    run(monkeypatch, tmp_path, [sleep_event()], rows)
    res2, calls2 = run(monkeypatch, tmp_path, [sleep_event()], rows)
    assert res2.get("already_handled") is True
    assert calls2 == {"done": [], "skip": []}


def test_ok_false_result_is_recorded_and_state_saved(monkeypatch, tmp_path):
    rows = [row("p1", "пауза", task_finish_date=1),
            row("n1", "не начата", task_date=TODAY_MS)]
    res, calls = run(monkeypatch, tmp_path, [sleep_event()], rows,
                     done_results={"p1": {"ok": False, "error": "boom"}})
    assert "p1" in calls["done"]
    assert "n1" in calls["skip"]
    assert res["ok"] is True
    assert (tmp_path / "state.json").exists()


def test_exception_blocks_state_save(monkeypatch, tmp_path):
    monkeypatch.setattr(sleep_cleanup, "AUDIT_PATH", tmp_path / "audit.log")

    def boom(uuid, api=None, now=None, once_per_day=True):
        raise RuntimeError("boom")

    monkeypatch.setattr(sleep_cleanup, "mark_task_done", boom)
    monkeypatch.setattr(sleep_cleanup, "skip_task",
                        lambda *a, **k: {"ok": True})
    res = sleep_cleanup.cleanup_on_sleep(
        now=NOW, gcal=FakeGcal([sleep_event()]),
        api=FakeApi([row("p1", "пауза", task_finish_date=1)]),
        state_path=tmp_path / "state.json")
    assert res["ok"] is False
    assert not (tmp_path / "state.json").exists()
    assert "state_not_saved" in audit_actions(tmp_path)


def test_paused_already_done_today_clears_pause(monkeypatch, tmp_path):
    monkeypatch.setattr(sleep_cleanup, "AUDIT_PATH", tmp_path / "audit.log")

    def fake_done(uuid, api=None, now=None, once_per_day=True):
        return {"ok": True, "skipped": True, "title": "Уборка ванная",
                "reason": "уже засчитано сегодня"}

    monkeypatch.setattr(sleep_cleanup, "mark_task_done", fake_done)
    monkeypatch.setattr(sleep_cleanup, "skip_task", lambda *a, **k: {"ok": True})
    api = FakeApi([row("p1", "Уборка ванная", task_finish_date=1)])
    res = sleep_cleanup.cleanup_on_sleep(
        now=NOW, gcal=FakeGcal([sleep_event()]), api=api,
        state_path=tmp_path / "state.json")
    assert res["ok"] is True
    assert len(api.writes) == 1
    assert api.writes[0][1][14] == 0
    assert api.writes[0][1][6] == 0
    assert res["done"][0]["result"]["pause_cleared"] is True


def test_post_midnight_sleep_does_not_skip_next_day_tasks(monkeypatch, tmp_path):
    """Сон после полуночи (тот же ночной сон) не должен сносить задачи нового дня."""
    monkeypatch.setattr(sleep_cleanup, "AUDIT_PATH", tmp_path / "audit.log")
    monkeypatch.setattr(sleep_cleanup, "mark_task_done", lambda *a, **k: {"ok": True})
    skipped = []
    monkeypatch.setattr(sleep_cleanup, "skip_task",
                        lambda uuid, **k: skipped.append(uuid) or {"ok": True, "uuid": uuid})
    tz = timezone(timedelta(hours=4))
    now = datetime(2026, 12, 2, 0, 49, tzinfo=tz)
    sleep_start = datetime(2026, 12, 2, 0, 48, 22, tzinfo=tz)
    sleep = {"id": "s2", "summary": "СОН", "start": sleep_start.isoformat(),
             "end": (sleep_start + timedelta(hours=7)).isoformat()}

    def ms(d, h=0, m=0, s=0):
        return int(datetime(2026, 12, d, h, m, s, tzinfo=tz).timestamp() * 1000)
    api = FakeApi([row("prev", "Вчерашняя", task_date=ms(1, 0, 0, 1)),
                   row("today", "Утренняя зарядка", task_date=ms(2, 0, 0, 1)),
                   row("morning", "Пробуждение", task_date=ms(2, 10, 38, 5))])
    res = sleep_cleanup.cleanup_on_sleep(now=now, gcal=FakeGcal([sleep]), api=api,
                                         state_path=tmp_path / "state.json")
    assert res["ok"] is True
    assert skipped == ["prev"]
    assert {"today", "morning"} <= {x["uuid"] for x in res["left"]}
