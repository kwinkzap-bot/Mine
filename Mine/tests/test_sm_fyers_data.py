"""Swing Momentum's daily closes come from Fyers (service/sm_fyers_data.py).

A fake adapter only: nothing here reaches a real broker. The candle store is
pointed at a scratch directory.
"""
from datetime import date, datetime

import pandas as pd
import pytest

from trading_app.filters import candle_store
from trading_app.service import sm_fyers_data as sfd


@pytest.fixture(autouse=True)
def _scratch_store(tmp_path, monkeypatch):
    monkeypatch.setattr(candle_store, 'DATA_DIR', str(tmp_path))
    candle_store._mem.clear()
    yield
    candle_store._mem.clear()


def _bars(start, end, px):
    days = pd.bdate_range(start, end)
    return [{'date': d + pd.Timedelta(hours=5, minutes=30), 'open': px, 'high': px,
             'low': px, 'close': px, 'volume': 1} for d in days]


class FakeFyers:
    """history: {token: [bars]}; quotes: {fyers symbol: quote}."""
    def __init__(self, history, quotes=None):
        self.history, self.quotes, self.asked = history, quotes or {}, []

    def historical_data(self, token, frm, to, interval):
        self.asked.append(token)
        lo, hi = pd.Timestamp(frm), pd.Timestamp(to) + pd.Timedelta(days=1)
        return [b for b in self.history.get(token, []) if lo <= b['date'] < hi]

    def quote(self, symbols):
        return {s: self.quotes[s] for s in symbols if s in self.quotes}


def test_closes_are_keyed_by_symbol_on_session_dates():
    f = FakeFyers({'NSE:AAA-EQ': _bars('2026-06-01', '2026-11-30', 100.0)})
    df = sfd.daily_closes(['AAA'], date(2026, 6, 1), date(2026, 11, 30), fyers=f)
    assert list(df.columns) == ['AAA']
    assert df.index[0] == pd.Timestamp('2026-06-01')          # 05:30 stamp normalised
    assert df.index[-1] == pd.Timestamp('2026-11-30')


def test_a_stock_moved_to_be_is_continued_on_its_be_history():
    f = FakeFyers({'NSE:STLTECH-EQ': _bars('2026-06-01', '2026-11-13', 700.0),
                   'NSE:STLTECH-BE': _bars('2026-11-16', '2026-11-30', 633.5)})
    col = sfd.daily_closes(['STLTECH'], date(2026, 6, 1), date(2026, 11, 30), fyers=f)['STLTECH']
    assert col[pd.Timestamp('2026-11-13')] == 700.0
    assert col.iloc[-1] == 633.5 and col.index[-1] == pd.Timestamp('2026-11-30')


def test_an_eq_stock_never_asks_for_be():
    f = FakeFyers({'NSE:AAA-EQ': _bars('2026-06-01', '2026-11-30', 100.0)})
    sfd.daily_closes(['AAA'], date(2026, 6, 1), date(2026, 11, 30), fyers=f)
    assert 'NSE:AAA-BE' not in f.asked


def test_live_adds_today_from_the_quote_on_its_session_date():
    f = FakeFyers({'NSE:AAA-EQ': _bars('2026-06-01', '2026-11-30', 100.0)},
                  {'NSE:AAA-EQ': {'last_price': 111.0, 'ohlc': {'close': 100.0},
                                  'timestamp': datetime.now(), 'trade_date': '2026-12-01'}})
    col = sfd.daily_closes(['AAA'], date(2026, 6, 1), date(2026, 12, 1), fyers=f, live=True)['AAA']
    assert col.index[-1] == pd.Timestamp('2026-12-01') and col.iloc[-1] == 111.0
    assert col[pd.Timestamp('2026-11-30')] == 100.0


def test_a_weekend_read_adds_no_session():
    # Sunday 2026-11-29: the quote is Friday's (trade_date 11-27), already in history.
    f = FakeFyers({'NSE:AAA-EQ': _bars('2026-06-01', '2026-11-27', 100.0)},
                  {'NSE:AAA-EQ': {'last_price': 100.0, 'ohlc': {'close': 99.0},
                                  'timestamp': datetime.now(), 'trade_date': '2026-11-27'}})
    col = sfd.daily_closes(['AAA'], date(2026, 6, 1), date(2026, 11, 29), fyers=f, live=True)['AAA']
    assert col.index[-1] == pd.Timestamp('2026-11-27')


def test_no_fyers_is_an_error_not_another_source(monkeypatch):
    from trading_app.service import provider_logic
    monkeypatch.setattr(provider_logic, 'get_fyers_adapter', lambda *a, **k: None)
    with pytest.raises(RuntimeError, match='Fyers'):
        sfd.daily_closes(['AAA'], date(2026, 6, 1), date(2026, 11, 30))
