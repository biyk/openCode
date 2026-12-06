"""Юнит-тесты ⓧ-пропуска итерации (lib/taskflow/skip_task.py).

Спека: todo/restart/delete.md. Задача не удаляется, а переносится на
завтра без награды/журнала/героя; last_execution/task_time/task_sort не
меняются.
"""

from datetime import datetime, timedelta, timezone

import pytest

from lib.taskflow.real_life_sheet import COLS
from lib.taskflow.skip_task import skip_task

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 9, 26, 23, 30, tzinfo=TZ)
TOMORROW_MS = int(datetime(2026, 9, 27, 0, 0, 1, tzinfo=TZ).timestamp() * 1000)
UUID = "6a1c2d3e-4f50-5152-a3a4-b5c6d7e8f901"


def task_row(**changes):
    row = ["Починить велосипед", "30", "Описание", UUID, "1.5", "blue",
           "0", "1790370001000", "10,5", "0000000", "6", "1",
           "1,5", "0.4", "0", "410", "", "", "", "1790559000000"]
    for name, value in changes.items():
        row[COLS[name]] = value
    return row


class FakeGcal:
    def __init__(self, ok=True):
        self.ok = ok
        self.deleted = []

    def delete_event(self, event_id):
        self.deleted.append(event_id)
        return self.ok


_NO_ROW = object()


class FakeApi:
    def __init__(self, row=_NO_ROW, event=None, delete_ok=True):
        self.row = task_row() if row is _NO_ROW else row
        self.event = event
        self._gcal = FakeGcal(ok=delete_ok)
        self.rows_written = []
        self.executions = []
        self.hero_delta = 0.0

    def find_task_row(self, task_uuid):
        if self.row is None or task_uuid != UUID:
            return None
        return 7, list(self.row)

    def find_done_event(self, task_uuid, now):
        return self.event

    def execution_rows(self):
        return []

    def write_task_row(self, row_idx, values):
        self.rows_written.append((row_idx, values))

    def append_execution(self, cells):
        self.executions.append(cells)

    def add_hero_money(self, delta):
        self.hero_delta += delta


def do(api):
    return skip_task(UUID, api=api, now=NOW)


def column(api, name):
    return api.rows_written[0][1][COLS[name]]


def test_moves_to_tomorrow_without_reward_side_effects():
    api = FakeApi()
    res = do(api)
    assert res["ok"] is True
    assert res["task_date_ms"] == TOMORROW_MS
    assert column(api, "task_date") == TOMORROW_MS
    assert column(api, "start_date") == 0
    assert column(api, "task_finish_date") == 0
    assert column(api, "number_of_executions") == 411
    assert column(api, "task_time") == "30"           # B не меняется
    assert column(api, "task_sort") == "1.5"          # E не меняется
    assert column(api, "last_execution") == "1790559000000"  # T не меняется
    assert api.executions == []
    assert api.hero_delta == 0.0


def test_repeat_index_and_break_multiplier_without_event():
    api = FakeApi(event=None)
    do(api)
    assert column(api, "repeat_index") == 11.5        # 10.5 + 1
    assert column(api, "break_multiplier") == 0.4     # 0.4 без изменений


def test_repeat_index_and_break_multiplier_with_event():
    api = FakeApi(event={"id": "ev1", "description": UUID})
    res = do(api)
    assert res["event_deleted"] is True
    assert api._gcal.deleted == ["ev1"]
    assert column(api, "repeat_index") == 11.6        # 10.5 + 0.1 + 1
    assert column(api, "break_multiplier") == pytest.approx(0.3)  # 0.4 - 0.1


def test_money_reward_written_not_paid():
    api = FakeApi()
    res = do(api)
    assert column(api, "money_reward") == res["money_written_only"]
    assert api.hero_delta == 0.0
    assert api.executions == []


def test_already_moved_tomorrow_is_skipped():
    api = FakeApi(row=task_row(task_date=str(TOMORROW_MS)))
    res = do(api)
    assert res["ok"] is True and res.get("skipped") is True
    assert api.rows_written == []


def test_tomorrow_task_with_time_is_moved_to_bucket():
    """Интервальный повтор даёт 02:28 той же завтрашней даты — это хвост ночи."""
    late = int(datetime(2026, 9, 27, 2, 28, 49, tzinfo=TZ).timestamp() * 1000)
    api = FakeApi(row=task_row(task_date=str(late)),
                  event={"id": "ev9", "description": UUID})
    res = do(api)
    assert res.get("skipped") is not True
    assert res["event_deleted"] is True
    assert api._gcal.deleted == ["ev9"]
    assert column(api, "task_date") == TOMORROW_MS


def test_future_task_is_not_pulled_back_to_tomorrow():
    """Послезавтра и дальше — не трогаем: ⓧ не тянет будущее назад."""
    future = int(datetime(2026, 9, 28, 12, 0, tzinfo=TZ).timestamp() * 1000)
    api = FakeApi(row=task_row(task_date=str(future)))
    res = do(api)
    assert res.get("skipped") is True
    assert api.rows_written == []


def test_delete_failure_returns_error_and_no_write():
    api = FakeApi(event={"id": "ev1", "description": UUID}, delete_ok=False)
    res = do(api)
    assert res["ok"] is False
    assert api.rows_written == []
    assert api.executions == []


def test_missing_task_returns_error():
    api = FakeApi(row=None)
    res = do(api)
    assert res["ok"] is False
