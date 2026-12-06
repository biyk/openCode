"""Тесты окна сна: какая задача относится к уходящему дню (sleep_window)."""

from datetime import datetime, timedelta, timezone

from lib.taskflow import sleep_cleanup
from lib.taskflow import sleep_window as sw

TZ = timezone(timedelta(hours=4))
NOW = datetime(2026, 12, 6, 22, 49, tzinfo=TZ)
SLEEP_START = datetime(2026, 12, 6, 22, 47, 28, tzinfo=TZ)
SLEEP_END = datetime(2026, 12, 7, 6, 17, tzinfo=TZ)
START_MS = int(SLEEP_START.timestamp() * 1000)
CUTOFF_MS = int(datetime(2026, 12, 7, 0, 0, tzinfo=TZ).timestamp() * 1000)
BUCKET_MS = int(datetime(2026, 12, 7, 0, 0, 1, tzinfo=TZ).timestamp() * 1000)


def ms(day, hour=0, minute=0, second=0):
    return int(datetime(2026, 12, day, hour, minute, second, tzinfo=TZ).timestamp() * 1000)


def task(task_date, start_date=0, task_finish_date=0, last_execution=0):
    return {"task_date": task_date, "start_date": start_date,
            "task_finish_date": task_finish_date, "last_execution": last_execution}


def belongs(task_date, **kwargs):
    return sw.belongs_to_sleep(task(task_date, **kwargs), CUTOFF_MS,
                               sw.night_window(START_MS, int(SLEEP_END.timestamp() * 1000), TZ),
                               BUCKET_MS, NOW)


def test_night_window_ends_at_cutoff_plus_six_hours():
    window = sw.night_window(START_MS, None, TZ)
    assert window == (START_MS, CUTOFF_MS + 6 * 3600 * 1000)


def test_night_window_stops_at_real_wake():
    """Подъём в 03:00 — окно короче шести часов, дальше уже новый день."""
    wake = datetime(2026, 12, 7, 3, 0, tzinfo=TZ)
    window = sw.night_window(START_MS, int(wake.timestamp() * 1000), TZ)
    assert window[1] == int(wake.timestamp() * 1000)


def test_interval_task_inside_night_belongs_to_passing_day():
    """02:28 — та же ночь, а не «завтра»: интервальный повтор пишет точное время."""
    assert belongs(ms(7, 2, 28, 49)) is True


def test_task_after_night_window_is_tomorrows():
    assert belongs(ms(7, 20, 0, 0)) is False


def test_bucket_task_is_already_moved():
    """00:00:01 — корзина ⓧ: переносить и снимать событие нечего."""
    assert belongs(BUCKET_MS) is False


def test_task_done_today_keeps_tomorrow_iteration():
    """«Пробуждение» сделано сегодня в 09:33 — 05:29 завтра это следующая итерация."""
    assert belongs(ms(7, 5, 29, 6), last_execution=ms(6, 9, 33)) is False


def test_overdue_and_running_tasks():
    assert belongs(ms(5, 12, 0)) is True                       # просрочена
    assert belongs(ms(5, 12, 0), start_date=123) is False      # запущена
    assert belongs(ms(5, 12, 0), task_finish_date=1) is False  # на паузе


def test_post_midnight_sleep_does_not_take_new_day_bucket():
    """Сон в 00:48 — корзина 00:00:01 относится к новому дню, её не трогаем."""
    start = datetime(2026, 12, 2, 0, 48, 22, tzinfo=TZ)
    start_ms = int(start.timestamp() * 1000)
    cutoff = sw.logical_day_cutoff_ms(start_ms, TZ)
    window = sw.night_window(start_ms, None, TZ)
    assert window[0] == start_ms
    bucket = int(datetime(2026, 12, 3, 0, 0, 1, tzinfo=TZ).timestamp() * 1000)
    assert sw.belongs_to_sleep(task(ms(2, 0, 0, 1)), cutoff, window, bucket, NOW) is False
    assert cutoff == int(datetime(2026, 12, 2, 0, 0, tzinfo=TZ).timestamp() * 1000)


class FakeGcal:
    def list_events_between(self, start, end):
        return [{"summary": "СОН", "start": SLEEP_START.isoformat(),
                 "end": SLEEP_END.isoformat()}]


class FakeApi:
    def __init__(self, rows):
        self.rows = rows

    def read_all_tasks(self):
        return list(self.rows)

    def find_task_row(self, uuid):
        return None


def test_cleanup_skips_night_task_and_leaves_tomorrow(monkeypatch, tmp_path):
    """Сквозная проверка: ночная задача уходит в ⓧ, завтрашняя — остаётся."""
    skipped = []
    monkeypatch.setattr(sleep_cleanup, "AUDIT_PATH", tmp_path / "audit.log")
    monkeypatch.setattr(sleep_cleanup, "mark_task_done", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(sleep_cleanup, "skip_task",
                        lambda uuid, **k: skipped.append(uuid) or {"ok": True, "uuid": uuid})
    rows = [{"task_uuid": "night", "task_title": "Гимнастика для плеча",
             "start_date": 0, "task_finish_date": 0, "task_date": ms(7, 2, 28, 49)},
            {"task_uuid": "evening", "task_title": "Работа/Учеба",
             "start_date": 0, "task_finish_date": 0, "task_date": ms(7, 20, 0, 0)}]
    res = sleep_cleanup.cleanup_on_sleep(now=NOW, gcal=FakeGcal(), api=FakeApi(rows),
                                         state_path=tmp_path / "state.json")
    assert res["ok"] is True
    assert skipped == ["night"]
    assert [x["uuid"] for x in res["left"]] == ["evening"]
