"""🏆 All symbols of Renko SuperTrend (service/renko_all_symbols.py, its route and scan script)."""
import os
from datetime import date, datetime

import pytest

from trading_app.service import renko_all_symbols as ras
from test_renko_supertrend_engine import client, minutes  # noqa: F401 — fixtures

ROW = {'timeframe': '5minute', 'brick': 0.4, 'st_period': 7, 'st_mult': 2.0, 'entry_rule': 'trend', 'direction': 'both',
       'day_range': False, 'max_adx': 25.0, 'fresh': False, 'max_trades': 3, 'exit_bricks': 0, 'score': 5.0}


def _res(score=5.0, asked='2020-01-01', pending=0):
    return {'start': asked, 'asked': asked, 'end': '2026-12-18', 'lot': 1, 'rows': [{**ROW, 'score': score}], 'pending': pending, 'depth': ras.TOP}


def test_different_settings_come_before_near_copies():
    rows = [ROW, {**ROW, 'max_trades': 5}, {**ROW, 'exit_bricks': 2}, *({**ROW, 'brick': b} for b in (0.1, 0.2, 0.3))]
    got = ras.best(rows)
    assert [{k: v for k, v in r.items() if k != 'pick'} for r in got] == rows           # in the board's order
    assert [r['pick'] for r in got] == [0, 4, 5, 1, 2, 3]
    assert len(ras.best([{**ROW, 'brick': n} for n in range(30)])) == ras.TOP == 20


def test_the_popup_is_sent_only_the_rows_and_trades_it_shows(client, monkeypatch):      # noqa: F811
    from trading_app.app.routes import api
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125, 'OIL': 1})
    copies = [{**ROW, 'exit_bricks': n, 'score': 50 - n, 'pending': int(n == 9)} for n in range(10)]      # near-copies rank first
    rows = ras.best(copies + [{**ROW, 'brick': n, 'score': 30 - n, 'pending': 0} for n in range(1, 16)])
    trade = lambda n: [[f'2026-12-{n + 1:02d} 10:15', '2026-12-01 11:05', 'PE', 1, 2.0, 3.0, 1, 'Target', n, n]]
    ras.save('real', 'ABB', {**_res(), 'rows': rows}, [trade(n) for n in range(20)])
    ras.save('est', 'OIL', _res(), [[]])                                   # an old result: 1 row, no `pick`
    seen = []
    for show in (5, 10, 15, 20):
        url = f'/api/backtest/renko-supertrend/all?show={show}'
        d = client.get(url).get_json()
        abb = next(s for s in d['symbols'] if s['symbol'] == 'ABB')
        assert d['show'] == show and len(abb['rows']) == show and abb['kept'] == 20
        assert [r['score'] for r in abb['rows']] == sorted((r['score'] for r in abb['rows']), reverse=True)
        books = client.get(url + '&books=ABB,OIL').get_json()['books']
        assert [b[0][7] for b in books['ABB']['rows']] == [rows.index(r) for r in abb['rows']]      # each row with its own trades
        assert books['OIL']['rows'] == [[]]
        keys = {r['score'] for r in abb['rows']}
        assert not seen or seen[-1] < keys                                  # 10 rows are the 5 and five more
        seen.append(keys)
    assert client.get('/api/backtest/renko-supertrend/all?show=7').status_code == 400
    assert len(next(s for s in client.get('/api/backtest/renko-supertrend/all').get_json()['symbols'] if s['symbol'] == 'ABB')['rows']) == 5
    poll = client.get('/api/backtest/renko-supertrend/all?status=1').get_json()
    assert 'symbols' not in poll and poll['at']['ABB'] == abb['at'] and poll['at']['NIFTY'] is None and 'running' in poll['scan']
    ras.save('real', 'ABB', {**_res(), 'rows': rows[:7]}, [trade(n) for n in range(7)])       # a changed file is read again
    assert next(s for s in client.get(url).get_json()['symbols'] if s['symbol'] == 'ABB')['kept'] == 7


def test_a_result_that_kept_only_five_rows_is_made_again_after_the_symbols_without_one():
    old = {k: v for k, v in _res().items() if k != 'depth'}
    ras.save('real', 'A', old, [[]])
    ras.save('real', 'B', _res(), [[]])
    ras.save('est', 'A', old)
    assert ras.real_order(['A', 'B', 'C'], [], '2020-01-01') == ['C', 'A']
    ras.save('est', 'D', old)
    todo = lambda again: [x[0] for x in ras.job([('A', 1, None), ('D', 1, None)], '2020-01-01', '2026-12-18', {}, 1, again)['symbols']]
    assert todo(False) == ['D'] and todo(True) == ['A', 'D']             # A has real prices: its estimate is never shown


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
    assert ras.in_market(datetime(2026, 12, 21, 9, 14)) and not ras.in_market(datetime(2026, 12, 21, 9, 13))
    assert not ras.in_market(datetime(2026, 12, 21, 15, 45))
    assert not ras.in_market(datetime(2026, 12, 25, 11, 0))         # Christmas, a Friday: no session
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
        assert k['top'] == 10                               # a timeframe: 20 a symbol
        n = k['cap']
        q['live'].update(requests=n, trades=300)
        progress(150, 300, 'trades fetched from ICICI')
        assert api._rs_queue['spent'] == n // 2 and f'{n // 2} of {n} requests' in api._rs_queue['step']
        return {'meta': {'requests': n}}
    monkeypatch.setattr(api, '_rs_board', board)
    url = '/api/backtest/renko-supertrend/all'
    d = client.get(url).get_json()
    assert [s['symbol'] for s in d['symbols']] == ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX', 'ABB']
    assert client.post(url, json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get(url).get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert len(asked) == 6 and {c for _s, c in asked} == {900}                # no limit of ours over the run, at any hour
    assert 'run once' in d['real']['note'] and ras.used_today() == 5400
    assert client.post(url, json={'action': 'x'}).status_code == 400


@pytest.mark.parametrize('running', [False, True])
def test_recalculate_does_only_the_symbols_still_on_five_rows(client, monkeypatch, running):      # noqa: F811
    """🔄: the real ones through the queue (one already running switches to them), the estimated ones through the scan."""
    import time
    from trading_app.app.routes import api
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125, 'BEL': 1, 'OIL': 1, 'SBIN': 1})
    market, scans, asked = [True], [], []
    monkeypatch.setattr(ras, 'in_market', lambda *_a: market[0])
    monkeypatch.setattr(ras, 'start_scan', lambda symbols, *a, **k: scans.append((len(symbols), k['again'])))
    old = {k: v for k, v in _res().items() if k != 'depth'}
    ras.save('real', 'ABB', old, [[]])
    ras.save('real', 'BEL', old, [[]])
    ras.save('real', 'SBIN', _res(), [[]])
    ras.save('est', 'OIL', old, [[]])
    url = '/api/backtest/renko-supertrend/all'

    def board(q, progress, **k):
        asked.append(q['symbol'])
        if running and len(asked) == 1:                     # pressed while 💰 is on its first symbol
            assert client.post(url, json={'action': 'recalc'}).status_code == 200
        if q['symbol'] in ('ABB', 'BEL'):
            ras.save('real', q['symbol'], _res(), [[]])
        return {'meta': {'requests': 1}}
    monkeypatch.setattr(api, '_rs_board', board)
    assert client.get(url).get_json()['short'] == {'real': 2, 'est': 1}
    assert client.post(url, json={'action': 'real' if running else 'recalc'}).status_code == 200
    for _ in range(100):
        d = client.get(url + '?status=1').get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert asked == (['BANKNIFTY'] if running else []) + ['ABB', 'BEL']
    assert d['short'] == {'real': 0, 'est': 1} and 'Recalculated: 0' in d['real']['note'] and scans == []      # the scan waits for 15:45
    market[0] = False
    assert client.post(url, json={'action': 'recalc'}).status_code == 200
    assert scans == [(9, False)] and not api._rs_queue['running'] and len(asked) == 2 + running


def test_the_queue_runs_in_market_hours_up_to_the_day_before_and_stop_ends_it_inside_a_symbol(client, monkeypatch):      # noqa: F811
    import time
    from trading_app.app.routes import api
    from trading_app.app.utils.trading_calendar import previous_trading_day
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125})
    monkeypatch.setattr(ras, 'in_market', lambda *_a: True)
    ends = []

    def board(q, progress, **k):
        ends.append(q['end'])
        q['live'].update(requests=800, trades=400)
        progress(50, 400, 'trades fetched from ICICI')
        api._rs_queue['stop'] = True
        progress(100, 400, 'trades fetched from ICICI')
        raise AssertionError('not stopped')
    monkeypatch.setattr(api, '_rs_board', board)
    assert client.post('/api/backtest/renko-supertrend/all', json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get('/api/backtest/renko-supertrend/all').get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert ras.used_today() == 200 and d['real']['note'] == 'Stopped'
    assert ends == [previous_trading_day(datetime.now().date()).isoformat()]


@pytest.mark.parametrize('market, live, asks', [(True, True, 1), (False, True, 2), (True, False, 2)])
def test_in_market_hours_the_queue_leaves_contracts_still_trading(monkeypatch, market, live, asks):
    import pandas as pd
    from datetime import timedelta
    from trading_app.app.routes import api
    from trading_app.Backtest import st_bb_rsi_engine as sbr
    from trading_app.service import cpr_option_service as cos
    today = datetime.now().date()
    monkeypatch.setattr(ras, 'in_market', lambda *_a: market)
    monkeypatch.setattr(cos, 'strike_step', lambda _s: 10)
    monkeypatch.setattr(cos, 'contract', lambda _s, day, *_a: {'expiry': (day + timedelta(days=10)).isoformat()})
    fetched = []

    def legs(_s, rows, *_a, cache_only, **_k):
        if not cache_only:
            fetched.extend(t['entry_time'][:10] for t in rows)
        return [], {'lot': 125, 'not_cached': list(range(len(rows)))}
    monkeypatch.setattr(sbr, 'attach_option_legs', legs)
    days = [today - timedelta(days=n) for n in (3, 30)]
    trades = [{'entry_time': f'{d} 10:00', 'type': 'BUY', 'entry_price': 100.0} for d in days]
    q = {'symbol': 'ABB', 'sl_pct': 0, 'be_pct': 0, 'lock_pct': 0, **({'live': {}} if live else {})}
    _p, info = api._rs_price(q, trades, pd.DataFrame(index=pd.DatetimeIndex(days)), 900, lambda *_a: None)
    assert len(fetched) == asks and str(days[1]) in fetched and info['pending'] == {0, 1}


def test_the_search_in_its_own_process_is_the_same_search(minutes, monkeypatch):      # noqa: F811
    from trading_app.app.utils import event_blackout as eb
    monkeypatch.setattr(eb, 'PATH', os.path.join(os.path.dirname(eb.__file__), 'event_blackouts.json'))     # the file the process reads
    m = minutes
    from trading_app.Backtest import event_blackout_filter as ebf, renko_supertrend_engine as rse
    bars = {}
    for tf, mins in rse.INTERVALS.items():
        bars[tf] = m.resample(f'{mins}min', origin='start_day', offset='15min').agg({'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'}).dropna()
    days = sorted({str(d) for d in m.index.date})
    walk = {'minutes': m, 'bars': bars, 'start': days[1], 'end': days[-1], 'top': 2,
            'base': {k: rse.DEFAULTS[k] for k in ('entry_start', 'entry_end', 'square_off')}, 'star': ('5minute', dict(rse.DEFAULTS))}
    said = []
    apart = ras.walk_apart(walk, lambda *a: said.append(a))
    assert apart == rse.board_walk(**walk, event_for=ebf.event_for) and apart[2] and said and 'settings walked' in said[0][2]

    def stop(*_a):
        raise KeyError('stop')
    with pytest.raises(KeyError):
        ras.walk_apart(walk, stop)
    with pytest.raises(RuntimeError, match='search failed'):
        ras.walk_apart({**walk, 'bars': {}}, lambda *_a: None)


def test_the_time_left_does_not_count_a_sleeping_computer():
    t = ['2026-12-22T21:00:00', '2026-12-22T21:05:00', '2026-12-23T07:00:00', '2026-12-23T07:04:00']
    assert ras._minutes_left(t, 10) == 80


@pytest.mark.parametrize('refusal, says', [({'Status': 5, 'Error': 'Limit exceed: API call per day: '}, 'own limit'),
                                           ({'Status': 401, 'Error': 'Invalid session'}, 'not answering')])
def test_the_queue_ends_when_icici_refuses(client, monkeypatch, refusal, says):      # noqa: F811
    import time
    from trading_app.app.routes import api
    from trading_app.service import icici_data_service as icici
    monkeypatch.setattr(icici._rate_limiter, 'wait', lambda *_a: None)
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {'ABB': 125, 'BEL': 1})
    monkeypatch.setattr(ras, 'in_market', lambda *_a: False)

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
