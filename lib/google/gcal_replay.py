"""Проигрывание отложенных мутаций календаря строго в порядке seq.

Сетевой сбой не теряет событие: пока сеть бита, мутации копятся в outbox.
Когда связь восстановилась, эта задача применяет их по порядку. При первом
же сетевом сбое проигрывание останавливается — последующие записи НЕ
перескакивают через незавершённую, поэтому порядок операций сохраняется.

Идемпотентность: insert идёт с client id (Google ответит 409 на повтор),
patch/delete уже применённого события дают 404/410 — считаем успехом.
"""

# TOOLTIP: Проигрывание отложенных мутаций календаря по порядку seq с идемпотентностью 404/409

import argparse
from typing import Any, Optional

from lib.core import timing
from lib.core.errors import is_auth_error, swallowed
from lib.google import gcal_outbox
from lib.google.gcal_defer import is_network_error
from lib.google_calendar import GoogleCalendar

ALREADY_APPLIED = (404, 409, 410)


def _status(exc: BaseException) -> Optional[int]:
    """HTTP-код из HttpError (googleapiclient), если есть."""
    resp = getattr(exc, "resp", None)
    value = getattr(resp, "status", None)
    return value if isinstance(value, int) else None


def _apply(events: Any, row: dict, calendar_id: str) -> None:
    """Одна мутация из журнала; исключение летит вызывающему."""
    op = row.get("op")
    body = dict(row.get("body") or {})
    event_id = row.get("event_id") or body.pop("id", None)
    if op == "insert":
        timing.execute(events.insert(calendarId=calendar_id, body=body),
                       "gcal outbox insert")
    elif op == "update":
        timing.execute(events.update(calendarId=calendar_id,
                                     eventId=event_id, body=body),
                       "gcal outbox update")
    elif op == "patch":
        timing.execute(events.patch(calendarId=calendar_id,
                                    eventId=event_id, body=body),
                       "gcal outbox patch")
    elif op == "delete":
        timing.execute(events.delete(calendarId=calendar_id,
                                     eventId=event_id),
                       "gcal outbox delete")
    else:
        raise ValueError(f"неизвестная операция outbox: {op}")


def replay(gcal: Optional[GoogleCalendar] = None,
           path: Any = None) -> dict:
    """Применяет отложенные мутации; не переставляет записи при сбое."""
    kwargs = {} if path is None else {"path": path}
    rows = gcal_outbox.pending(**kwargs)
    if not rows:
        return {"processed": 0, "applied": 0, "left": 0}
    gcal = gcal or GoogleCalendar()
    gcal._ensure_ready()
    events = gcal._calendar_service.events()
    applied = 0
    for row in rows:
        seq = int(row.get("seq") or 0)
        try:
            _apply(events, row, gcal._calendar_id)
        except Exception as e:
            status = _status(e)
            if status in ALREADY_APPLIED:
                gcal_outbox.drop(seq, **kwargs)
                applied += 1
                continue
            gcal_outbox.bump(seq, str(e), **kwargs)
            swallowed("gcal.replay", e)
            if is_auth_error(e):
                return {"processed": applied + 1, "applied": applied,
                        "left": gcal_outbox.count(**kwargs),
                        "stopped": "auth"}
            if is_network_error(e):
                return {"processed": applied + 1, "applied": applied,
                        "left": gcal_outbox.count(**kwargs),
                        "stopped": "network"}
            # Логическая ошибка записи: пропускаем, чтобы не блокировать очередь
            gcal_outbox.drop(seq, **kwargs)
            continue
        gcal_outbox.drop(seq, **kwargs)
        applied += 1
    return {"processed": len(rows), "applied": applied,
            "left": gcal_outbox.count(**kwargs)}


def _main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m lib.google.gcal_replay",
        description="Применить отложенные мутации календаря")
    parser.parse_args(argv)
    result = replay()
    print(f"[gcal_replay] обработано {result['processed']}, "
          f"применено {result['applied']}, осталось {result['left']}"
          + (f", стоп: {result['stopped']}" if result.get("stopped") else ""))
    return 0 if result["left"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(_main())
