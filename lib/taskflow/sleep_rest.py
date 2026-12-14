# TOOLTIP: Сон как отдых: списывает hero_money за «СОН» по динамической ставке
"""Сон считается отдыхом и расходует общий бюджет hero_money.

Ставка — динамическая: секция `sleep_rest.rate` в файле настроек устройства
(`lib.taskflow.sleep_rate`), читается на каждом списании. При пробуждении
после списания остаток hero_money пересчитывает её (плюс — +10%, минус — −10%)
и пишет обратно в файл — без перезапуска приложения.

Два триггера (§4.4):
1) `settle_after_wake` — конец `wakefix`, уже после фиксации конца сна,
   засчёта «Пробуждения» и переплана дня; здесь же пересчёт ставки;
2) `settle_after_complete` — закрытие любой задачи (✅/⏹, lib/task_complete):
   если предыдущий сон ещё не «обработан», закрываем его здесь (ставку не
   трогаем — пересчёт только по факту «я проснулся»).

Идемпотентность держат ДВА признака в самом событии «СОН»: маркер `fun_sleep`
в description (основной) и `colorId=SLEEP_REST_COLOR` (жёлтый, «обработано»).
Маркер пишется ДО списания: сбой его записи не даст двойного списания при
повторе.

Цвет 7 (DONE_COLOR) остаётся маркером «сегодня уже встали» для `wakefix`;
жёлтый его не подменяет, поэтому закрытие задачи утром не «съедает» реальное
«я проснулся» (оно ещё зафиксирует конец сна и перепланирует день).
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from lib.core.errors import swallowed
from lib.core.tuning import FUN_REWARD_TITLE
from lib.taskflow.rewards_sheet import RewardsSheet
from lib.taskflow.sleep_rate import adjust_rate, current_rate
from lib.taskflow.wake_slots import event_datetime, is_sleep_event

# colorId 5 — жёлтый («Banana») в Google Calendar: «сон обработан как отдых».
SLEEP_REST_COLOR = "5"
# Маркер в description события «СОН»: отдых за него уже списан (основной guard).
SLEEP_REST_MARKER = "fun_sleep"
LOOKBACK = timedelta(hours=24)
AUDIT_PATH = Path("logs") / "fun_holes.log"   # тот же JSONL-аудит, что у дыр
Span = tuple[datetime, datetime]


def _audit(entry: dict) -> None:
    """Строка аудита списания за сон; сбой записи наружу не пускаем."""
    line = json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                       **entry}, ensure_ascii=False, default=str)
    try:
        AUDIT_PATH.parent.mkdir(exist_ok=True)
        with open(AUDIT_PATH, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as error:
        swallowed("sleep_rest.audit", error)


def _span(ev: dict) -> Optional[Span]:
    """(начало, конец) события «СОН»; None для «весь день»/пустого интервала."""
    start = event_datetime(ev.get("start"))
    end = event_datetime(ev.get("end"))
    if start is None or end is None or end <= start:
        return None
    return start, end


def is_settled(ev: dict) -> bool:
    """Отдых за этот сон уже списан (маркер или жёлтая заливка)."""
    if SLEEP_REST_MARKER in str(ev.get("description") or ""):
        return True
    return str(ev.get("colorId") or "").strip() == SLEEP_REST_COLOR


def find_last_sleep(events: list[dict],
                    now: datetime) -> Optional[tuple[dict, Span]]:
    """Последний ЗАВЕРШИВШИЙСЯ «СОН»: (событие, (начало, конец)) или None.

    Идущий сейчас сон (конец в будущем) не берём — длительность ещё не факт.
    """
    best: Optional[tuple[dict, Span]] = None
    for ev in events:
        if not is_sleep_event(ev.get("summary")):
            continue
        span = _span(ev)
        if span is None or span[1] > now:
            continue
        if best is None or span[0] > best[1][0]:
            best = (ev, span)
    return best


def settle_sleep(gcal: Any, sheet: Any, now: datetime,
                 ev: Optional[dict] = None, paint: bool = True,
                 adjust: bool = False) -> bool:
    """Списывает отдых за завершившийся сон; True — если списание прошло.

    `ev` — конкретное событие «СОН» (ветка пробуждения), иначе берём последний
    завершившийся за `LOOKBACK`. `paint=False` — не перекрашивать (пробуждение
    оставляет цвет 7 как маркер подъёма); жёлтый ставит ветка закрытия задачи.
    `adjust=True` (только пробуждение) — пересчитать ставку по остатку денег.
    """
    if ev is None:
        events = gcal.list_events_between(now - LOOKBACK, now)
        found = find_last_sleep(events, now)
    else:
        span = _span(ev)
        found = (ev, span) if span is not None else None
    if found is None:
        return False
    sleep_ev, (start, end) = found
    if end > now or is_settled(sleep_ev):
        return False
    minutes = int(round((end - start).total_seconds() / 60.0))
    if minutes <= 0:
        return False
    rate = current_rate()
    gold_spent = int(round(minutes * rate))
    reward = sheet.find_reward(FUN_REWARD_TITLE)
    base = {"action": "sleep", "sleep_start": start.isoformat(),
            "sleep_end": end.isoformat(), "minutes": minutes, "rate": rate,
            "gold_spent": gold_spent, "event_id": sleep_ev.get("id"),
            "reward_title": FUN_REWARD_TITLE}
    if reward is None:
        _audit({**base, "ok": False, "error": "награды нет в real_life_rewards"})
        return False
    desc = str(sleep_ev.get("description") or "").strip()
    if not gcal.set_event_description(
            sleep_ev["id"], (desc + " " + SLEEP_REST_MARKER).strip()):
        _audit({**base, "ok": False, "error": "маркер не записан"})
        return False
    if paint:
        gcal.set_event_color(sleep_ev["id"], SLEEP_REST_COLOR)
    try:
        claim_id = sheet.spend(reward, gold_spent, now)
    except Exception as error:               # деньги не списаны — маркер уже стоит
        _audit({**base, "claim_item_id": None, "ok": False,
                "error": f"списание: {error}"})
        return swallowed("sleep_rest.spend", error, False)
    if adjust:
        _retune(base, sheet, rate)
    _audit({**base, "claim_item_id": str(claim_id), "ok": True})
    return True


def _retune(base: dict, sheet: Any, rate: float) -> None:
    """Пересчёт ставки по остатку после списания; сбой — ставка как была."""
    try:
        balance = sheet.hero_money()
    except Exception as error:               # баланс не прочитан — не трогаем
        swallowed("sleep_rest.balance", error)
        return
    base["balance"] = balance
    base["rate_after"] = adjust_rate(balance, rate)


def settle_after_wake(google: Any, now: datetime, ev: dict) -> bool:
    """Триггер 1: пробуждение — списать отдых и пересчитать ставку. Не бросает."""
    try:
        return settle_sleep(google, RewardsSheet(google), now, ev=ev,
                            paint=False, adjust=True)
    except Exception as error:               # отдых — не цена команды утра
        return swallowed("sleep_rest.wake", error, False)


def settle_after_complete(gcal: Any, now: datetime) -> bool:
    """Триггер 2: закрылась задача — закрыть сон, если он ещё не обработан.

    Сбой (нет токена/сети/награды) не ломает закрытие задачи — только лог.
    """
    try:
        return settle_sleep(gcal, RewardsSheet(gcal), now, paint=True)
    except Exception as error:
        return swallowed("sleep_rest.complete", error, False)
