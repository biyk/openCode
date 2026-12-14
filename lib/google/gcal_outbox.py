"""Журнал отложенных мутаций Google Calendar (durable outbox).

Сетевой сбой не должен терять событие: при ошибке запроса мутация пишется
в append-only JSONL (`temp/gcal_outbox.jsonl`) и возвращается вызывающему
как «успех» (insert — с заранее выделенным client id). Фоновая задача
(`lib.google.gcal_replay`) проигрывает записи строго в порядке seq.

Формат записи:
    {"seq": 1, "op": "insert", "body": {...}, "client_id": "...",
     "event_id": null, "created_at": "...", "attempts": 0}

Идемпотентность: insert использует client id (Google не создаст дубль),
patch/delete при повторе возвращают 404/409 — replay считает это успехом.
Auth-ошибки (401/403) в очередь НЕ пишутся: их лечит reauth.py, а не сеть.
"""

# TOOLTIP: Отложенные мутации календаря в JSONL: seq задаёт FIFO, client_id — защита от дублей

import json
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

OUTBOX_PATH = Path("temp") / "gcal_outbox.jsonl"


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Межпроцессная блокировка: main.py и cron пишут в журнал одновременно."""
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + 10.0
    fd: Optional[int] = None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.monotonic() > deadline:
                try:
                    lock.unlink()  # stale lock после падения процесса
                except OSError:
                    pass
                continue
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except OSError:
            pass


def new_client_id() -> str:
    """Клиентский id для events.insert: 32 hex-символа, стабилен при повторе."""
    return uuid.uuid4().hex


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path) -> list[dict]:
    """Читает журнал, пропуская битые строки (журнал не должен рваться)."""
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(item, dict) and "seq" in item:
                rows.append(item)
    return rows


def _write(path: Path, rows: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


def _next_seq(rows: list[dict]) -> int:
    return max((int(r.get("seq") or 0) for r in rows), default=0) + 1


def next_seq(path: Optional[Path] = None) -> int:
    """Следующий монотонный номер записи (1-based)."""
    path = path or OUTBOX_PATH
    with _locked(path):
        return _next_seq(_read(path))


def append(op: str, body: dict, *, event_id: Optional[str] = None,
           client_id: Optional[str] = None,
           path: Optional[Path] = None) -> dict:
    """Добавляет мутацию в конец журнала; возвращает созданную запись."""
    path = path or OUTBOX_PATH
    with _locked(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = _read(path)
        row = {
            "seq": _next_seq(rows),
            "op": op,
            "body": body,
            "client_id": client_id,
            "event_id": event_id,
            "created_at": _now(),
            "attempts": 0,
        }
        rows.append(row)
        _write(path, rows)
    return row


def pending(path: Optional[Path] = None) -> list[dict]:
    """Все записи в порядке seq (журнал удаляет успешные, тут всё pending)."""
    path = path or OUTBOX_PATH
    with _locked(path):
        rows = _read(path)
    rows.sort(key=lambda r: int(r.get("seq") or 0))
    return rows


def drop(seq: int, path: Optional[Path] = None) -> bool:
    """Удаляет применённую запись, переписывая файл атомарно."""
    path = path or OUTBOX_PATH
    with _locked(path):
        rows = _read(path)
        keep = [r for r in rows if int(r.get("seq") or 0) != seq]
        if len(keep) == len(rows):
            return False
        _write(path, keep)
    return True


def bump(seq: int, error: str, path: Optional[Path] = None) -> None:
    """Увеличивает счётчик попыток у записи (порядок не меняется)."""
    path = path or OUTBOX_PATH
    with _locked(path):
        rows = _read(path)
        for row in rows:
            if int(row.get("seq") or 0) == seq:
                row["attempts"] = int(row.get("attempts") or 0) + 1
                row["last_error"] = str(error)[:200]
        _write(path, rows)


def count(path: Optional[Path] = None) -> int:
    """Число отложенных мутаций (для диагностики/тестов)."""
    path = path or OUTBOX_PATH
    with _locked(path):
        return len(_read(path))


def clear(path: Optional[Path] = None) -> int:
    """Очищает журнал (только для тестов/ручной чистки)."""
    path = path or OUTBOX_PATH
    with _locked(path):
        n = len(_read(path))
        if path.exists():
            path.unlink()
    return n
