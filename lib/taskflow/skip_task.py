"""Эквивалент клика ⓧ («пропустить итерацию / нет сил сделать») из Python.

Задача НЕ удаляется из real_life_tasks: она переносится на завтра, чтобы
появиться в следующем цикле. Награда не начисляется, журнал
task_executions и hero_money не меняются, last_execution не трогается.
Спека поведения: todo/restart/delete.md.

CLI: `python -m lib.taskflow.skip_task <task_uuid>`. Коды выхода: 0 —
перенесено (или уже перенесено на завтра), 1 — задача не найдена/ошибка.
"""

import math
import sys
from datetime import datetime, time as dtime, timedelta
from typing import Any, Optional

from lib.core import timing
from lib.core.output import stamp_stdio
from lib.taskflow.cells import as_float, as_int
from lib.taskflow.done_calc import average_discipline, money_reward
from lib.taskflow.real_life_sheet import COLS, RealLifeSheet

# Сутки в мс — граница «завтра/послезавтра» для проверки повторного ⓧ.
MS_PER_DAY = 86_400_000


def _tomorrow_local_ms(now: datetime) -> int:
    """Завтра 00:00:01 локально в мс — новый task_date для ⓧ (delete.md §5.4)."""
    day = (now + timedelta(days=1)).date()
    dt = datetime.combine(day, dtime(0, 0, 1), tzinfo=now.tzinfo)
    return int(dt.timestamp() * 1000)


def tomorrow_bucket_ms(now: Optional[datetime] = None) -> int:
    """task_date «завтрашней корзины» ⓧ — единственное значение, что пишет skip_task.

    Нужен вызывающим, чтобы отличить задачу, уже перенесённую на завтра, от
    задачи, которая просто стоит в ночном окне (интервальный повтор).
    """
    return _tomorrow_local_ms(now or datetime.now().astimezone())


def _already_tomorrow(task_date: int, bucket_ms: int) -> bool:
    """Переносить нечего: задача уже в корзине «завтра» или стоит ещё дальше.

    Сравнение не «>=», а по границам суток: интервальный повтор
    (repeat_mode 5/6, done.md §10) пишет точное время (02:28) ТОЙ ЖЕ завтрашней
    даты. Это не «уже перенесена», а хвост уходящей ночи — его ещё надо
    закрыть (снять событие дня и поставить в корзину).
    """
    return task_date == bucket_ms or task_date >= bucket_ms + MS_PER_DAY


def _skip_row(row: list[Any], task_date: int, repeat_index: float,
              money: float, break_multiplier: float,
              event_existed: bool) -> list[Any]:
    """Строка A:T после ⓧ: B/E/T не меняются, H — завтра, награда не выплачена."""
    out = list(row)
    out[COLS["start_date"]] = 0
    out[COLS["task_date"]] = task_date
    out[COLS["repeat_index"]] = repeat_index
    # Совместимость с JS (delete.md §11.1): M перезаписывается, но герою не платим.
    out[COLS["money_reward"]] = money
    out[COLS["break_multiplier"]] = break_multiplier
    out[COLS["task_finish_date"]] = 0
    out[COLS["number_of_executions"]] = as_int(
        row[COLS["number_of_executions"]]) + 1
    return out


def skip_task(task_uuid: str, api: Optional[Any] = None,
              now: Optional[datetime] = None) -> dict:
    """ⓧ по task_uuid: перенос на завтра без награды/журнала (delete.md).

    api/now инжектят тесты. Возвращает skipped=True, если task_date уже
    стоит на завтра или дальше (защита от повторного применения).
    """
    api = api or RealLifeSheet()
    now = now or datetime.now().astimezone()
    found = api.find_task_row(task_uuid)
    if found is None:
        return {"ok": False,
                "error": f"задача {task_uuid} не найдена в таблице"}
    row_idx, row = found
    title = str(row[COLS["task_title"]] or "").strip()

    tomorrow_ms = _tomorrow_local_ms(now)
    current_date = as_int(row[COLS["task_date"]])
    if as_int(row[COLS["start_date"]]) == 0 and _already_tomorrow(current_date, tomorrow_ms):
        return {"ok": True, "skipped": True, "title": title,
                "reason": "уже перенесена на завтра"}

    event = api.find_done_event(task_uuid, now)
    event_existed = event is not None
    if event_existed:
        event_id = str(event.get("id") or "").strip()
        if event_id:
            deleted = timing.measure(
                "gcal delete skip-event", api._gcal.delete_event, event_id)
            if not deleted:
                return {"ok": False, "title": title,
                        "error": "не удалось удалить событие календаря"}

    old_ri = as_float(row[COLS["repeat_index"]], 1.0) or 1.0
    old_bm = as_float(row[COLS["break_multiplier"]])
    ri_new = old_ri + (0.1 if event_existed else 0.0) + 1.0
    bm_new = old_bm - 0.1 if event_existed else old_bm

    task_time = as_int(row[COLS["task_time"]])
    avg = average_discipline(api.execution_rows(), now) or 1.0
    date_mode = as_float(row[COLS["date_mode"]], float("nan"))
    money = money_reward(task_time, avg, date_mode)
    if not math.isfinite(money):
        money = 0.0

    api.write_task_row(row_idx, _skip_row(
        row, tomorrow_ms, ri_new, money, bm_new, event_existed))
    return {"ok": True, "title": title, "uuid": task_uuid, "row": row_idx,
            "task_date_ms": tomorrow_ms, "repeat_index": ri_new,
            "break_multiplier": bm_new, "money_written_only": money,
            "event_deleted": event_existed}


def _main(argv: Optional[list[str]] = None) -> int:
    """CLI: `python -m lib.taskflow.skip_task <task_uuid>`. 0 — перенесено."""
    args = [a for a in (sys.argv[1:] if argv is None else argv) if a.strip()]
    if not args:
        print("Укажи task_uuid: python -m lib.taskflow.skip_task <uuid>")
        return 1
    try:
        result = skip_task(args[0])
    except Exception as e:  # нет токена/сети/ошибка запроса
        print(f"[skip] ошибка переноса: {e}")
        return 1
    if result.get("skipped"):
        print(f"[skip] «{result['title']}» уже перенесена на завтра")
        return 0
    if not result.get("ok"):
        print(f"[skip] {result['error']}")
        return 1
    print(f"ⓧ «{result['title']}» перенесена на завтра "
          f"(repeat_index={result['repeat_index']:.2f})")
    return 0


if __name__ == "__main__":
    stamp_stdio()
    raise SystemExit(_main())
