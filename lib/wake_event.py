"""Голосовая команда «я проснулся»: фиксирует конец события «СОН» в календаре.

Ищет в Google Calendar ближайшее мероприятие с названием «СОН», которое
НАЧАЛОСЬ до момента произнесения команды (т.е. сон, от которого
проснулись), и меняет ему только дату завершения на текущий момент
(время начала не трогает). Т.е. команда отмечает, во сколько сон
реально закончился.

После фиксации подъёма перестраивает день: задачи, попавшие в окно сна,
сдвигаются на свободные окна позже (в исходном порядке), а остаток дня
автозаполняется задачами real_life_tasks (см. restart/calendar.md). В
Google Таблицы при этом ничего не пишется — только Calendar.

Дополнительно команда засчитывает по ✅ задачу «Пробуждение» из
JS-приложения (done.md): галочка в календаре, строка real_life_tasks,
журнал task_executions и награда героя. Засчёт не блокирует фиксацию
пробуждения: при его ошибке команда печатает предупреждение. Сама
галочка «Пробуждения» стоит на месте: перенос из окна сна её не трогает.

CLI: `python -m lib.wake_event`. Коды выхода: 0 — конец зафиксирован
(или хотя бы засчитана задача), 1 — событие не найдено и задача не
засчитана / запрос к Google не прошёл.
"""

from datetime import datetime, timedelta
from typing import Optional

from lib.core.errors import swallowed
from lib.core.output import stamp_stdio
from lib.google_calendar import GoogleCalendar
from lib.google.google_calendar_events import GoogleCalendarEventsMixin
from lib.google.google_calendar_mutate import DONE_COLOR
from lib.sleep_event import SLEEP_TITLE_RE
from lib.taskflow.done_task import mark_task_done
from lib.taskflow.real_life_sheet import RealLifeSheet
from lib.taskflow.sleep_rest import settle_after_wake
from lib.taskflow.wake_fill import fill_calendar
# uuid задачи «Пробуждение» + перенос из окна сна — в wake_slots.
from lib.taskflow.wake_slots import (reschedule_sleep_events, WAKE_TASK_UUID)

# Сон, от которого просыпаются, начался не дальше суток назад.
LOOKBACK = timedelta(hours=24)
# Небольшой зазор в будущее: «началось до момента» округляем по now.
LOOKAHEAD = timedelta(hours=1)


class WakeEventHandler:
    """Находит начавшийся «СОН» и переносит его конец на текущий момент."""

    def __init__(self, google: Optional[GoogleCalendar] = None,
                 now: Optional[datetime] = None) -> None:
        self._google = google or GoogleCalendar()
        self._now = now

    @property
    def now(self) -> datetime:
        """Текущее время (для тестов — фиксированное)."""
        return self._now if self._now is not None else datetime.now().astimezone()

    def find_started_sleep_event(self) -> Optional[dict]:
        """«СОН», начавшийся раньше всего недавнего момента.

        Среди событий с названием «СОН», начало которых строго до
        текущего времени, берётся самое позднее по началу — то, от
        которого проснулись сейчас.
        """
        events = self._google.list_events_between(
            self.now - LOOKBACK, self.now + LOOKAHEAD)
        now = self.now
        candidates = []
        for ev in events:
            if not SLEEP_TITLE_RE.search(ev.get("summary") or ""):
                continue
            start = GoogleCalendarEventsMixin._parse_event_datetime(
                ev.get("start"))
            if start is None:
                continue
            if start.tzinfo is None:
                start = start.astimezone()
            if start >= now:
                continue  # ещё не началось
            candidates.append((start, ev))
        if not candidates:
            return None
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return candidates[0][1]

    def fix_wake_end(self) -> Optional[dict]:
        """Меняет конец «СНА» на сейчас (начало не трогает).

        None — если не удалось.
        """
        ev = self.find_started_sleep_event()
        if ev is None:
            return None
        if not self._google.update_event_end(ev["id"], self.now):
            return None
        ev["end"] = self.now.isoformat()
        return ev

    def mark_sleep_done(self, sleep_ev: dict) -> bool:
        """Закрашивает «СОН» в DONE_COLOR — маркер «сегодня уже встали»."""
        try:
            return self._google.set_event_color(sleep_ev["id"], DONE_COLOR)
        except Exception as e:  # нет токена/сети — маркер не критичен
            return swallowed("wake.mark_sleep_done", e, False)

    def replan_day(self, sleep_ev: dict) -> tuple[int, int]:
        """После пробуждения перестраивает день вокруг реальной точки подъёма.

        1) задачи, начавшиеся внутри окна сна [sleep_start, now), сдвигаются
           на свободные окна позже — в исходном порядке и с той же
           длительностью; галочка «Пробуждения» и «СОН» стоят на месте;
           2) остаток дня (now → 23:00) автозаполняется
           задачами real_life_tasks по приоритету (calendar.md). В Таблицы
           не пишет. Возвращает (число_перенесённых, число_запланированных).
        """
        sleep_start = GoogleCalendarEventsMixin._parse_event_datetime(
            sleep_ev.get("start"))
        if sleep_start is not None and sleep_start.tzinfo is None:
            sleep_start = sleep_start.astimezone()
        if sleep_start is None:
            sleep_start = self.now
        day_start = self.now.replace(hour=0, minute=0,
                                     second=0, microsecond=0)
        events = self._google.list_events_between(
            day_start, day_start + timedelta(days=1))
        sheet = RealLifeSheet(self._google)
        known = {str(t.get("task_uuid") or "").strip().lower()
                 for t in sheet.read_all_tasks()}
        known.discard("")
        moved, updated = reschedule_sleep_events(
            self._google, events, sleep_start, self.now, known_uuids=known)
        placed = fill_calendar(self._google, sheet, updated, self.now)
        return moved, placed


def count_wake_task(now: datetime) -> bool:
    """✅ по задаче «Пробуждение»: True — если засчитана (или уже была).

    Ошибки Google не останавливают команду — печать сообщения о них.
    """
    try:
        result = mark_task_done(WAKE_TASK_UUID, now=now)
    except Exception as e:  # нет токена/сети/задача запущена (ожидается ⏹)
        print(f"[wake] «Пробуждение» не засчитано: {e}")
        return False
    if not result.get("ok"):
        print(f"[wake] «Пробуждение» не засчитано: {result.get('error')}")
        return False
    if result.get("skipped"):
        print(f"[wake] «{result['title']}» уже засчитана сегодня")
    else:
        print(f"[wake] ✅ «{result['title']}» засчитана по плану: "
              f"{result['time_spent']} мин, награда {result['money']:.2f}")
    return True


def _main(argv: Optional[list[str]] = None) -> int:
    handler = WakeEventHandler()
    try:
        started = handler.find_started_sleep_event()
    except Exception as e:  # нет токена/сети — сообщаем и падаем
        print(f"[wake] ошибка календаря: {e}")
        return 1
    # «СОН» уже закрашен DONE_COLOR после первого wakefix → сегодня мы
    # вставали. Повторный wakefix (бытовое прошедшее, ложно тянутый Лайей
    # к пробуждению) — ложное срабатывание: не трогаем ни событие, ни день.
    if started is not None and started.get("colorId") == DONE_COLOR:
        print("[wake] «СОН» уже закрыт сегодня (мы встали) — wakefix "
              "игнорируем как ложное срабатывание")
        return 0
    try:
        ev = handler.fix_wake_end()
    except Exception as e:  # нет токена/сети — сообщаем и падаем
        print(f"[wake] ошибка календаря: {e}")
        return 1
    counted = count_wake_task(handler.now)
    if ev is None:
        print("[wake] начавшееся событие «СОН» не найдено")
        return 0 if counted else 1
    handler.mark_sleep_done(ev)   # маркер: больше сегодня wakefix не трогаем
    print(f"[wake] конец «{ev['summary']}» перенесён на "
          f"{handler.now:%d.%m.%Y %H:%M}")
    try:
        moved, placed = handler.replan_day(ev)
        print(f"[wake] из окна сна перенесено: {moved}, "
              f"запланировано на день: {placed}")
    except Exception as e:  # переплан не должен ронять команду пробуждения
        print(f"[wake] день не перепланирован: {e}")
    # Сон как отдых: списываем бюджет ПОСЛЕ всех действий утра (цвет 7 сохраняем).
    settle_after_wake(handler._google, handler.now, ev)
    return 0


if __name__ == "__main__":
    stamp_stdio()  # у дочернего процесса свой stdout — метки ставим здесь
    raise SystemExit(_main())
