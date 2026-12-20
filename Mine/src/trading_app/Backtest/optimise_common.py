"""Small helpers the Find Best Params modules share."""
from __future__ import annotations

from typing import Any, Dict


def hhmm(minutes: int) -> str:
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def num(data: Dict[str, Any], key: str, default: float) -> float:
    v = data.get(key)
    return float(v) if v not in (None, '') else default
