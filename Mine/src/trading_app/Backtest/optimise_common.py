"""Small helpers the Find Best Params modules share."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Dict, Iterable


def hhmm(minutes: int) -> str:
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def num(data: Dict[str, Any], key: str, default: float) -> float:
    v = data.get(key)
    return float(v) if v not in (None, '') else default


# A stock traded on its own price, in and out the same day, blocks about a fifth of its value (as the Active trades tab reads it).
STOCK_MARGIN = 0.2


def cap_peak(trades: Iterable[Dict[str, Any]], cost: Callable[[Dict[str, Any]], float]) -> float:
    """The most money in open trades at one moment, `cost(trade)` each: a board's Capital ₹ is this + the row's max drawdown."""
    from trading_app.Backtest.btst_momentum_engine import peak_premium
    ts = list(trades)
    return peak_premium([t['entry_time'] for t in ts], [t['exit_time'] for t in ts], [cost(t) for t in ts])


def option_estimate(symbol: str, price: float, day: str, at_least: int = 0) -> float:
    """What an at-the-money monthly option cost, roughly, when its real price is not known: the CPR Stack Combined popup's own
    estimate (backtest_saved_combined.js): price × 0.00534 × √(days to expiry + 0.5); NIFTY 250, BANKNIFTY / SENSEX 500."""
    fixed = {'NIFTY': 250.0, 'BANKNIFTY': 500.0, 'SENSEX': 500.0}.get(symbol)
    if fixed:
        return fixed
    d = date.fromisoformat(day[:10])
    y, m = d.year, d.month
    while True:
        e = date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)            # the month's last day
        e -= timedelta(days=(e.weekday() - (3 if e < date(2025, 9, 1) else 1)) % 7)     # last Thursday; Tuesday from Sep 2025
        left = (e - d).days
        if left >= at_least:
            return price * 0.00534 * (left + 0.5) ** 0.5
        y, m = y + m // 12, m % 12 + 1
