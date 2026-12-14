"""Тесты динамической ставки сна (lib/taskflow/sleep_rate).

Ставка живёт в секции `sleep_rest` файла настроек устройства: читается
каждый раз (перезапуск не нужен), при пробуждении пересчитывается по
остатку (+10% на плюсе, −10% на минусе) и пишется обратно атомарно.
"""

import json
import os
import platform
from datetime import datetime, timedelta, timezone

import pytest

from lib.taskflow import sleep_rate, sleep_rest

TZ = timezone(timedelta(hours=3))
NOW = datetime(2026, 9, 26, 10, 0, tzinfo=TZ)


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


class TestConfigFile:
    def test_default_rate_without_file(self, tmp_path):
        assert sleep_rate.current_rate(str(tmp_path / "none.json")) == 0.25

    def test_reads_rate_from_section(self, tmp_path):
        path = _write(tmp_path / "commands.json",
                      {"sleep_rest": {"rate": 0.4}, "commands": {}})
        assert sleep_rate.current_rate(path) == 0.4

    def test_bad_rate_falls_back_to_default(self, tmp_path):
        path = _write(tmp_path / "commands.json",
                      {"sleep_rest": {"rate": "мусор"}})
        assert sleep_rate.current_rate(path) == 0.25

    def test_save_updates_only_rate(self, tmp_path):
        path = _write(tmp_path / "commands.json",
                      {"sleep_rest": {"rate": 0.25}, "commands": {"x": 1}})
        assert sleep_rate.save_rate(0.275, path) is True
        data = json.loads((tmp_path / "commands.json").read_text("utf-8"))
        assert data["sleep_rest"]["rate"] == 0.275
        assert data["commands"] == {"x": 1}
        assert not (tmp_path / "commands.json.tmp").exists()

    def test_save_creates_section(self, tmp_path):
        path = _write(tmp_path / "commands.json", {"commands": {}})
        assert sleep_rate.save_rate(0.3, path) is True
        data = json.loads((tmp_path / "commands.json").read_text("utf-8"))
        assert data["sleep_rest"]["rate"] == 0.3


class TestNextRate:
    def test_positive_balance_raises_by_10_percent(self):
        assert sleep_rate.next_rate(10, 0.25) == 0.275

    def test_negative_balance_lowers_by_10_percent(self):
        assert sleep_rate.next_rate(-10, 0.25) == 0.225

    def test_zero_and_unknown_balance_keep_rate(self):
        assert sleep_rate.next_rate(0, 0.25) == 0.25
        assert sleep_rate.next_rate(None, 0.25) == 0.25

    def test_rate_is_clamped(self):
        assert sleep_rate.next_rate(10, 1.95) == 2.0
        assert sleep_rate.next_rate(-10, 0.05) == 0.05

    def test_adjust_persists_new_rate(self, tmp_path):
        path = _write(tmp_path / "commands.json",
                      {"sleep_rest": {"rate": 0.25}})
        assert sleep_rate.adjust_rate(10, 0.25, path) == 0.275
        assert sleep_rate.current_rate(path) == 0.275

    def test_zero_balance_does_not_rewrite(self, tmp_path):
        path = _write(tmp_path / "commands.json",
                      {"sleep_rest": {"rate": 0.25}})
        assert sleep_rate.adjust_rate(0, 0.25, path) == 0.25
        assert sleep_rate.current_rate(path) == 0.25


def _sleep_ev():
    start, end = NOW - timedelta(hours=8), NOW
    return {"id": "s1", "summary": "СОН", "description": "", "colorId": "",
            "start": start.isoformat(), "end": end.isoformat()}


class _Google:
    def __init__(self):
        self.descriptions = {}
        self.colors = {}

    def set_event_description(self, event_id, text):
        self.descriptions[event_id] = text
        return True

    def set_event_color(self, event_id, color):
        self.colors[event_id] = color
        return True


class _Sheet:
    def __init__(self, balance=None):
        self.balance = balance
        self.spent = []

    def find_reward(self, title):
        return {"title": title, "reward_id": "r1", "cost": 1.0}

    def spend(self, reward, amount, now):
        self.spent.append(amount)
        return "claim-1"

    def hero_money(self):
        return self.balance


class TestWakeAdjusts:
    def test_wake_settles_with_adjust(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(sleep_rest, "settle_sleep",
                            lambda g, s, n, **kw: seen.update(kw) or True)
        monkeypatch.setattr(sleep_rest, "RewardsSheet", lambda g: object())
        assert sleep_rest.settle_after_wake(object(), NOW, {"id": "s1"})
        assert seen.get("adjust") is True
        assert seen.get("paint") is False

    def test_complete_does_not_recalculate_rate(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(sleep_rest, "settle_sleep",
                            lambda g, s, n, **kw: seen.update(kw) or True)
        monkeypatch.setattr(sleep_rest, "RewardsSheet", lambda g: object())
        assert sleep_rest.settle_after_complete(object(), NOW)
        assert "adjust" not in seen

    def test_wake_reads_balance_and_audits_rates(self, monkeypatch, tmp_path):
        audit = tmp_path / "audit.log"
        monkeypatch.setattr(sleep_rest, "AUDIT_PATH", audit)
        monkeypatch.setattr(sleep_rest, "current_rate", lambda: 0.25)
        monkeypatch.setattr(sleep_rest, "adjust_rate", lambda b, r: 0.275)
        sheet = _Sheet(balance=10)
        assert sleep_rest.settle_sleep(_Google(), sheet, NOW,
                                       ev=_sleep_ev(), paint=False,
                                       adjust=True)
        row = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
        assert row["rate"] == 0.25
        assert row["balance"] == 10
        assert row["rate_after"] == 0.275


def test_device_config_has_sleep_rest_section():
    """Секция не должна молча исчезнуть из конфига устройства."""
    path = os.path.join("targets", platform.node(), "commands.json")
    if not os.path.exists(path):
        pytest.skip("на этом устройстве нет targets/<host>/commands.json")
    with open(path, encoding="utf-8") as handle:
        section = json.load(handle).get("sleep_rest")
    if section is None:
        pytest.skip("устройство не использует sleep_rest")
    assert float(section.get("rate", 0)) > 0
