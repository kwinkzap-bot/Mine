"""🌙 Overnight Momentum: the two strategies the /algo tab trades and /backtest's group of the same name lists.

The pair the user ticked on 2026-12-24 in 🧩 Combined — NIFTY + SENSEX → ⚡ Optimize (All-round #2). Its row, 27 May 2024 to
24 Dec 2026, 1 lot each, after ₹300 slippage a trade: 414 trades, 40.3 % win, net ₹4,81,169, PF 1.75, max drawdown ₹35,246. The
filters the row does not show were recovered by re-running every combination: NIFTY's gives its 109 trades / ₹2,10,681 exactly.
"""
from typing import Any, Dict, List

NAME = '🌙 Overnight Momentum'
_FILTERS = dict(near_day_pct=1.0, avg5_pct=0.5, vix_rise_pct=5.0, book_pct=150.0)
ROWS: List[Dict[str, Any]] = [
    {'id': 'NIFTY', 'n': 1, 'symbol': 'NIFTY', 'params': dict(
        symbol='NIFTY', premium_min=50.0, premium_max=75.0, mark_at='09:20', rise_pct=50.0, sl_pct=50.0, buy_until='10:30', sell_at='09:20',
        side='both', expiry_day='skip', **_FILTERS),
     'bt': {'trades': 109, 'win': 50.5, 'net': 210681, 'dd': 18029}},
    {'id': 'SENSEX', 'n': 2, 'symbol': 'SENSEX', 'params': dict(
        symbol='SENSEX', premium_min=165.0, premium_max=245.0, mark_at='09:20', rise_pct=20.0, sl_pct=50.0, buy_until='10:30', sell_at='11:15',
        side='both', expiry_day='next', **_FILTERS),
     'bt': {'trades': 305, 'win': 36.7, 'net': 270488, 'dd': 29606}},
]
SINCE = '2024-05-27'          # the pair's first day: SENSEX has no option prices before it
