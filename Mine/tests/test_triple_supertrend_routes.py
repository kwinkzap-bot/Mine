"""3 SuperTrend Touch backtest + Find Best Params routes, end to end on the bare
route app — the background run included. Nothing here can reach a broker:
Fyers, the lot-size map and the daily store are all replaced.

Added after the run thread raised "local variable 'capital' referenced before
assignment" on the first real click (2026-11-30): the engine was tested, the
route's run was not."""
import os
import time

import pandas as pd
import pytest

from route_app import build_route_app

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'lupin_daily_fyers.csv')


@pytest.fixture
def client(monkeypatch):
    import trading_app.app.routes.api as api
    import trading_app.filters.candle_store as store
    lupin = pd.read_csv(FIXTURE, index_col='date', parse_dates=True)
    dear = lupin * 10                                   # one share > ₹10,000 from ~2019

    def fake_daily(_kite, _token, key, _days, end_date=None):
        sym = key.split('__', 1)[1]
        return {'LUPIN': lupin, 'DEAR': dear}.get(sym)  # the indices: no data

    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda *a, **k: object())
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'LUPIN': 425, 'DEAR': 100, 'NIFTY': 65})
    monkeypatch.setattr(store, 'get_daily_history', fake_daily)
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def _finish(client, url, body):
    start = client.post(url, json=body).get_json()
    assert start['success'], start
    for _ in range(200):
        res = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}")
        data = res.get_json()
        if data.get('status') != 'running':
            assert res.status_code == 200, data
            return data
        time.sleep(0.05)
    raise AssertionError('run did not finish')


BODY = {'start_date': '2019-01-01', 'end_date': '2026-11-30', 'symbol': ''}


def test_backtest_sizes_by_capital_and_skips_unaffordable_shares(client):
    data = _finish(client, '/api/backtest/triple-supertrend', {**BODY, 'capital': 10000})
    s, trades = data['summary'], data['trades']
    assert s['sizing'] == 'capital' and s['capital'] == 10000
    assert trades and all(t['capital'] <= 10000 for t in trades)
    assert all(t['qty'] == int(10000 // t['entry_price']) for t in trades)
    assert s['unaffordable'] > 0                         # DEAR's trades
    assert s['symbols_no_data'] == 4                     # the four indices
    assert {t['symbol'] for t in trades} <= {'LUPIN', 'DEAR'}


def test_backtest_capital_zero_sizes_by_lots(client):
    data = _finish(client, '/api/backtest/triple-supertrend', {**BODY, 'capital': 0, 'lots': 2})
    assert data['trades']
    assert data['summary']['sizing'] == 'lots'
    assert all(t['qty'] == 2 * (425 if t['symbol'] == 'LUPIN' else 100) and t['brokerage'] == 300
               for t in data['trades'])


def test_optimise_board_row_equals_the_backtest_of_it(client, monkeypatch):
    # Two stocks are too few for the 30-trade floor; the floor is not under test.
    import functools
    from trading_app.Backtest import triple_supertrend_engine as eng
    monkeypatch.setattr(eng, 'score_arrays', functools.partial(eng.score_arrays, min_trades=1))
    board = _finish(client, '/api/backtest/triple-supertrend/optimise', {**BODY, 'capital': 10000})
    assert board['capital'] == 10000 and board['results']
    row = board['results'][0]
    data = _finish(client, '/api/backtest/triple-supertrend', {
        **BODY, 'capital': 10000, 'direction': row['direction'], 'tol_pct': row['tol_pct'],
        'min_wick_pct': row['min_wick_pct'], 'entry': row['entry'],
        'break_days': row['break_days'], 'color': row['color'],
        'confirm_days': row['confirm_days'], 'overlap': row['overlap'], 'gap': row['gap'],
        'buffer_pct': row['buffer_pct'],
        'rr': None if row['rr'] == 'none' else row['rr']})
    s = data['summary']
    assert s['total_trades'] == row['total_trades']
    assert s['total_pnl_rupees'] == pytest.approx(row['net_pnl_rupees'], abs=0.05)


def test_touch_tolerance_is_capped_at_a_real_touch(client):
    data = _finish(client, '/api/backtest/triple-supertrend', {**BODY, 'tol_pct': 0.5})
    assert data['summary']['tol_pct'] == 0.1


def test_leading_board_rows_carry_their_trade_book(client, monkeypatch):
    import functools
    from trading_app.Backtest import triple_supertrend_engine as eng
    monkeypatch.setattr(eng, 'score_arrays', functools.partial(eng.score_arrays, min_trades=1))
    board = _finish(client, '/api/backtest/triple-supertrend/optimise', {**BODY, 'capital': 10000})
    rows = [r for r in board['results'] if r.get('book')]
    assert rows and rows[0] == board['results'][0]            # the leader always carries one
    for r in rows:
        assert len(r['book']) == r['total_trades']
        assert sum(e[9] for e in r['book']) == pytest.approx(r['net_pnl_rupees'], abs=0.5)
        assert {e[10] for e in r['book']} <= {'LUPIN', 'DEAR'}
        assert r['net_rs'] == r['net_pnl_rupees']



def _max_concurrent(trades):
    ev = sorted([(t['entry_time'], 1) for t in trades] + [(t['exit_time'], -1) for t in trades],
                key=lambda x: (x[0], x[1]))
    n = best = 0
    for _, d in ev:
        n += d
        best = max(best, n)
    return best


def test_max_open_positions_caps_the_book(client):
    free = _finish(client, '/api/backtest/triple-supertrend', {**BODY, 'max_open': 0})
    one = _finish(client, '/api/backtest/triple-supertrend', {**BODY, 'max_open': 1, 'compound': False})
    assert free['summary']['skipped_cap'] == 0
    assert _max_concurrent(free['trades']) >= 2                  # LUPIN and DEAR overlap somewhere
    assert _max_concurrent(one['trades']) == 1 and one['summary']['skipped_cap'] > 0
    assert one['summary']['total_trades'] + one['summary']['skipped_cap'] == free['summary']['total_trades']


def test_defaults_are_buy_only_with_a_two_day_break(client):
    data = _finish(client, '/api/backtest/triple-supertrend', dict(BODY))
    assert data['summary']['break_days'] == 2
    assert data['trades'] and all(t['direction'] == 'BUY' for t in data['trades'])



def test_slots_grow_with_booked_profit_by_default(client):
    data = _finish(client, '/api/backtest/triple-supertrend', dict(BODY))
    s = data['summary']
    assert s['compound'] and s['max_open'] == 10 and s['start_equity'] == 100000
    assert s['end_equity'] == pytest.approx(100000 + s['total_pnl_rupees'], abs=1)
    assert s['end_slots'] == int(s['end_equity'] // 10000)
