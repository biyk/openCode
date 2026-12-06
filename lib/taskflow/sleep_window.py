"""Окно текущего сна и правило «какая задача относится к уходящему дню».

Вынесено из `sleep_cleanup.py`, чтобы тот остался в пределах 200 строк.

Границы считаются по локальному календарю, а не по полуночи в миллисекундах:
задача с интервальным повтором (`repeat_mode` 5/6, done.md §10) получает
`last_execution + repeat_index × сутки`, то есть точное время суток (02:28),
а не 00:00:01. Поэтому «сегодня» — это ещё и всё, что попало в текущую ночь
до LOGICAL_DAY_CUTOFF_HOUR, а задача, уже выполненная сегодня, в это окно не
попадает: её `task_date` — следующая итерация, а не хвост уходящего дня.
"""

from datetime import datetime, timedelta
from typing import Any, Optional

from lib.taskflow.cells import as_int
from lib.taskflow.wake_slots import event_datetime, is_sleep_event

# Сон до этого часа относится к предыдущему дню (после полуночи — тот же ночной сон).
LOGICAL_DAY_CUTOFF_HOUR = 6


def current_sleep(events: list[dict], now: datetime) -> Optional[dict]:
    """Активное сейчас событие «СОН»: start_ms/end_ms, или None если сейчас не сон."""
    for ev in events or []:
        if not is_sleep_event(ev.get("summary")):
            continue
        start = event_datetime(ev.get("start"))
        end = event_datetime(ev.get("end"))
        if start and start <= now and (end is None or now < end):
            return {"start_ms": int(start.timestamp() * 1000),
                    "end_ms": int(end.timestamp() * 1000) if end else None}
    return None


def logical_day_cutoff_ms(sleep_start_ms: int, tzinfo) -> int:
    """Начало суток после логического дня сна (мс) — граница «сегодня/завтра»."""
    start = datetime.fromtimestamp(sleep_start_ms / 1000, tz=tzinfo)
    logical = start if start.hour >= LOGICAL_DAY_CUTOFF_HOUR else start - timedelta(days=1)
    cutoff = logical.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return int(cutoff.timestamp() * 1000)


def night_end_ms(sleep_start_ms: int, tzinfo) -> int:
    """Конец текущей ночи по локальному календарю: граница суток + 6 ч."""
    cutoff = logical_day_cutoff_ms(sleep_start_ms, tzinfo)
    return cutoff + LOGICAL_DAY_CUTOFF_HOUR * 3600 * 1000


def night_window(sleep_start_ms: int, sleep_end_ms: Optional[int],
                 tzinfo) -> Optional[tuple[int, int]]:
    """Окно [начало сна, конец ночи) для задач с точным временем суток."""
    end = night_end_ms(sleep_start_ms, tzinfo)
    if sleep_end_ms is not None:
        end = min(end, sleep_end_ms)      # не тянемся дальше реального подъёма
    return (sleep_start_ms, end) if end > sleep_start_ms else None


def executed_today(row: dict[str, Any], now: datetime) -> bool:
    """Задача уже выполнялась сегодня — её следующая итерация завтрашняя."""
    last = as_int(row.get("last_execution"))
    if last <= 0:
        return False
    try:
        moment = datetime.fromtimestamp(last / 1000, now.tzinfo)
    except (OSError, OverflowError, ValueError):
        return False
    return moment.date() == now.date()


def belongs_to_sleep(row: dict[str, Any], cutoff_ms: int,
                     window: Optional[tuple[int, int]],
                     bucket_ms: Optional[int] = None,
                     now: Optional[datetime] = None) -> bool:
    """Не начата и относится к уходящему дню либо к текущей ночи.

    `bucket_ms` — task_date «завтрашней корзины» ⓧ (00:00:01): такая задача уже
    перенесена на завтра и повторно не трогается, даже если попадает в окно ночи.
    """
    if as_int(row.get("start_date")) != 0 or as_int(row.get("task_finish_date")) != 0:
        return False
    task_date = as_int(row.get("task_date"))
    if task_date <= 0:
        return False
    if task_date < cutoff_ms:
        return True
    if window is None:
        return False
    if bucket_ms is not None and task_date == bucket_ms:
        return False
    if now is not None and executed_today(row, now):
        return False
    return window[0] <= task_date < window[1]
