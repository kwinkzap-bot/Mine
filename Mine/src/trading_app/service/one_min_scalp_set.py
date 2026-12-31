"""⚡ 1-Min Scalping (Option Selling): the two strategies the /algo → Selling tab trades.

The pair the user had ticked on 2026-12-26 in 🧩 Combined — 1-Min Scalping, NIFTY + SENSEX (Best score #5: NIFTY #61, SENSEX #55; 27 May
2024 to 26 Dec 2026, 1 lot, no slippage, out 15:28: 737 + 910 trades, ₹7,13,786, max drawdown ₹40,545). The settings were read off the same
search run again: every figure shown was equal.

One difference, `square_off`: 15:24, not 15:28. Live orders are MIS, which Zerodha closes itself from about 15:25. `bt` = at 15:24.
"""
from typing import Any, Dict, List

NAME = '⚡ 1-Min Scalping'
SINCE = '2024-05-27'
_BOTH = dict(action='sell', sma_len=200, rsi_len=14, rsi_hi=60.0, rsi_lo=40.0, adx_len=14, adx_min=15.0, side='both', trigger='cross', itm_pts=100,
             expiry_rule='video', sl_pct=20.0, trail_pct=20.0, max_loss_pts=0.0, vix_mins=0, entry_from='09:30', entry_until='14:45', square_off='15:24',
             slippage_pct=0.0)
ROWS: List[Dict[str, Any]] = [
    {'id': 'NIFTY', 'n': 1, 'symbol': 'NIFTY',
     'params': dict(symbol='NIFTY', **_BOTH, target_pct=0.0, lock_pct=15.0, min_gap_pct=0.05, min_range=0.5, cooldown=0),
     'bt': {'trades': 731, 'net': 299064, 'pf': 1.41, 'dd': 28892}},
    {'id': 'SENSEX', 'n': 2, 'symbol': 'SENSEX',
     'params': dict(symbol='SENSEX', **_BOTH, target_pct=60.0, lock_pct=20.0, min_gap_pct=0.0, min_range=0.0, cooldown=15),
     'bt': {'trades': 901, 'net': 364142, 'pf': 1.36, 'dd': 40712}},
]
