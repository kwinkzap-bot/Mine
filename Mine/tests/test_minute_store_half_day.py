"""A day the store read while it was still trading is read again once it is over (2026-12-17)."""
from datetime import datetime

import pandas as pd
import pytest

from trading_app.Backtest import minute_candle_store as ms


class Clock(datetime):
    at = None

    @classmethod
    def now(cls, tz=None):
        return cls.at


class Feed:
    def __init__(self):
        self.asked, self.down = [], False

    def historical_data(self, instrument_token, from_date, to_date, interval, use_cache=False):
        self.asked.append((from_date, to_date))
        if self.down:
            raise OSError('no network')
        idx = [t for d in pd.bdate_range(from_date, to_date) for t in pd.date_range(d + pd.Timedelta(hours=9, minutes=15), periods=375, freq='min')
               if t < pd.Timestamp(Clock.at)]
        return [{'date': t, 'open': 1.0, 'high': 1.0, 'low': 1.0, 'close': 1.0, 'volume': 1} for t in idx]


@pytest.fixture()
def feed(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(ms, '_mem', {})
    monkeypatch.setattr(ms, 'datetime', Clock)
    return Feed()


def _read(feed, at, end):
    Clock.at = datetime(*at)
    return ms.get_minute_history(feed, 1, 'XYZ', '2026-12-14', end, provider_tag='fyers', retain=False)


def test_a_day_read_at_noon_is_read_again_the_next_morning(feed):
    assert str(_read(feed, (2026, 12, 16, 12, 0), '2026-12-16').index[-1]) == '2026-12-16 11:59:00'
    m = _read(feed, (2026, 12, 17, 8, 45), '2026-12-16')
    assert str(m.index[-1]) == '2026-12-16 15:29:00' and len(m) == 3 * 375
    n = len(feed.asked)
    _read(feed, (2026, 12, 17, 8, 50), '2026-12-16')
    assert len(feed.asked) == n                                   # whole now: not asked for again


def test_a_day_read_after_the_close_is_not_asked_for_again(feed):
    _read(feed, (2026, 12, 16, 16, 0), '2026-12-16')
    _read(feed, (2026, 12, 17, 8, 45), '2026-12-16')
    assert len(feed.asked) == 1


def test_a_failed_read_leaves_the_half_day_to_be_read_next_time(feed):
    _read(feed, (2026, 12, 16, 12, 0), '2026-12-16')
    feed.down = True
    assert str(_read(feed, (2026, 12, 17, 8, 45), '2026-12-16').index[-1]) == '2026-12-16 11:59:00'
    feed.down = False
    assert str(_read(feed, (2026, 12, 17, 8, 46), '2026-12-16').index[-1]) == '2026-12-16 15:29:00'


def test_an_older_range_never_asks_for_the_half_day(feed):
    _read(feed, (2026, 12, 16, 12, 0), '2026-12-16')
    _read(feed, (2026, 12, 17, 8, 45), '2026-12-15')
    assert len(feed.asked) == 1


def test_the_stock_option_algo_refuses_a_half_day(monkeypatch):
    from datetime import date
    from trading_app.algo.stock_option import stock_option_algo as so
    from trading_app.app.routes import api
    a = so.StockOptionAlgo.__new__(so.StockOptionAlgo)
    end = {'n': 165}
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda: object())
    monkeypatch.setattr(api, '_sp_instrument_token', lambda f, s: 1)
    monkeypatch.setattr(api, '_sbr_load_minutes', lambda *k: (pd.DataFrame(
        {c: 1.0 for c in ('open', 'high', 'low', 'close', 'volume')}, index=pd.date_range('2026-12-16 09:15', periods=end['n'], freq='min')), 0))
    with pytest.raises(RuntimeError, match='stop at 11:59'):
        a._load_base('XYZ', date(2026, 12, 17))
    end['n'] = 360
    assert len(a._load_base('XYZ', date(2026, 12, 17))) == 360
