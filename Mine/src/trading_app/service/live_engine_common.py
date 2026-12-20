"""What the live rule engines (Simple Trader, ST Touch Break, Hull Suite, 3 SuperTrend) share."""
from __future__ import annotations

from typing import Any, Dict, List

import numpy as np


def new_day(date_str: str) -> Dict[str, Any]:
    return {'date': date_str, 'trades': [], 'last_bar': None}


def option_type(t: Dict[str, Any]) -> str:
    """A long setup buys a CALL, a short setup buys a PUT."""
    return 'CE' if t['type'] == 'Long' else 'PE'


def hm(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def num(v, nd=2):
    """``v`` rounded, or None when it is not a finite number."""
    try:
        v = float(v)
        return round(v, nd) if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def taken(day: Dict[str, Any]) -> int:
    """Trades that reached an order (or tried to) — what ``max_trades`` counts (the backtest's per-day fills)."""
    return sum(1 for t in day['trades'] if t['status'] in ('open', 'closed', 'failed'))


def time_exits(day: Dict[str, Any], hhmm: str, cutoff: str) -> List[Dict[str, Any]]:
    """Square off whatever is open once the clock reaches the cutoff minute."""
    if hhmm < cutoff:
        return []
    return [{'event': 'exit', 'trade': t, 'reason': 'Time Exit', 'bar': None, 'index_close': None}
            for t in day['trades'] if t['status'] == 'open']
