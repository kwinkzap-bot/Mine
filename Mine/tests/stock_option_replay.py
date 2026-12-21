"""Drives the Stock Option thread minute by minute over stored or made-up candles, with a fake clock, feed and broker.
Nothing here can reach a real one. Used by test_stock_option_algo.py (and by hand over the Fyers store)."""
from datetime import date, datetime, timedelta

import pandas as pd

from trading_app.algo.stock_option import stock_option_algo as so
from trading_app.service import cpr_stack_live_engine as eng


class Algo(so.StockOptionAlgo):
    """`minutes` = {symbol: frame of 1-minute bars}; an option is worth 100 ± half the stock's move from 0."""

    def __init__(self, minutes, rows, step=10.0, lot=100, expiries=None):
        super().__init__('T')
        rows = [{'set': '1', 'set_name': 'HR', **r} for r in rows]
        self.m, self._rows, self.step, self.lot = minutes, rows, step, lot
        self.now = None
        self.expiries = expiries or [date(2026, 1, 27) + timedelta(days=28 * k) for k in range(40)]
        self.state = {'positions': {}}
        self.alerts = []

    rows = lambda self: self._rows
    _clock = lambda self: self.now
    _wait = lambda self, s: None
    _send_alert = lambda self, c, t, s: self.alerts.append((c, t, s))

    def _failed(self, what, e):
        raise e                                            # the thread carries on past a failure; a test must not

    def px(self, symbol):
        symbol = {'NIFTY 50': 'NIFTY', 'NIFTY BANK': 'BANKNIFTY'}.get(symbol, symbol)
        m = self.m[symbol]
        i = m.index.searchsorted(pd.Timestamp(self.now.replace(tzinfo=None)), side='right') - 1
        return float(m['close'].iloc[max(i - 1, 0)])

    def _load_base(self, symbol, day):
        m = self.m[symbol]
        at = pd.Timestamp(day)
        return m[(m.index < at) & (m.index >= at - pd.Timedelta(days=eng.WARMUP_DAYS))]

    def _minutes_today(self, symbol, day):
        m = self.m[symbol]
        return m[(m.index >= pd.Timestamp(day)) & (m.index < pd.Timestamp(self.now.replace(tzinfo=None)))]

    def _contracts(self, symbol):
        base = round(self.px(symbol) / self.step) * self.step
        return [{'tradingsymbol': f'{symbol}|{e.isoformat()}|{base + k * self.step:g}|{r}', 'strike': base + k * self.step, 'expiry': e,
                 'instrument_type': r, 'lot_size': self.lot} for e in self.expiries if e >= self.now.date() for k in range(-3, 4) for r in ('CE', 'PE')]

    def opt(self, tsym):
        symbol, _e, strike, right = tsym.split('|')
        return round(max(1.0, 100 + (0.5 if right == 'CE' else -0.5) * (self.px(symbol) - float(strike))), 2)

    def _ltps(self, keys):
        return {k: self.opt(k.split(':', 1)[1]) if '|' in k else self.px(k.split(':', 1)[1]) for k in keys}

    def _quote(self, key):
        p = self.opt(key.split(':', 1)[1])
        return {'last_price': p, 'depth': {'buy': [{'price': p, 'quantity': 10 ** 6}], 'sell': [{'price': p, 'quantity': 10 ** 6}]}}


def replay(algo, days, hook=None):
    """Every minute of `days`, three seconds in (and the 15:28 look)."""
    for d in days:
        algo.now = datetime(d.year, d.month, d.day, 9, 0, tzinfo=so._IST)
        for _ in range(500):
            algo._prep_failed.clear()
            if algo.tick(algo.now) != 0.1:
                break
        if not algo.state['positions'] and not any(w is None for w in algo._why.values()):
            continue
        for k in range(375):
            algo.now = datetime(d.year, d.month, d.day, 9, 15, 6, tzinfo=so._IST) + timedelta(minutes=k)
            algo._read_at.clear()
            if hook:
                hook(algo)
            algo.tick(algo.now)
    return so.load_history()
