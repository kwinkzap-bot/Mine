"""Option pricing with no Breeze session reads the disk cache, and a cache miss leaves the
trade unpriced instead of letting the strike walk move to another strike."""
from datetime import date, datetime, timedelta

import pytest

from trading_app.service import cpr_option_service as cos
from trading_app.service import icici_data_service as ids
from trading_app.service import provider_logic


def _bars(px):
    return [{'time': f'{h:02d}:{m:02d}', 'open': px, 'high': px, 'low': px, 'close': px}
            for h in range(9, 16) for m in range(60) if (9, 15) <= (h, m) <= (15, 29)]


@pytest.fixture
def no_breeze(monkeypatch):
    monkeypatch.setattr(provider_logic, 'get_icici_adapter', lambda *a, **k: None)
    monkeypatch.setattr(ids, 'option_cache_available', lambda: True)
    store = {}
    monkeypatch.setattr(ids, 'cached_option_minutes',
                        lambda root, expiry, strike, ot, day: store.get((int(strike), ot)))
    return store


def _raw(day, px):
    """The bars as the cache stores them: Breeze's, stamped with a datetime."""
    return [{'date': datetime(day.year, day.month, day.day, 9, 15) + timedelta(minutes=k),
             'open': px, 'high': px, 'low': px, 'close': px, 'volume': 1} for k in range(375)]


def test_no_session_reads_the_cache_and_a_miss_raises(no_breeze):
    day = date.today() - timedelta(days=31)
    no_breeze[(24000, 'CE')] = _raw(day, 250.0)
    fetch = cos._option_minutes_fetcher('NIFTY')
    assert getattr(fetch, 'cache_only', False)
    expiry = (date.today() - timedelta(days=30)).isoformat()
    con = {'expiry': expiry, 'strike': 24000, 'option_type': 'CE'}
    bars = fetch(con, day)
    assert len(bars) == 375 and bars[0]['time'] == '09:15' and bars[0]['close'] == 250.0
    with pytest.raises(cos.OptionCacheMiss):
        fetch(dict(con, strike=24100), day)


def test_a_cache_miss_is_not_skipped_by_the_strike_walk():
    def fetch(con, day):
        if con['strike'] == 24000:
            return _bars(300.0)
        raise cos.OptionCacheMiss('not cached')
    con = {'expiry': '2026-07-09', 'strike': 24000, 'option_type': 'CE'}
    with pytest.raises(cos.OptionCacheMiss):
        cos.pick_strike('NIFTY', con, date(2026, 7, 8), '10:00', 250.0, fetch)
    # an ordinary failure is still just a dead strike
    def flaky(con, day):
        if con['strike'] == 24000:
            return _bars(300.0)
        raise RuntimeError('Breeze hiccup')
    picked, _, _ = cos.pick_strike('NIFTY', con, date(2026, 7, 8), '10:00', 250.0, flaky)
    assert picked['strike'] == 24000


def test_threads_on_one_contract_session_share_one_request(monkeypatch):
    """Two legs on the same strike and day used to ask Breeze twice (neither had cached it yet)."""
    import threading
    import time as _t
    asked, empty = [], [True]

    class Breeze:
        def historical_option_minutes(self, root, expiry, strike, ot, day, exchange_code='NFO'):
            asked.append(strike)
            _t.sleep(0.05)
            return []

        def last_history_was_empty(self):
            return empty[0]

    import trading_app.service.provider_logic as pl
    monkeypatch.setattr(pl, 'get_icici_adapter', lambda *a, **k: Breeze())
    con = {'strike': 24000, 'option_type': 'CE', 'expiry': '2024-06-27'}
    day = date(2024, 6, 25)

    def ask(c):
        ts = [threading.Thread(target=lambda: cos._option_minutes_fetcher('NIFTY')(c, day)) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    ask(con)
    assert asked == [24000]                                  # "Breeze has nothing" is an answer: shared
    empty[0] = False
    ask(dict(con, strike=24100))
    assert asked.count(24100) == 4                           # a failed request is not: each leg asks again
    assert not cos._shared_locks


# ── Current-month contracts: Zerodha / Fyers, never Breeze (2026-12-18) ─────────────────────────

class _Breeze:
    """An ICICI adapter that records every request it is asked for."""
    def __init__(self):
        self.asked = []

    def historical_option_minutes(self, *a, **k):
        self.asked.append(a)
        return []


def test_a_listed_contract_goes_to_kite_then_fyers_and_never_to_breeze(monkeypatch):
    breeze = _Breeze()
    monkeypatch.setattr(provider_logic, 'get_icici_adapter', lambda *a, **k: breeze)
    day = date.today()
    monkeypatch.setattr(cos, '_kite_option_minutes', lambda s, c, d, x: [])
    monkeypatch.setattr(cos, '_fyers_option_minutes', lambda s, c, d, x: _bars(3.69))
    con = {'expiry': (day + timedelta(days=10)).isoformat(), 'strike': 167.5, 'option_type': 'PE'}
    bars = cos._option_minutes_fetcher('MOTHERSON')(con, day)
    assert bars and bars[0]['close'] == 3.69 and breeze.asked == []
    monkeypatch.setattr(cos, '_kite_option_minutes', lambda s, c, d, x: _bars(4.0))
    assert cos._option_minutes_fetcher('MOTHERSON')(con, day - timedelta(days=1))[0]['close'] == 4.0
    # an expired one is still Breeze's
    old = {'expiry': (day - timedelta(days=3)).isoformat(), 'strike': 167.5, 'option_type': 'PE'}
    cos._option_minutes_fetcher('MOTHERSON')(old, day - timedelta(days=5))
    assert len(breeze.asked) == 1


def test_a_half_step_strike_is_kept_whole(monkeypatch):
    monkeypatch.setattr(cos, 'strike_step', lambda s: 2.5 if s == 'MOTHERSON' else 50)
    day = date(2026, 12, 18)
    cal = [day - timedelta(days=k) for k in range(5)]
    monkeypatch.setattr(cos, '_live_expiry', lambda s, d: date(2026, 12, 29))
    assert cos.contract('MOTHERSON', day, 'SELL', 167.6, cal)['strike'] == 167.5      # was int() → 167, not listed
    assert cos.contract('MOTHERSON', day, 'SELL', 169.0, cal)['strike'] == 170
    assert isinstance(cos.contract('NIFTY', day, 'BUY', 25012.0, cal)['strike'], int)
