"""Мутации событий Google Calendar (миксин): перенос начала/конца, удаление."""

from datetime import datetime, timedelta
from typing import Optional

from lib.core import timing
from lib.core.errors import swallowed

# Цвет «галочки» выполнения того же JS-приложения (done.md §0).
DONE_COLOR = "7"


class GoogleCalendarMutateMixin:
    """Миксин GoogleCalendar: изменение существующих событий."""

    def put_done_event(self, summary: str, description: str, minutes: int,
                       end: datetime, event_id: Optional[str] = None) -> str:
        """Создаёт/обновляет событие-«галочку» (colorId=7) длительностью minutes.

        Интервал — [end − minutes, end]: выполнение засчитывается по плану
        и оканчивается в момент нажатия (done.md §7). Без event_id вставляет
        новое событие, с event_id — обновляет существующее (так JS-клиент
        превращает запланированное событие задачи в галочку). Пустая строка
        — запрос не прошёл.
        """
        self._ensure_ready()
        if end.tzinfo is None:
            end = end.astimezone()
        start = end - timedelta(minutes=max(1, int(minutes)))
        body = {
            "summary": summary,
            "description": description,
            "colorId": DONE_COLOR,
            "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": end.isoformat()},
        }
        try:
            events = self._calendar_service.events()
            if event_id:
                ev = timing.execute(events.update(
                    calendarId=self._calendar_id, eventId=event_id,
                    body=body), "gcal events.update")
            else:
                ev = timing.execute(events.insert(
                    calendarId=self._calendar_id,
                    body=body), "gcal events.insert")
        except Exception as e:
            return swallowed("gcal.put_done_event", e, "")
        return str(ev.get("id", ""))

    def _update_bound(self, event_id: str, field: str, value: datetime,
                      strict: bool) -> bool:
        """Меняет одну границу события (start|end), вторую не трогает.

        False — если событие «весь день» (менять нечего), новая граница
        зашла за старую или запрос не прошёл.
        """
        self._ensure_ready()
        try:
            ev = timing.execute(self._calendar_service.events().get(
                calendarId=self._calendar_id, eventId=event_id), "gcal get")
        except Exception as e:
            return swallowed("gcal.update_bound.get", e, False)
        span = ev.get(field) or {}
        other_raw = (ev.get("end" if field == "start" else "start") or {}) \
            .get("dateTime")
        if not span.get("dateTime") or not other_raw:
            return False                       # «весь день» — времени нет
        try:
            other = datetime.fromisoformat(other_raw)
        except ValueError:
            return False
        if value.tzinfo is None:
            value = value.astimezone()
        if (value >= other.astimezone(value.tzinfo)) if strict \
                else (value <= other.astimezone(value.tzinfo)):
            return False  # границы переставились — Google не примет
        return self._patch(event_id, {field: {"dateTime": value.isoformat()}},
                           f"gcal.update_event_{field}")

    def update_event_start(self, event_id: str, new_start: datetime) -> bool:
        """Меняет ТОЛЬКО дату начала события; конец остаётся как был."""
        return self._update_bound(event_id, "start", new_start, True)

    def update_event_end(self, event_id: str, new_end: datetime) -> bool:
        """Меняет ТОЛЬКО дату завершения события; начало остаётся как был."""
        return self._update_bound(event_id, "end", new_end, False)

    def _patch(self, event_id: str, body: dict, ctx: str) -> bool:
        """events().patch одним полем; False и лог при сбое запроса."""
        self._ensure_ready()
        try:
            timing.execute(self._calendar_service.events().patch(
                calendarId=self._calendar_id, eventId=event_id,
                body=body), "gcal patch")
        except Exception as e:
            return swallowed(ctx, e, False)
        return True

    def set_event_color(self, event_id: str, color_id: str) -> bool:
        """Ставит colorId события, не трогая время/текст.

        Маркер «сделано» без пересоздания: напр. «СОН» закрашивается
        DONE_COLOR после первого подъёма. False — запрос не прошёл.
        """
        return self._patch(event_id, {"colorId": str(color_id)},
                           "gcal.set_event_color")

    def set_event_summary(self, event_id: str, summary: str) -> bool:
        """Меняет заголовок события, не трогая время и цвет.

        Нужна, чтобы переименовать уже вставленные развлечения: маркер в
        description при этом остаётся, поэтому дыра повторно не закрывается.
        """
        return self._patch(event_id, {"summary": summary},
                           "gcal.set_event_summary")

    def set_event_description(self, event_id: str, description: str) -> bool:
        """Пишет description события, не трогая время, заголовок и цвет.

        Нужно для маркеров (напр. `fun_sleep` — отдых за сон уже списан).
        False — запрос не прошёл.
        """
        return self._patch(event_id, {"description": description},
                           "gcal.set_event_description")

    def delete_event(self, event_id: str) -> bool:
        """Удаляет событие по id. True — если запрос прошёл."""
        self._ensure_ready()
        try:
            timing.execute(self._calendar_service.events().delete(
                calendarId=self._calendar_id, eventId=event_id), "gcal delete")
            return True
        except Exception as e:
            return swallowed("gcal.delete_event", e, False)

    def move_event(self, event_id: str, new_start: datetime,
                   new_end: datetime) -> bool:
        """Переносит событие на [new_start, new_end] (обе границы сразу).

        Нужно при перестановке задач из окна сна на свободные окна.
        False — если границы невалидны или запрос не прошёл.
        """
        self._ensure_ready()
        if new_start.tzinfo is None:
            new_start = new_start.astimezone()
        if new_end.tzinfo is None:
            new_end = new_end.astimezone()
        if new_end <= new_start:
            return False  # конец раньше начала — Google не примет
        body = {
            "start": {"dateTime": new_start.isoformat()},
            "end": {"dateTime": new_end.isoformat()},
        }
        try:
            timing.execute(self._calendar_service.events().patch(
                calendarId=self._calendar_id, eventId=event_id,
                body=body), "gcal move_event")
        except Exception as e:
            return swallowed("gcal.move_event.patch", e, False)
        return True

    def create_task_event(self, summary: str, description: str,
                          start: datetime, end: datetime,
                          color_id: Optional[str] = None) -> str:
        """Вставляет запланированное событие задачи (автоплан, БЕЗ colorId).

        colorId не ставится намеренно (calendar.md §8): иначе UI сочтёт
        событие выполненным. Развлечениям цвет нужен — он приходит в
        color_id. Пустая строка — запрос не прошёл.
        """
        self._ensure_ready()
        if start.tzinfo is None:
            start = start.astimezone()
        if end.tzinfo is None:
            end = end.astimezone()
        body = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": end.isoformat()},
        }
        if color_id:
            body["colorId"] = str(color_id)
        try:
            ev = timing.execute(self._calendar_service.events().insert(
                calendarId=self._calendar_id, body=body), "gcal insert")
        except Exception as e:
            return swallowed("gcal.create_task_event", e, "")
        return str(ev.get("id", ""))
