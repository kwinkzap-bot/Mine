"""The 🧩 Combined — CPR Stack popup's own list: a copy of 🔖 Saved made once."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402
from trading_app.service import combined_strategies as cst  # noqa: E402
from trading_app.service import saved_strategies as ss  # noqa: E402

URL = '/api/backtest/combined-list'


def row(key, strategy='cpr_stack'):
    return {'key': key, 'strategy': strategy, 'saved_at': '2026-12-16T04:00:00.000Z', 'params': {'timeframe': '5minute'}}


def keys(answer):
    return sorted(x['key'] for x in answer['items'])


def test_the_copy_does_not_follow_saved():
    assert cst.get('Mine') == {'copied_at': None, 'items': []}
    ss.sync('Mine', [row('A'), row('B'), row('S', 'atm_straddle')])
    assert keys(cst.get('Mine')) == ['A', 'B']                          # CPR Stack rows only
    ss.sync('Mine', [row('C')], {'A': '2026-12-16T05:00:00.000Z'})
    assert keys(cst.get('Mine')) == ['A', 'B'] and cst.get('Other')['items'] == []


def test_an_empty_saved_list_or_a_broken_file_never_empties_the_copy():
    ss.sync('Mine', [row('A')])
    cst.get('Mine')
    ss.sync('Mine', [], {'A': '2026-12-16T05:00:00.000Z'})
    assert keys(cst.get('Mine')) == ['A']
    with open(cst.PATH, 'w') as f:
        f.write('{"Mine": ')
    with pytest.raises(ValueError):
        cst.get('Mine')
    assert open(cst.PATH).read() == '{"Mine": '


def test_route():
    app = build_route_app()
    app.secret_key = 't'
    c = app.test_client()
    assert c.get(URL).status_code == 401
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'Mine'
    assert c.post(URL).status_code == 405
    ss.sync('Mine', [row('A')])
    assert keys(c.get(URL).get_json()) == ['A']
    ss.sync('Mine', [row('B')])
    assert keys(c.get(URL).get_json()) == ['A']


def test_a_stock_run_does_not_keep_its_candles_in_memory(monkeypatch):
    """The popup backtests ~200 stocks in turn: kept, their stored minutes are gigabytes inside the live process."""
    import pandas as pd
    from trading_app.app.routes import api
    from trading_app.Backtest import minute_candle_store as mcs
    idx = pd.date_range('2026-12-14 09:15', periods=375, freq='min')
    df = pd.DataFrame({k: 100.0 for k in ('open', 'high', 'low', 'close', 'volume')}, index=idx)
    monkeypatch.setattr(mcs, '_mem', {})
    monkeypatch.setattr(mcs, '_load_disk', lambda key: {'df': df, 'earliest': pd.Timestamp('2020-01-01'), 'updated_at': pd.Timestamp.now()})
    monkeypatch.setattr(mcs, '_save_disk', lambda *a: None)
    monkeypatch.setattr(mcs, '_fetch', lambda *a: None)
    monkeypatch.setattr(api, '_provider_tag', lambda p: 'fyers')
    args = (None, 'T', 'SBIN', '2026-12-14', '2026-12-14', '5minute')
    assert len(api._sbr_load_bars(*args, retain=False)[0]) == 375 and mcs._mem == {}
    api._sbr_load_bars(*args)
    assert list(mcs._mem) == ['fyers_SBIN']


def test_live_sets_name_the_rows_each_stock_option_sub_tab_runs(monkeypatch):
    """The Live algo picker (2026-12-18): a set's rows are found by the settings the popup would send for them."""
    from trading_app.service import stock_option_set as sos

    def item(key, symbol, tf, near):
        return {'key': key, 'symbol': symbol, 'params': {'timeframe': tf, 'entry_rule': 'break', 'near_pct': near,
                'narrow_pct': 0.5, 'exclude_more': False, 'tol_pct': 0, 'direction': 'sell', 'st_agree': True,
                'st_period': 10, 'st_mult': 3, 'rr': 1.5, 'max_trades': 1, 'net': 123, 'lots': 1}}

    items = [item('a', 'SBIN', '5minute', 0.1), item('b', 'SBIN', '60minute', 0.1), item('c', 'TCS', '5minute', 0.25)]

    def sent(x):        # what 🚀 Send to live algo posts for a row
        p = {k: x['params'][k] for k in cst.SENT_PARAMS}
        return sos.clean({'symbol': x['symbol'], 'timeframe': p['timeframe'], 'params': {**p, **cst.SENT_WINDOW}})

    other = sos.clean({'symbol': 'INFY', 'timeframe': '5minute', 'params': {}})
    monkeypatch.setattr(sos, 'sets', lambda user: [
        {'id': '1', 'name': 'CPR Stack · HR #1', 'rows': [sent(items[0]), sent(items[2]), other]},
        {'id': '2', 'name': 'CPR Stack · HN #1', 'rows': [sent(items[1])]},
        {'id': '3', 'name': 'empty', 'rows': []}])
    got = cst.live_sets('Mine', items)
    assert [(s['name'], s['keys'], s['count']) for s in got] == [
        ('CPR Stack · HR #1', ['a', 'c'], 3), ('CPR Stack · HN #1', ['b'], 1)]
