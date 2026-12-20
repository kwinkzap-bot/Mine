"""Small helpers the algo threads share."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

_IST = timezone(timedelta(hours=5, minutes=30))


def ist_now() -> datetime:
    return datetime.now(_IST)


def user_var(username, name, default=''):
    from trading_app.app.utils.user_env import UserEnvManager
    v = UserEnvManager.get_user_var(username, name, default)
    return default if v in (None, '') else str(v).strip()


def truthy(v) -> bool:
    return str(v).strip().lower() in ('true', '1', 'yes', 'on')
