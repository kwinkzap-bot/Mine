"""The strike a live option algo buys: the one whose live premium is nearest the setting.

Used by the Simple Trader chassis (``algo/st_bb_rsi/st_bb_rsi_algo.py``). It came from the CPR
Logic live engine, removed 2026-12-10 with its algo.
"""
import math
from typing import Any, Callable, Dict, Optional

LADDER_SPAN_PCT = 4.0      # the live quote ladder reaches this % of the index either side of the money


def ladder_width(spot: float, step: int, floor: int = 13) -> int:
    """Strikes either side of the ATM a live pick may quote: at least `floor` (NIFTY's old ±13),
    else LADDER_SPAN_PCT of the index — ~26 for BANKNIFTY / SENSEX at 100-point steps."""
    try:
        return max(floor, int(math.ceil(float(spot) * LADDER_SPAN_PCT / 100 / float(step))))
    except (TypeError, ValueError, ZeroDivisionError):
        return floor


def pick_strike(quote: Callable[[int], Optional[float]], spot: float, step: int,
                option_type: str, premium: float = 200.0, max_steps: int = 12) -> Optional[Dict[str, Any]]:
    """The strike whose premium is nearest ``premium`` — the rule of
    cpr_option_service.pick_strike, walked live from the money:
    out-of-the-money cheapens the premium, in-the-money raises it, and the
    walk stops once two neighbours bracket the target. ``quote(strike)`` is
    the live premium or None. Returns {'strike', 'premium'} or None."""
    atm = int(round(spot / step) * step)
    seen: Dict[int, float] = {}

    def px(k):
        if k not in seen:
            v = quote(k)
            if v:
                seen[k] = float(v)
        return seen.get(k)

    p0 = px(atm)
    if p0 is None:
        return None
    # Towards cheaper when the ATM premium is over the target: CE strikes up, PE strikes down.
    cheaper = step if option_type == 'CE' else -step
    direction = cheaper if p0 > premium else -cheaper
    k = atm
    for _ in range(max_steps):
        nk = k + direction
        pn = px(nk)
        if pn is None:
            break
        if (pn - premium) * (seen[k] - premium) <= 0:
            k = nk
            break
        k = nk
    best = min(seen, key=lambda s: (abs(seen[s] - premium), abs(s - atm)))
    return {'strike': best, 'premium': seen[best]}
