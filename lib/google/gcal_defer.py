"""Откладывание мутаций календаря при сетевом сбое.

Сетевая ошибка (timeout/connection/5xx/429) не должна терять событие или
ронять команду: мутация пишется в outbox, а вызывающему возвращается
«успех» (insert — заранее выделенный client_id). Auth-ошибки (401/403)
НЕ откладываются — их лечит reauth.py, повтор без токена ничего не даст.
"""

# TOOLTIP: Откладывание мутаций календаря при сетевом сбое: сетевые ошибки в outbox, auth — наружу

from typing import Any, Optional

from lib.core.errors import is_auth_error, swallowed
from lib.google import gcal_outbox


def is_network_error(exc: BaseException) -> bool:
    """Сетевой сбой или серверная ошибка Google (не auth, не 4xx)."""
    if is_auth_error(exc):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


def defer(where: str, exc: BaseException, op: str, body: dict,
          default: Any, *, event_id: Optional[str] = None,
          client_id: Optional[str] = None,
          path: Any = None) -> Any:
    """Пишет мутацию в outbox; возвращает default или client_id для insert.

    Вызывается ТОЛЬКО внутри except. Если записать не вышло — честно
    возвращаем default и логируем, чтобы сбой не прошёл незамеченным.
    """
    if not is_network_error(exc):
        return swallowed(where, exc, default)
    kwargs: dict = {"event_id": event_id, "client_id": client_id}
    if path is not None:
        kwargs["path"] = path
    try:
        gcal_outbox.append(op, body, **kwargs)
        swallowed(where + ".deferred", exc, None)
    except Exception as e:
        return swallowed(where + ".outbox_failed", e, default)
    if op == "insert" and client_id:
        return client_id
    return default
