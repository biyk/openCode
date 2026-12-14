"""Мутации событий Google Calendar (миксин): перенос начала/конца, удаление."""

from datetime import datetime

from lib.core import timing
from lib.core.errors import swallowed
from lib.google.gcal_defer import defer

# Цвет «галочки» выполнения того же JS-приложения (done.md §0).
DONE_COLOR = "7"


class GoogleCalendarMutateMixin:
    """Миксин GoogleCalendar: изменение существующих событий."""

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
            return defer(ctx, e, "patch", body, False, event_id=event_id)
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
            return defer("gcal.delete_event", e, "delete",
                         {"eventId": event_id}, False, event_id=event_id)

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
            return defer("gcal.move_event.patch", e, "patch", body, False,
                         event_id=event_id)
        return True
