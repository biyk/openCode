# TOOLTIP: Динамическая ставка сна: чтение/запись sleep_rest.rate и шаг ±10% по балансу
"""Ставка списания за сон живёт в файле настроек устройства.

Секция `sleep_rest` в `targets/<host>/commands.json`; ключ `rate` — hero_money
за минуту сна. Файл читается на КАЖДОМ списании и пишется атомарно, поэтому
живой `CommandMatcher` (перечитывает commands.json по mtime) и дочерние
процессы (`lib.wake_event`, `lib.task_complete`) видят новую ставку без
перезапуска приложения.

Правило пересчёта (при пробуждении, уже после списания): остаток hero_money
положительный — ставка ×1.1, отрицательный — ×0.9, ноль или остаток не
прочитан — не трогаем. Границы MIN_RATE/MAX_RATE не дают ставке уйти в ноль
или разогнаться бесконечно; шаг RATE_STEP.
"""

import json
import os
import platform
from typing import Any, Optional

from lib.core.errors import swallowed
from lib.voice_cmd.config_loader import get_device_commands_path

SLEEP_REST_SECTION = "sleep_rest"
DEFAULT_RATE = 0.25      # hero_money за минуту сна, если в файле ставки нет
MIN_RATE = 0.05
MAX_RATE = 2.0
RATE_STEP = 0.1          # ±10% за утро
RATE_PRECISION = 4


def _config_path() -> str:
    """Файл настроек устройства (commands.json) — тот же, что читает матчер."""
    return get_device_commands_path(platform.node())


def _section(path: Optional[str] = None) -> dict:
    """Секция `sleep_rest`; пусто — дефолты (нет файла, битый JSON — fail-open)."""
    try:
        with open(path or _config_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get(SLEEP_REST_SECTION) or {}
    except Exception as error:            # ставка не цена списания — дефолт
        return swallowed("sleep_rate.config", error, {}) or {}


def _number(value: Any, default: float) -> float:
    """Число из конфига; мусор — дефолт."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def current_rate(path: Optional[str] = None) -> float:
    """Действующая ставка (файл читается каждый раз — без перезапуска)."""
    rate = _number(_section(path).get("rate"), DEFAULT_RATE)
    return rate if rate > 0 else DEFAULT_RATE


def save_rate(rate: float, path: Optional[str] = None) -> bool:
    """Атомарно пишет ставку в файл настроек; True — записано."""
    target = path or _config_path()
    try:
        with open(target, encoding="utf-8") as handle:
            data = json.load(handle)
        data.setdefault(SLEEP_REST_SECTION, {})["rate"] = round(
            rate, RATE_PRECISION)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=4)
            handle.write("\n")
        os.replace(tmp, target)
        return True
    except Exception as error:            # ставка не цена списания
        return swallowed("sleep_rate.write", error, False)


def next_rate(balance: Optional[float], rate: float) -> float:
    """Ставка по остатку: плюс → +10%, минус → −10%, ноль/None — как было."""
    if balance is None or balance == 0:
        return rate
    new_rate = rate * (1 + RATE_STEP) if balance > 0 else rate * (1 - RATE_STEP)
    return round(min(max(new_rate, MIN_RATE), MAX_RATE), RATE_PRECISION)


def adjust_rate(balance: Optional[float], rate: float,
                path: Optional[str] = None) -> float:
    """Новая ставка по остатку и её запись в файл; None-баланс — без изменений."""
    new_rate = next_rate(balance, rate)
    if new_rate != rate:
        save_rate(new_rate, path)
    return new_rate
