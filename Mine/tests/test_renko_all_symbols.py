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
    ras.save('real', 'C', _res())
    ras.save('real', 'A', _res(pending=1))
    assert ras.real_order(['NIFTY', 'A', 'B', 'C', 'D'], ['NIFTY'], '2020-01-01') == ['NIFTY', 'B', 'A', 'D']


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
    monkeypatch.setattr(api, '_rs_board', lambda q, _p, **k: asked.append((q['symbol'], k['cap'])) or {'meta': {'requests': 2000}})
    url = '/api/backtest/renko-supertrend/all'
    d = client.get(url).get_json()
    assert [s['symbol'] for s in d['symbols']] == ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX', 'ABB']
    assert client.post(url, json={'action': 'real'}).status_code == 200
    for _ in range(100):
        d = client.get(url).get_json()
        if not d['real']['running']:
            break
        time.sleep(0.05)
    assert len(asked) == 2 and asked[0][1] == 3000 and asked[1][1] == 1000 and 'tomorrow' in d['real']['note']
    assert client.post(url, json={'action': 'x'}).status_code == 400


def test_the_scan_touches_no_broker():
    src = open(os.path.abspath(ras.SCRIPT)).read()
    assert not any(w in src for w in ('create_app(', 'get_kite', 'get_fyers', 'get_icici', 'routes'))
