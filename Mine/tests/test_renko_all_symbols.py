"""🏆 All symbols of Renko SuperTrend (service/renko_all_symbols.py, its route and scan script)."""
import os
from datetime import date, datetime

import pytest

from trading_app.service import renko_all_symbols as ras
from test_renko_supertrend_engine import client, minutes  # noqa: F401 — fixtures

ROW = {'timeframe': '5minute', 'brick': 0.4, 'st_period': 7, 'st_mult': 2.0, 'entry_rule': 'trend', 'direction': 'both',
       'day_range': False, 'max_adx': 25.0, 'fresh': False, 'max_trades': 3, 'exit_bricks': 0, 'score': 5.0}


def _res(score=5.0, asked='2020-01-01', pending=0):
    return {'start': asked, 'asked': asked, 'end': '2026-12-18', 'lot': 1, 'rows': [{**ROW, 'score': score}], 'pending': pending}


def test_different_settings_come_before_near_copies():
    rows = [ROW, {**ROW, 'max_trades': 5}, {**ROW, 'exit_bricks': 2}, *({**ROW, 'brick': b} for b in (0.1, 0.2, 0.3))]
    assert ras.best(rows) == [rows[0], rows[1], *rows[3:]]
    assert ras.best(rows[:2]) == rows[:2]


def test_a_real_result_replaces_the_estimate_and_a_shorter_one_does_not():
    ras.save('est', 'ABB', _res(9.0))
    got = ras.results(['ABB', 'OIL'])
    assert [(x['symbol'], x['real'], len(x['rows'])) for x in got] == [('ABB', False, 1), ('OIL', False, 0)]
    ras.save('real', 'ABB', _res(4.0))
    ras.save('real', 'ABB', _res(8.0, asked='2026-01-01'))
    x = ras.results(['ABB'])[0]
    assert x['real'] and x['rows'][0]['score'] == 4.0


def test_the_real_queue_takes_indices_then_the_best_estimates_and_skips_the_finished():
    for s, score in (('A', 1.0), ('B', 7.0), ('C', 3.0), ('NIFTY', 0.5)):
        ras.save('est', s, _res(score))
    ras.save('real', 'C', _res(), [[]])
    ras.save('real', 'A', _res(pending=1), [[]])
    ras.save('real', 'NIFTY', _res(pending=3), [[]])
    assert ras.real_order(['NIFTY', 'A', 'B', 'C', 'D'], ['NIFTY'], '2020-01-01') == ['B', 'D', 'A', 'NIFTY']


def test_the_trades_of_a_row_are_kept_beside_its_result_and_read_back_by_symbol(client):      # noqa: F811
    trade = ['2026-12-01 10:15', '2026-12-01 11:05', 'PE', 25800, 250.0, 260.5, 1, 'Target', 682.5, 579.5]
    ras.save('est', 'ABB', _res(), [[trade, trade]])
    ras.save('est', 'OIL', _res())
    got = ras.books(['ABB', 'OIL', 'BEL'])
    assert got['ABB']['reasons'] == ['Target'] and got['ABB']['at'] == ras.results(['ABB'])[0]['at']
    assert got['ABB']['rows'] == [[['2026-12-01 10:15', '11:05', 'P', 25800, 250.0, 260.5, 0, 682.5]] * 2]
    assert got['OIL'] is None and got['BEL'] is None
    ras.save('real', 'ABB', _res())                                     # a real result without its trades: not the estimate's
    assert ras.books(['ABB'])['ABB'] is None
    # such a result is run again, before the unfinished ones
    assert ras.real_order(['ABB'], [], '2020-01-01') == ['ABB']


def test_the_route_sends_only_the_trades_asked_for(client, monkeypatch):      # noqa: F811
    from trading_app.app.routes import api
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125, 'OIL': 1})
    ras.save('est', 'ABB', _res(), [[]])
    d = client.get('/api/backtest/renko-supertrend/all?books=ABB,../job').get_json()
    assert list(d['books']) == ['ABB'] and d['books']['ABB']['rows'] == [[]]


def test_the_scan_keeps_each_rows_estimated_trades(minutes):      # noqa: F811
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(ras.SCRIPT)))
    import renko_scan as scan
    from trading_app.Backtest import renko_supertrend_engine as rse
    row = {**{k: rse.DEFAULTS[k] for k in rse.SWEPT}, 'brick_unit': 'pct', 'vote': True, 'shift': 1, 'timeframe': '5minute'}
    a, b = str(minutes.index[0].date()), str(minutes.index[-1].date())
    base = {k: rse.DEFAULTS[k] for k in ('entry_start', 'entry_end', 'square_off')}
    got = scan.books_of(minutes, [row, {**row, 'timeframe': '3minute'}], a, b, base, 65, 1, 250.0)
    want = rse.run(rse.Prep(scan.bars_of(minutes, 5), minutes, 5), a, b, **{**base, **row, 'timeframe': None})
    assert len(got) == 2 and len(got[0]) == len(want) > 0
    assert [e[2] for e in got[0]] == ['CE' if t['direction'] == 'BUY' else 'PE' for t in want]
    assert all(e[8] == pytest.approx(ras.estimate(t['entry_price'], t['pnl'], date.fromisoformat(t['entry_time'][:10]), 250.0)[1] * 65, abs=.01)
               for e, t in zip(got[0], want))


def test_the_scan_skips_what_is_fresh_and_never_runs_in_market_hours(monkeypatch):
    ras.save('est', 'ABB', _res())
    syms = [('ABB', 125, None), ('OIL', 1400, None)]
    assert [x[0] for x in ras.job(syms, '2020-01-01', '2026-12-18', {}, 1, False)['symbols']] == ['OIL']
    assert len(ras.job(syms, '2020-01-01', '2026-12-18', {}, 1, True)['symbols']) == 2
    assert ras.in_market(datetime(2026, 12, 21, 9, 30)) and not ras.in_market(datetime(2026, 12, 20, 9, 30))
    monkeypatch.setattr(ras, 'in_market', lambda: True)
    with pytest.raises(ValueError, match='market'):
        ras.start_scan(syms, '2020-01-01', '2026-12-18', {}, 1, again=False)


def test_the_day_budget_and_the_estimate():
    ras.spend(40)
    ras.spend(2)
    assert ras.used_today() == 42
    prem, pts = ras.estimate(1000.0, 10.0, date(2026, 12, 1))
    assert 20 < prem < 35 and pts == pytest.approx(4.2)
    assert ras.estimate(1000.0, -500.0, date(2026, 12, 1))[1] == pytest.approx(-prem / 4)
    assert ras._days_to_expiry(date(2026, 12, 29)) == 0 and ras._days_to_expiry(date(2026, 12, 30)) == 27
    assert ras._days_to_expiry(date(2025, 7, 1)) == 30


def test_the_route_lists_every_symbol_and_runs_the_real_queue(client, monkeypatch):     # noqa: F811
    import time
    from trading_app.app.routes import api
    asked = []
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'NIFTY': 65, 'ABB': 125, 'NIFTYNXT50': 25})
    monkeypatch.setattr(ras, 'in_market', lambda *_a: False)
    def board(q, progress, **k):
        asked.append((q['symbol'], k['cap']))
        n = k['cap']
        q['live'].update(requests=n, trades=300)
        progress(150, 300, 'trades fetched from ICICI')
        assert api._rs_queue['spent'] == n // 2 and f'{n // 2} of {n} requests' in api._rs_queue['step']
        return {'meta': {'requests': n}}
    monkeypatch.setattr(api, '_rs_board', board)
    monkeypatch.setattr(ras, 'request_limit', lambda *_a: 1000)
    url = '/api/backtest/renko-supertrend/all'
    d = client.get(url).get_json()
    assert [s['symbol'] for s in d['symbols']] == ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX', 'ABB']
    assert client.post(url, json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get(url).get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert asked == [('BANKNIFTY', 900), ('FINNIFTY', 100)] and 'before the market opens' in d['real']['note'] and ras.used_today() == 1000
    assert client.post(url, json={'action': 'x'}).status_code == 400


def test_the_queue_stops_inside_a_symbol_at_market_hours(client, monkeypatch):      # noqa: F811
    import time
    from trading_app.app.routes import api
    clock = iter([False, False] + [True] * 20)
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125})
    monkeypatch.setattr(ras, 'in_market', lambda *_a: next(clock))

    def board(q, progress, **k):
        q['live'].update(requests=800, trades=400)
        progress(100, 400, 'trades fetched from ICICI')
        raise AssertionError('not stopped')
    monkeypatch.setattr(api, '_rs_board', board)
    assert client.post('/api/backtest/renko-supertrend/all', json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get('/api/backtest/renko-supertrend/all').get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert ras.used_today() == 200 and 'market' in d['real']['note']


def test_no_limit_of_ours_but_a_cap_in_the_hours_before_a_session():
    from datetime import datetime
    assert ras.request_limit(datetime(2026, 12, 21, 19, 0)) is None and ras.request_limit(datetime(2026, 12, 20, 3, 0)) is None
    assert ras.request_limit(datetime(2026, 12, 22, 0, 5)) == 3000


@pytest.mark.parametrize('refusal, says', [({'Status': 5, 'Error': 'Limit exceed: API call per day: '}, 'own limit'),
                                           ({'Status': 401, 'Error': 'Invalid session'}, 'not answering')])
def test_the_queue_ends_when_icici_refuses(client, monkeypatch, refusal, says):      # noqa: F811
    import time
    from trading_app.app.routes import api
    from trading_app.service import icici_data_service as icici
    monkeypatch.setattr(icici._rate_limiter, 'wait', lambda *_a: None)
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125, 'BEL': 1})
    monkeypatch.setattr(ras, 'in_market', lambda *_a: False)
    monkeypatch.setattr(ras, 'request_limit', lambda *_a: None)

    class Breeze:
        def get_historical_data_v2(self, **_k):
            return refusal
    ad = object.__new__(icici.IciciDataServiceAdapter)
    monkeypatch.setattr(icici.IciciDataServiceAdapter, 'breeze', Breeze(), raising=False)
    info = dict.fromkeys(('symbol', 'stock_code', 'exchange_code', 'product_type', 'expiry_date', 'right', 'strike_price'), 'x')
    asked = []

    def board(q, progress, **k):
        asked.append(q['symbol'])
        q['live'].update(requests=800, trades=800)
        for n in range(800):
            ad._history_chunk(info, '1minute', date(2026, 1, 1), date(2026, 1, 1))
            progress(n + 1, 800, 'trades fetched from ICICI')
    monkeypatch.setattr(api, '_rs_board', board)
    assert client.post('/api/backtest/renko-supertrend/all', json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get('/api/backtest/renko-supertrend/all').get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    icici.reset_history_refusals()
    assert len(asked) == 1 and says in d['real']['note'] and ras.used_today() <= 25


def test_the_scan_touches_no_broker():
    src = open(os.path.abspath(ras.SCRIPT)).read()
    assert not any(w in src for w in ('create_app(', 'get_kite', 'get_fyers', 'get_icici', 'routes'))
