"""Доступ к секциям конфига commands.json (миксин матчера)."""


class CommandConfigMixin:
    """Миксин CommandMatcher: llm/intent/match/requires/provides/statuses."""

    def get_llm_config(self) -> dict:
        """Возвращает конфигурацию для LLM."""
        return self._data.get("llm", {})

    def get_intent_config(self) -> dict:
        """Возвращает конфигурацию интеллектуального классификатора команд."""
        return self._data.get("intent", {})

    def get_decision_config(self) -> dict:
        """Возвращает конфигурацию decision-слоя (Laya).

        Секция `decision` в commands.json: url сервера, порог confidence,
        критерии команд и опциональный auto_launch (exe/модель/порт).
        """
        return self._data.get("decision", {})

    def match_config(self) -> dict:
        """Возвращает словарь {command_id: [фразы]} для классификатора."""
        return self._data.get("match", {})

    def get_skills_config(self) -> dict:
        """Возвращает конфигурацию скиллов."""
        return self._data.get("skills", {})

    def get_opencode_cli_config(self) -> dict:
        """Возвращает конфигурацию фолбэка в console opencode."""
        return self._data.get("opencode_cli", {})

    def get_google_config(self) -> dict:
        """Возвращает конфигурацию интеграции Google (calendar/tasks)."""
        return self._data.get("google", {})

    def get_shopping_config(self) -> dict:
        """Возвращает секцию `shopping` (таблица списка покупок + dedup).

        Ключи: spreadsheet_id, sheet_name, sheet_id (gid листа) и
        dedup {enabled, fuzzy, threshold} — поиск дубликатов при
        добавлении; по умолчанию выключен.
        """
        return self._data.get("shopping", {})

    def get_task_monitor_config(self) -> dict:
        """Возвращает секцию `task_monitor` (фоновый контроль таблицы задач).

        Ключи: enabled, interval_min (как часто читать real_life_tasks),
        answer_timeout_s (сколько секунд реплика считается ответом на
        вопрос); значения по умолчанию — в lib.core.tuning.
        """
        return self._data.get("task_monitor", {})

    def get_record_gate_config(self) -> dict:
        """Возвращает секцию `record_gate` (шлюз захвата микрофона).

        Ключи: enabled, allowed_device (подстрока имени «тихого» устройства,
        в наушниках медиа не течёт в микрофон), poll_s (как часто опрашивать
        Core Audio), min_peak, voice_tail_s (хвост после своей озвучки),
        ignored_processes (чей звук не считать медиа; по умолчанию пусто —
        своя озвучка тоже медиа); значения по умолчанию — в lib.core.tuning.
        """
        return self._data.get("record_gate", {})

    def get_mic_config(self) -> dict:
        """Возвращает секцию `mic` (какой микрофон слушать).

        Ключи: headphone_device (подстрока имени гарнитуры; по умолчанию —
        `record_gate.allowed_device`), laptop_device (подстрока имени
        микрофона ноутбука), headset_mic (говорить в микрофон BT-гарнитуры —
        с ней её стерео-звук молчит, поэтому по умолчанию false), poll_s (как
        часто пересобирать поток захвата); значения по умолчанию — в
        lib.stt.mic_stream.
        """
        return self._data.get("mic", {})

    def get_speak_gate_config(self) -> dict:
        """Возвращает секцию `speak_gate` (шлюз озвучки, §4.14).

        Ключи: enabled, headphone_device (подстрока имени наушников; по
        умолчанию — `record_gate.allowed_device`), ttl_s (сколько секунд держать
        вердикт); значения по умолчанию — в lib.runtime.speak_gate. Выключенная
        секция означает озвучку без ограничений.
        """
        return self._data.get("speak_gate", {})

    def get_fun_holes_config(self) -> dict:
        """Возвращает секцию `fun_holes` (развлечения в дырах календаря).

        Ключи: enabled, min_gap_min (короче какой дыры не заполняем),
        lookback_days (за сколько дней искать мероприятие-донор цвета);
        значения по умолчанию — в lib.core.tuning.
        """
        return self._data.get("fun_holes", {})

    def get_sleep_rest_config(self) -> dict:
        """Возвращает секцию `sleep_rest` (динамическая ставка за сон).

        Ключ `rate` — hero_money за минуту сна; читается/пересчитывается
        `lib.taskflow.sleep_rate` прямо из файла, поэтому правка подхватывается
        живым процессом по mtime (перезапуск не нужен).
        """
        return self._data.get("sleep_rest", {})

    def get_flavor_config(self) -> dict:
        """Возвращает секцию `flavor` (оживление ответа креативной фразой).

        Ключи: enabled, max_len (предельная длина фразы, символов),
        timeout_s (сколько ждать ответ LLM), prompt (путь к шаблону);
        значения по умолчанию — в lib.core.flavor.
        """
        return self._data.get("flavor", {})

    def get_telegram_config(self) -> dict:
        """Возвращает секцию `telegram` (бот: команды текстом из мессенджера).

        Ключи: enabled, token_env (имя переменной окружения с токеном),
        allowed_chat_ids (whitelist чатов), proxy ("socks5h://host:port",
        если прямого маршрута до Telegram нет), poll_timeout_s, retry_s,
        max_len; значения по умолчанию — в lib.core.tuning. Токен в JSON
        не хранится.
        """
        return self._data.get("telegram", {})

    def get_monitor_config(self) -> dict:
        """Возвращает секцию `monitor` (панель «что сейчас живёт»).

        Ключи: enabled (писать heartbeat и держать смотрителя), board_port
        (порт доски знаний, где лежит вкладка «Сервисы»; дефолт
        MONITOR_BOARD_PORT), auto_open (открыть её при старте), omni_enabled,
        omni_url, omni_interval_s (как часто пробовать), omni_hang_fails и
        omni_hang_after_s (когда молчание считается зависанием), omni_warmup_s
        (потолок прогрева после нашего запуска), omni_backoff_s (список пауз
        между перезапусками), omni_budget_restarts + omni_budget_window_s
        (бюджет перезапусков); дефолты — lib.monitor.tuning.
        """
        return self._data.get("monitor", {})

    def requires_map(self) -> dict:
        """Возвращает {command_id: [статусы]} — условия запуска команд."""
        return self._data.get("requires", {})

    def provides_map(self) -> dict:
        """Возвращает {command_id: [статусы]} — статусы после успеха."""
        return self._data.get("provides", {})

    def sequences(self) -> dict:
        """Возвращает {sequence_id: {steps: [...]}} составных команд."""
        return self._data.get("sequences", {})

    def requires_for(self, cmd_id: str) -> list[str]:
        """Возвращает статусы, требуемые для запуска команды."""
        requires = self.requires_map().get(cmd_id, [])
        return list(requires)

    def provides_for(self, cmd_id: str) -> list[str]:
        """Возвращает статусы, выставляемые после успеха команды."""
        provides = self.provides_map().get(cmd_id, [])
        return list(provides)

    def needs_text(self, cmd_id: str) -> bool:
        """True, если шаблон команды использует {{text}} (свободный текст)."""
        cmd = self._data.get("commands", {}).get(cmd_id)
        if cmd is None:
            return False
        if isinstance(cmd, str):
            return "{{text}}" in cmd
        templates = (cmd.get(k) for k in
                     ("linux", "windows", "darwin", "default"))
        return any("{{text}}" in t for t in templates if isinstance(t, str))

    def missing_requires(self, cmd_id: str) -> list[str]:
        """Возвращает невыполненные requires команды (пусто = можно)."""
        if self._status_store is None or not self._status_store.enabled:
            return []
        return self._status_store.ensure(self.requires_for(cmd_id))

    def need_message(self, name: str) -> str:
        """Человекочитаемое сообщение при отсутствии статуса."""
        if self._status_store is not None:
            return self._status_store.need_message(name)
        return f"Нужен статус: {name}"

    def status_snapshot(self) -> dict[str, bool]:
        """Текущие статусы (пусто, если хранилище не подключено)."""
        if self._status_store is None:
            return {}
        return self._status_store.snapshot()
