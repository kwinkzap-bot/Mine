"""1-Min Scalping live over the backtest's own days: a made-up clock and book, no broker, no file.

As a script it replays the saved real prices of some days and lists where the thread and the backtest part:
    PYTHONPATH=src:tests ../.venv/bin/python tests/one_min_scalp_replay.py NIFTY 2026-10-01 2026-10-31
"""
import sys
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from trading_app.algo.one_min_scalp import one_min_scalp_algo as sc
from trading_app.Backtest import one_min_scalp_engine as ose

IST = timezone(timedelta(hours=5, minutes=30))


class Algo(sc.OneMinScalpAlgo):
    """`df`: the index's minutes, `days`: the backtest's Days ({date: Day}), `read(contract, day)`: its option bars."""

    def __init__(self, df, days, read, rows, seed=None):
        super().__init__('x')
        self.now, self.state, self._rows, self.booked, self.alerts = None, {'positions': {}}, rows, [], []
        self.df, self.days, self.read, self.seed = df, days, read, seed
        self.cons = {}

    def rows(self):
        return self._rows

    def _clock(self):
        return self.now

    def _save_state(self):
        pass

    def _add_history(self, row):
        self.booked.append(row)

    def _send_alert(self, category, title, summary):
        self.alerts.append((category, title, summary))

    def _wait(self, secs):
        self.now += timedelta(seconds=secs)

    def _before(self, symbol, day):
        at = pd.Timestamp(day)
        return self.df[(self.df.index < at) & (self.df.index >= at - pd.Timedelta(days=sc._SEED_DAYS))][['open', 'high', 'low', 'close']]

    def _day(self, symbol, p, k, today):
        """The thread's own reading; `seed` False takes the backtest's lines (made-up days have no minutes behind them)."""
        return self.days[today] if self.seed is False else super()._day(symbol, p, k, today)

    def _minutes_today(self, symbol, day):
        a = pd.Timestamp(self.now.replace(tzinfo=None)).floor('min')
        t = self.df[(self.df.index >= pd.Timestamp(day)) & (self.df.index < a)]
        return [{'date': i.to_pydatetime(), 'open': o, 'high': h, 'low': l, 'close': c} for i, o, h, l, c in zip(t.index, t.open, t.high, t.low, t.close)]

    def _expiries(self, symbol, day, contracts):
        return self.days[day].expiry

    def _contracts(self, symbol):
        """Every strike near the money on both expiries."""
        d = self.days[self.now.date()]
        step = ose.INDEX[symbol]['step']
        mid = int(np.nanmedian(d.close) // step * step)
        out = []
        for side, exp in d.expiry.items():
            for k in range(mid - 40 * step, mid + 40 * step, step):
                t = f'{symbol}{exp:%y%m%d}{k}{side}'
                self.cons[t] = (exp, k, side) if symbol == 'NIFTY' else (exp, k, side, symbol)
                out.append({'instrument_type': side, 'strike': k, 'expiry': exp, 'tradingsymbol': t, 'instrument_token': t, 'lot_size': 10})
        return out

    def _bars(self, tsym):
        return self.read(self.cons[tsym], self.now.date())

    def _px(self, tsym):
        b, m = self._bars(tsym), sc._minute(self.now)
        if b is None:
            return None
        if np.isnan(b[0, m]):
            back = np.flatnonzero(~np.isnan(b[3, :m]))
            return float(b[3, back[-1]]) if len(back) else None
        o, h, l, c = (float(x) for x in b[:, m])
        s = self.now.second
        return o if s < 12 else c if s >= 50 else h if (s < 30) == (c < o) else l

    def _ltps(self, keys):
        out = {}
        for key in keys:
            t = key.split(':')[1]
            v = self._px(t) if t in self.cons else None
            if v:
                out[key] = v
        return out

    def _quote(self, key):
        p = self._px(key.split(':')[1])
        lv = [{'price': p, 'quantity': 10 ** 6}] if p else []
        return {'last_price': p, 'depth': {'buy': lv, 'sell': lv}}

    def _opt_minutes(self, symbol, token, day):
        b = self._bars(token)
        return [{'time': sc._hhmm(i), 'open': b[0, i], 'high': b[1, i], 'low': b[2, i], 'close': b[3, i]}
                for i in range(sc._minute(self.now)) if not np.isnan(b[0, i])]


def run(a, days, secs=(2, 14, 32, 52)):
    for day in days:
        for m in range(9 * 60 + 28, 15 * 60 + 27):
            for s in secs:
                a.now = datetime(day.year, day.month, day.day, m // 60, m % 60, s, tzinfo=IST)
                a.tick(a.now)
    return a.booked


def compare(symbol, start, end):
    from trading_app.Backtest.index_contrib_engine import read_store
    from trading_app.service import one_min_scalp_data as osd
    row = next(r for r in sc.ROWS if r['symbol'] == symbol)
    df = read_store(symbol, (start - timedelta(days=60)).isoformat(), end.isoformat())
    days = osd.load(start, end, row['params'], cache_only=True)
    read = osd.Reader(0, True)
    sc.settings, sc.accounts = lambda u: dict(sc.DEFAULTS), lambda u: []
    import trading_app.app.utils.event_blackout as eb
    eb.blocked = lambda *x: None
    same = total = 0
    odd, bt_pts, my_pts = [], 0.0, 0.0
    for d in days:
        try:
            want = ose.run_day(d, row['params'], read)[0]
            a = Algo(df, {d.day: d}, read, [row])
            run(a, [d.day])
        except ose.NotRead:
            continue
        w = [(t['entry_time'][11:16], t['option_type'], t['strike'], t['exit_reason'], t['exit_time'][11:16]) for t in want]
        g = [(t['entry_time'][11:16], t['option_type'], t['strike'], t['result'], sc._hhmm(0) if 'x' in t else t['exit_time'][11:16]) for t in a.booked]
        bt_pts += sum(t['pnl'] for t in want)
        my_pts += sum(t['pnl'] / 10 for t in a.booked)
        total += len(w)
        same += len({x[:4] for x in w} & {x[:4] for x in g})
        if [x[:4] for x in w] != [x[:4] for x in g]:
            odd.append((d.day.isoformat(), w, g, [x for x in a.alerts if 'failed' in x[0]][:3]))
    print(symbol, 'days', len(days), 'backtest trades', total, 'same entry, option and reason', same, 'points', round(bt_pts), round(my_pts))
    return odd


if __name__ == '__main__':
    for o in compare(sys.argv[1], date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3]))[:6]:
        print(*o, sep='\n   ')
