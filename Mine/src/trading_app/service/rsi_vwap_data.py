"""Data for the 📊 RSI VWAP Logic backtest (Backtest/rsi_vwap_engine.py).

A session needs four option contract-days — the traded CE (100 below the 09:15 candle's close) and PE (100 above),
today and the session before (indicator warm-up) — from the OI Momentum loader's fetcher (Breeze 1-minute bars with
volume, disk cache first, Kite / Fyers for a weekly still listed), and NIFTY's own minutes from the local store.
The strikes are `oi_momentum_data.plan_day`'s `trade` pair, which is exactly this rule. Days fully on disk first,
then the cold ones newest first within `request_budget()` (300 Breeze requests in market hours, 2,500 after).
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from trading_app.Backtest.rsi_vwap_engine import DayData
from trading_app.service import oi_momentum_data as omd


def load(start: date, end: date, budget: Optional[int] = None, cache_only: bool = False,
         progress: Optional[Callable[[int, int], None]] = None) -> Tuple[List[DayData], Dict[str, Any]]:
    if not cache_only:
        omd._top_up('NIFTY', end)
    idx = omd._store_minutes('NIFTY', start - timedelta(days=10), end + timedelta(days=21))
    trading_days = sorted(date.fromisoformat(d) for d in idx)
    sessions = [d for d in trading_days if start <= d <= end]
    info: Dict[str, Any] = {'sessions': len(sessions), 'loaded': 0, 'missing_data': 0, 'no_index': 0,
                            'running': 0, 'requests': 0, 'budget': 0, 'missing_days': []}
    fetch = omd._Fetcher('NIFTY', omd.request_budget() if budget is None else budget, cache_only)
    info['budget'] = fetch.budget
    plans = []
    for d in sessions:
        b = (idx.get(d.isoformat()) or {}).get('09:19')
        if b is None:
            info['no_index'] += 1
            continue
        plan = omd.plan_day(d, b['close'], trading_days)
        if plan is None:
            info['missing_data'] += 1
            continue
        if plan['expiry'] >= date.today() and cache_only:
            info['running'] += 1
            continue
        pos = trading_days.index(d)
        plan.update(day=d, prev_day=trading_days[pos - 1] if pos > 0 else None, close=b['close'])
        plans.append(plan)

    def need(plan):
        out = [(s, plan['trade'][s], plan['day']) for s in ('CE', 'PE')]
        if plan['prev_day']:
            out += [(s, plan['trade'][s], plan['prev_day']) for s in ('CE', 'PE')]
        return out

    warm, cold = [], []
    for plan in plans:
        (warm if all(fetch.is_cached(plan['expiry'], k, s, d) for s, k, d in need(plan)) else cold).append(plan)
    cold.sort(key=lambda p: p['day'], reverse=True)
    ordered = warm + cold
    days: List[DayData] = []
    lock = threading.Lock()
    done = [0]

    def build(plan) -> Optional[DayData]:
        opt, prev = {}, {}
        for s, k, d in need(plan):
            got = fetch.get(plan['expiry'], k, s, d)
            if d == plan['day']:
                if not got:
                    return None
                opt[s] = got
            else:
                prev[s] = got or []
        ds = plan['day'].isoformat()
        pd_ = plan['prev_day'].isoformat() if plan['prev_day'] else ''
        return DayData(day=ds, expiry=plan['expiry'].isoformat(), close_0920=float(plan['close']),
                       strikes=dict(plan['trade']), index=idx.get(ds) or {}, index_prev=idx.get(pd_) or {},
                       opt=opt, opt_prev=prev)

    def job(plan):
        dd = build(plan)
        with lock:
            done[0] += 1
            if dd is None:
                info['missing_data'] += 1
                info['missing_days'].append(plan['day'].isoformat())
            else:
                days.append(dd)
            if progress:
                progress(done[0], len(ordered))

    with ThreadPoolExecutor(max_workers=omd._WORKERS) as pool:
        list(pool.map(job, ordered))
    days.sort(key=lambda d: d.day)
    info['loaded'] = len(days)
    info['requests'] = fetch.spent
    info['missing_days'] = sorted(info['missing_days'])[-20:]
    info['cache_only'] = fetch.adapter is None
    return days, info
