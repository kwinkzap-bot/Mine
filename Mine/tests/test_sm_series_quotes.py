"""Swing Momentum prices a holding on whichever NSE series (EQ / BE) still trades.

STLTECH moved to BE in Nov 2026: Fyers called 'NSE:STLTECH-EQ' invalid, the
adapter served its 13 Nov cached 711.40, and the card disagreed with Zerodha's
live STLTECH-BE 633.5.
"""
from datetime import datetime, timedelta

from trading_app.app.routes import api


class _Provider:
    def __init__(self, quotes):
        self.quotes, self.asked = quotes, []

    def quote(self, symbols):
        self.asked.append(list(symbols))
        return {s: self.quotes[s] for s in symbols if s in self.quotes}


def _q(lp, close, ts):
    return {'last_price': lp, 'ohlc': {'close': close}, 'timestamp': ts}


def _wire(monkeypatch, quotes):
    p = _Provider(quotes)
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda *a, **kw: p)
    return p


def test_a_stock_moved_to_be_is_priced_on_be_not_the_stale_eq_cache(monkeypatch):
    now = datetime.now()
    p = _wire(monkeypatch, {
        # stale disk-cache EQ quote, as persistent_quotes.json carries it (a string stamp)
        'NSE:STLTECH-EQ': _q(711.4, 704.45, '2026-11-13 08:35:14.704988'),
        'NSE:STLTECH-BE': _q(633.5, 643.0, now),
        'NSE:CUPID-EQ': _q(426.75, 419.95, now),
    })
    got = api._sm_fyers_quotes(['STLTECH', 'CUPID'])
    assert {s: (v['ltp'], v['prev_close']) for s, v in got.items()} == {
        'STLTECH': (633.5, 643.0), 'CUPID': (426.75, 419.95)}
    assert sorted(p.asked[0]) == sorted(['NSE:STLTECH-EQ', 'NSE:STLTECH-BE',
                                         'NSE:CUPID-EQ', 'NSE:CUPID-BE'])
    assert api._sm_current_prices(['STLTECH', 'CUPID']) == {'STLTECH': 633.5, 'CUPID': 426.75}


def test_a_stock_back_on_eq_drops_its_old_be_quote(monkeypatch):
    now = datetime.now()
    _wire(monkeypatch, {
        'NSE:X-BE': _q(90.0, 88.0, now - timedelta(days=20)),
        'NSE:X-EQ': _q(101.0, 100.0, now),
    })
    assert api._sm_fyers_quotes(['X'])['X']['ltp'] == 101.0


def test_no_quote_in_either_series_is_left_out(monkeypatch):
    _wire(monkeypatch, {'NSE:Y-EQ': _q(0, 0, datetime.now())})
    assert api._sm_fyers_quotes(['Y']) == {}
