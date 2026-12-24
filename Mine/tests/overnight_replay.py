"""Overnight Momentum over 5-minute bars of the backtest: a made-up market and clock, no broker, no file."""
from datetime import datetime, time, timedelta, timezone

from trading_app.algo.overnight_momentum import overnight_momentum_algo as ov
from trading_app.Backtest import btst_momentum_engine as bme

IST = timezone(timedelta(hours=5, minutes=30))


def minutes_of(bars):
    """5-minute bars → {minute: (open, high, low, close)}: open, up to the high, down to the low, back to the close."""
    out = {}
    for m, o, h, l, c in (bars if bars is not None else []):
        for i, b in enumerate([(o, max(o, (o + h) / 2), o, (o + h) / 2), ((o + h) / 2, h, (o + h) / 2, h), (h, h, l, l), (l, (l + c) / 2, l, (l + c) / 2), ((l + c) / 2, max(c, (l + c) / 2), min(c, (l + c) / 2), c)]):
            out[int(m) + i] = b
    return out


class Algo(ov.OvernightMomentumAlgo):
    """`days`: {symbol: [DayData]} of the backtest."""

    def __init__(self, days, rows):
        super().__init__('x')
        self.now, self.state, self._rows, self.booked, self.alerts, self.sent = None, {'positions': {}}, rows, [], [], []
        self.days = {s: {d.day: d for d in ds} for s, ds in days.items()}
        self.opt = {}
        for s, ds in days.items():
            for d in ds:
                for side, m in d.marked.items():
                    for day, b in ((d.day, m.today), (d.next_day, m.tomorrow)):
                        if day:
                            self.opt.setdefault(self.tsym(s, d, side), {})[day] = minutes_of(b)

    @staticmethod
    def tsym(s, d, side):
        return f'{s}{d.expiry:%y%m%d}{d.marked[side].strike}{side}'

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
        d = self.days[symbol].get(day)
        if d is None:
            raise ov.NotReady('no such day')
        return {'prev_high': d.prev_high, 'prev_low': d.prev_low, 'avg5': d.avg5, 'vix_avg': d.vix_avg}

    def _five_closes(self, symbol, now):
        m = now.hour * 60 + now.minute
        for s, ds in self.days.items():
            d = ds.get(now.date())
            if d and (symbol == s or symbol == 'INDIAVIX'):
                return {k: v for k, v in (d.vix if symbol == 'INDIAVIX' else d.spot[d.day]).items() if k + 5 <= m}
        return {}

    def _contracts(self, symbol):
        d = self.days[symbol].get(self.now.date())
        if d is None:
            return []
        out = [{'instrument_type': side, 'strike': m.strike, 'expiry': d.expiry, 'tradingsymbol': self.tsym(symbol, d, side), 'instrument_token': self.tsym(symbol, d, side), 'lot_size': 10}
               for side, m in d.marked.items()]
        return out + ([{**out[0], 'expiry': d.day, 'tradingsymbol': 'TODAY'}] if d.is_expiry and out else [])

    def _px(self, tsym, now):
        got = self.opt.get(tsym, {}).get(now.date(), {})
        m = now.hour * 60 + now.minute
        k = max((x for x in got if x <= m), default=None)
        if k is None:
            return None
        o, h, l, c = got[k]
        return c if k < m else [o, h if h > o else l, h if c >= o else l, c][min(3, now.second // 15)]

    def _ltps(self, keys):
        out = {}
        for k in keys:
            t = k.split(':')[1]
            if t in ('NIFTY 50', 'SENSEX'):
                s = 'NIFTY' if t == 'NIFTY 50' else 'SENSEX'
                d = self.days[s].get(self.now.date())
                v = d and next(iter(m.strike for m in d.marked.values()), None)        # only the filter on how far strikes reach
            else:
                v = self._px(t, self.now)
            if v:
                out[k] = v
        return out

    def _quote(self, key):
        p = self._px(key.split(':')[1], self.now)
        lv = [{'price': p, 'quantity': 10 ** 6}] if p else []
        return {'last_price': p, 'depth': {'buy': lv, 'sell': lv}}

    def _opt_minutes(self, symbol, token, day):
        m = self.now.hour * 60 + self.now.minute
        return [{'time': bme.hm(k), 'open': b[0], 'high': b[1], 'low': b[2], 'close': b[3]} for k, b in sorted(self.opt.get(token, {}).get(day, {}).items()) if k < m]


def run(a, days, step=15):
    for day in days:
        for m in range(9 * 60 + 15, 15 * 60 + 30):
            if m > 10 * 60 + 36 and not a.state['positions']:
                break
            for sec in range(3, 60, step):
                a.now = datetime.combine(day, time(m // 60, m % 60, sec), IST)
                a.tick(a.now)
    return a.booked
