"""Крон-задача: при входе в окно СОН подчистить сегодняшние задачи.

Каждую минуту: паузы→✅ (mark_task_done), не начатые сегодня/просроченные→ⓧ
(skip_task), запущенные не трогаем. Идемпотентность по start_ms сна.
Аудит: logs/sleep_cleanup.log (JSONL), state: temp/sleep_cleanup_state.json.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from lib.core.errors import swallowed
from lib.core.output import stamp_stdio
from lib.taskflow.cells import as_int
from lib.taskflow.done_task import mark_task_done
from lib.taskflow.real_life_sheet import COLS, RealLifeSheet
from lib.taskflow.skip_task import skip_task
from lib.taskflow.wake_slots import event_datetime, is_sleep_event

STATE_PATH = Path("temp") / "sleep_cleanup_state.json"
AUDIT_PATH = Path("logs") / "sleep_cleanup.log"
PREFIX = "[SleepCleanup]"
# Сон до этого часа относится к предыдущему дню (после полуночи — тот же ночной сон).
LOGICAL_DAY_CUTOFF_HOUR = 6


def _audit(entry: dict) -> None:
    line = json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                       **entry}, ensure_ascii=False, default=str)
    try:
        AUDIT_PATH.parent.mkdir(exist_ok=True)
        with open(AUDIT_PATH, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as error:
        swallowed("sleep_cleanup.audit", error)


def _info(output: Any, message: str) -> None:
    text = f"{PREFIX} {message}"
    if output is not None:
        output.print_info(text)
    else:
        try:
            print(text)
        except UnicodeEncodeError:
            print(text.encode("cp1251", "replace").decode("cp1251"))


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as error:
        return swallowed("sleep_cleanup.state", error, {})


def _save_state(path: Path, handled_sleep_start_ms: int) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"handled_sleep_start_ms": int(handled_sleep_start_ms)},
                               ensure_ascii=False), encoding="utf-8")


def _current_sleep_start(events: list[dict], now: datetime) -> Optional[int]:
    """Start-ms текущего активного СОН, или None если сейчас не сон."""
    for ev in events or []:
        if not is_sleep_event(ev.get("summary")):
            continue
        start = event_datetime(ev.get("start"))
        end = event_datetime(ev.get("end"))
        if start and start <= now and (end is None or now < end):
            return int(start.timestamp() * 1000)
    return None


def _logical_day_cutoff_ms(sleep_start_ms: int, tzinfo) -> int:
    """Верхняя граница task_date для пропущенных в этот сон задач (логический день сна)."""
    start = datetime.fromtimestamp(sleep_start_ms / 1000, tz=tzinfo)
    logical = start if start.hour >= LOGICAL_DAY_CUTOFF_HOUR else start - timedelta(days=1)
    cutoff = logical.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return int(cutoff.timestamp() * 1000)


def _is_not_started_today(row: dict[str, Any], cutoff_ms: int) -> bool:
    """Не начата и относится к сегодняшнему/просроченному списку дня сна."""
    if as_int(row.get("start_date")) != 0 or as_int(row.get("task_finish_date")) != 0:
        return False
    return 0 < as_int(row.get("task_date")) < cutoff_ms


def _is_paused(row: dict[str, Any]) -> bool:
    return as_int(row.get("start_date")) == 0 and as_int(row.get("task_finish_date")) != 0


def cleanup_on_sleep(now: Optional[datetime] = None, gcal: Any = None,
                     api: Any = None, output: Any = None,
                     state_path: Optional[Path] = None) -> dict:
    """Выполнить cleanup при входе в СОН. Возвращает сводку."""
    now = now or datetime.now().astimezone()
    state_path = state_path or STATE_PATH
    from lib.google_calendar import GoogleCalendar

    gcal = gcal or GoogleCalendar()
    api = api or RealLifeSheet(gcal)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = gcal.list_events_between(day_start, day_start + timedelta(days=1))
    sleep_start_ms = _current_sleep_start(events, now)
    summary = {"ok": True, "in_sleep": sleep_start_ms is not None,
               "sleep_start_ms": sleep_start_ms,
               "done": [], "skipped_cross": [], "left": [], "errors": []}
    if sleep_start_ms is None:
        _audit({"action": "check", "in_sleep": False, "reason": "сейчас не окно СОН"})
        return summary

    state = _load_state(state_path)
    if int(state.get("handled_sleep_start_ms") or 0) == sleep_start_ms:
        _audit({"action": "skip", "in_sleep": True, "sleep_start_ms": sleep_start_ms,
                "reason": "вход в СОН уже обработан"})
        summary["already_handled"] = True
        return summary

    _info(output, f"вход в СОН обнаружен (start_ms={sleep_start_ms}), "
                  "начинаю cleanup")
    _audit({"action": "enter", "sleep_start_ms": sleep_start_ms})
    cutoff_ms = _logical_day_cutoff_ms(sleep_start_ms, now.tzinfo)
    rows = api.read_all_tasks()

    for row in rows:
        title = str(row.get("task_title") or "").strip()
        uuid = str(row.get("task_uuid") or "").strip()
        if not uuid:
            continue
        ctx = {"uuid": uuid, "title": title,
               "start_date": as_int(row.get("start_date")),
               "task_finish_date": as_int(row.get("task_finish_date")),
               "task_date": as_int(row.get("task_date")),
               "sleep_start_ms": sleep_start_ms}
        try:
            if as_int(row.get("start_date")) != 0:
                _audit({"action": "leave_running", **ctx, "reason": "задача запущена — не трогаем"})
                summary["left"].append({"uuid": uuid, "title": title, "reason": "running"})
            elif _is_paused(row):
                res = mark_task_done(uuid, api=api, now=now)
                if res.get("skipped") and res.get("reason") == "уже засчитано сегодня":
                    f = api.find_task_row(uuid)
                    if f:
                        f[1][COLS["task_finish_date"]] = 0
                        f[1][COLS["start_date"]] = 0
                        api.write_task_row(f[0], f[1])
                        res["pause_cleared"] = True
                _audit({"action": "done_paused", **ctx, "result": res})
                summary["done"].append({"uuid": uuid, "title": title, "result": res})
                _info(output, f"пауза→✅ «{title}» ({uuid})")
            elif _is_not_started_today(row, cutoff_ms):
                res = skip_task(uuid, api=api, now=now)
                _audit({"action": "skip_not_started_today", **ctx, "result": res})
                summary["skipped_cross"].append({"uuid": uuid, "title": title, "result": res})
                _info(output, f"не начата сегодня→ⓧ «{title}» ({uuid})")
            else:
                _audit({"action": "leave", **ctx,
                        "reason": "не пауза и не сегодняшняя/просроченная"})
                summary["left"].append({"uuid": uuid, "title": title,
                                        "reason": "not_today_or_other"})
        except Exception as error:
            swallowed("sleep_cleanup.task", error)
            _audit({"action": "error", **ctx, "error": str(error)})
            summary["errors"].append({"uuid": uuid, "title": title,
                                      "error": str(error)})
            _info(output, f"ошибка «{title}» ({uuid}): {error}")

    summary["ok"] = not summary["errors"]
    if not summary["errors"]:
        _save_state(state_path, sleep_start_ms)
        _audit({"action": "state_saved", "sleep_start_ms": sleep_start_ms})
    else:
        _audit({"action": "state_not_saved", "sleep_start_ms": sleep_start_ms,
                "reason": "были ошибки, повторим на следующей минуте"})
    _audit({"action": "summary", "sleep_start_ms": sleep_start_ms,
            "done": len(summary["done"]), "skipped_cross": len(summary["skipped_cross"]),
            "left": len(summary["left"]), "errors": len(summary["errors"])})
    _info(output, f"итог: пауза→✅={len(summary['done'])}, "
                  f"не начаты→ⓧ={len(summary['skipped_cross'])}, "
                  f"оставлены={len(summary['left'])}, ошибки={len(summary['errors'])}")
    return summary


def _main(argv: Optional[list[str]] = None) -> int:
    try:
        result = cleanup_on_sleep()
    except Exception as e:
        swallowed("sleep_cleanup.fatal", e)
        _audit({"action": "fatal", "error": str(e)})
        print(f"[sleep_cleanup] фатальная ошибка: {e}")
        return 1
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    stamp_stdio()
    raise SystemExit(_main())
