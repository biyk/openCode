"""Вставка событий календаря с откладыванием при сетевом сбое."""

# TOOLTIP: Вставка событий календаря с client id: сетевой сбой → outbox вместо потери события

from datetime import datetime, timedelta
from typing import Optional

from lib.core import timing
from lib.google import gcal_outbox
from lib.google.gcal_defer import defer
from lib.google.google_calendar_mutate import DONE_COLOR


class GoogleCalendarInsertMixin:
    """Миксин GoogleCalendar: insert/update событий с durable outbox."""

    def put_done_event(self, summary: str, description: str, minutes: int,
                       end: datetime, event_id: Optional[str] = None) -> str:
        """Создаёт/обновляет галочку (colorId=7) на [end−minutes, end].

        Без event_id — insert с клиентским id (повтор не создаст дубль),
        с event_id — update того же события. При сетевом сбое мутация
        уходит в outbox, а вызывающий получает id (или event_id).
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
        events = self._calendar_service.events()
        if event_id:
            try:
                ev = timing.execute(events.update(
                    calendarId=self._calendar_id, eventId=event_id,
                    body=body), "gcal events.update")
            except Exception as e:
                return defer("gcal.put_done_event", e, "update", body, "",
                             event_id=event_id)
            return str(ev.get("id", ""))
        client_id = gcal_outbox.new_client_id()
        body["id"] = client_id
        try:
            ev = timing.execute(events.insert(
                calendarId=self._calendar_id, body=body), "gcal events.insert")
        except Exception as e:
            return defer("gcal.put_done_event", e, "insert", body, "",
                         client_id=client_id)
        return str(ev.get("id", ""))

    def create_task_event(self, summary: str, description: str,
                          start: datetime, end: datetime,
                          color_id: Optional[str] = None) -> str:
        """Вставляет событие задачи (автоплан, без colorId по calendar.md §8).

        При сетевом сбое — в outbox с клиентским id; вызывающий получает
        этот id и может продолжать цепочку мутаций над ним.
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
        client_id = gcal_outbox.new_client_id()
        body["id"] = client_id
        try:
            ev = timing.execute(self._calendar_service.events().insert(
                calendarId=self._calendar_id, body=body), "gcal insert")
        except Exception as e:
            return defer("gcal.create_task_event", e, "insert", body, "",
                         client_id=client_id)
        return str(ev.get("id", ""))
