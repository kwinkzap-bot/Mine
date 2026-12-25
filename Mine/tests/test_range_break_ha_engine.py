"""⏱️ 10-Minute Range Breakout, Heikin-Ashi: the rule bar by bar, the video's own example, sweep = run, routes = board."""
import itertools
import os
import random
import time

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import index_contrib_engine as ice
from trading_app.Backtest import range_break_ha_engine as hre

P = {**hre.DEFAULTS, 'buffer_pct': 0.0, 'top_n': 0}
DAY = '2026-11-04'


def day_of(*moves, start=100.0, day=DAY, sym='AAA', rank=1):
    """A session that walks in straight lines: (minutes, end price) legs; each minute opens where the last closed."""
    c = [start]
    for n, to in moves:
        c += list(np.linspace(c[-1], to, n + 1)[1:])
    c = np.array((c + [c[-1]] * hre.N_MIN)[:hre.N_MIN + 1])
    o, c = c[:-1], c[1:]
    bars = np.array([o, np.maximum(o, c), np.minimum(o, c), c])
    return hre.StockDay(sym, day, 1.0, bars, np.full((4, hre.SEED), np.nan), rank)


def test_heikin_ashi_by_hand_and_a_missing_minute_does_not_break_the_chain():
    o, h, l, c = np.array([[10, 12, np.nan, 14], [13, 15, np.nan, 18], [9, 11, np.nan, 13], [12, 14, np.nan, 17]], float)
    ha = hre.heikin_ashi(o, h, l, c)
    assert ha[:, 0].tolist() == [11, 13, 9, 11]
    assert ha[:, 1].tolist() == [11, 15, 11, 13]
    assert np.isnan(ha[:, 2]).all() and ha[:, 3].tolist() == [12, 18, 12, 15.5]
    f = hre.fold(np.array([o, h, l, c]), 2)
    assert f[:, 0].tolist() == [10, 15, 9, 14] and f[:, 1].tolist() == [14, 18, 13, 17]


@pytest.mark.skipif(not os.path.exists(os.path.join(ice.DATA_DIR, 'fyers_MUTHOOTFIN.pkl')), reason='no stored candles here')
def test_the_videos_own_trade_muthoot_4_nov_2026():
    t = hre.run(hre.prepare(['MUTHOOTFIN'], DAY, DAY), {'top_n': 0})[0]
    assert (t['signal_candle'], t['confirm_candle'], t['entry_time'][11:16], t['direction']) == ('09:30', '09:43', '09:44', 'BUY')
    assert (t['range_high'], t['range_low']) == (2572.9, 2520.3) and 1.5 < t['risk_pct'] < 1.7        # "1.5 %"
    assert t['r'] > 3                                                                                  # he shows 1 : 3 by midday


def test_nothing_is_bought_inside_the_range():
    assert hre.find_entry(day_of((5, 102), (5, 98), (300, 101.9)), P) is None


@pytest.mark.parametrize('flip', [False, True])
def test_the_entry_waits_for_signal_then_confirmation_and_mirrors(flip):
    m = lambda x: 200 - x if flip else x
    sd = day_of((5, m(102)), (5, m(98)), (5, m(104)), (5, m(103)), (30, m(112)))
    p = {**P, 'candles': 'normal'}
    e = hre.find_entry(sd, p)
    assert e['long'] is not flip and e['signal'] == 10                                                  # 09:25 candle closed at 104
    c, line = sd.bars[3], m(104)
    first = next(k for k in range(15, 60) if (c[k] < line if flip else c[k] > line))
    assert e['confirm'] == first and e['m'] == first + 1                                                 # the minute after it, past its end
    assert e['px'] == pytest.approx(sd.bars[2 if flip else 1][first]) and e['stop'] == pytest.approx(m(98))
    off = hre.find_entry(sd, {**p, 'confirm': False})
    assert off['confirm'] is None and off['m'] <= e['m'] and off['px'] == pytest.approx(line)
    assert hre.find_entry(sd, {**p, 'direction': 'long' if flip else 'short'}) is None


def test_a_five_minute_close_back_inside_cancels_the_signal():
    sd = day_of((5, 102), (5, 98), (5, 104), (5, 101), (5, 101.5), (40, 110))
    e = hre.find_entry(sd, {**P, 'candles': 'normal'})
    assert e['signal'] > 10 and e['stop'] > 98                                                           # a later candle's signal and stop


def test_the_stop_trading_before_the_entry_cancels_it_too():
    sd = day_of((5, 102), (5, 98), (5, 104), (2, 97), (3, 103), (30, 103.5), (30, 112))
    e = hre.find_entry(sd, {**P, 'candles': 'normal'})
    assert e['signal'] > 10


def _exit(sd, e=None, target=0.0, trail='step', sq='15:15'):
    e = e or {'m': 20, 'px': 100.0, 'stop': 98.0, 'long': True, 'high': 0, 'low': 0, 'signal': 10, 'confirm': 19}
    return hre.Exits(sd, e, sq).exit(target, trail)


def test_the_stop_steps_up_one_r_at_a_time():
    sd = day_of((20, 100), (30, 105), (60, 90))                      # 2.5 R up, then down
    m, px, why, inside = _exit(sd)
    assert (px, why, inside) == (102.0, 'Trailing stop', True) and sd.bars[2][m] <= 102 < sd.bars[2][m - 1]
    assert _exit(sd, trail='cost')[1:3] == (100.0, 'Stop at cost')
    assert _exit(sd, trail='none')[1:3] == (98.0, 'Stop')
    assert _exit(sd, target=2.0)[1:3] == (104.0, 'Target')
    assert _exit(day_of((20, 100), (300, 101)))[1:3] == (101.0, 'Square-off')


def test_a_stop_is_not_moved_by_the_minute_that_hits_it_and_gaps_fill_at_the_open():
    sd = day_of((20, 100), (300, 100))
    sd.bars[:, 25] = 100, 102.5, 99.5, 100                           # +1.25 R and back in one minute: cost rests from the next
    assert _exit(sd)[0] == 26
    sd.bars[:, 25] = 100, 100, 97, 99
    assert _exit(sd)[:3] == (25, 98.0, 'Stop')
    sd.bars[:, 25] = 96, 97, 95, 96
    assert _exit(sd) == (25, 96.0, 'Stop', False)
    sd.bars[:, 25] = 100, 105, 97, 99                                # touches both: the stop
    assert _exit(sd, target=2.0)[2] == 'Stop'
    sd.bars[:, 25] = 105, 106, 104, 105
    assert _exit(sd, target=2.0) == (25, 105.0, 'Target', False)


def test_the_two_candle_stop_uses_closed_candles_and_never_falls_under_cost():
    sd = day_of((20, 100), (30, 110), (5, 107), (60, 90))
    m, px, why, _ = _exit(sd, trail='two_ha')
    lows = sd.candles('ha')[1][2]
    assert why == 'Trailing stop' and px >= 100 and px == pytest.approx(max(min(lows[j - 1], lows[j - 2]) for j in range(6, m // 5 + 1)))


def _frame(days, seed):
    rng, out = random.Random(seed), []
    px = 1000.0
    for d in days:
        px *= 1 + rng.uniform(-0.03, 0.03)
        rows = []
        for _ in range(375):
            o = px
            px *= 1 + rng.gauss(0, 0.0012)
            hi, lo = max(o, px) * (1 + abs(rng.gauss(0, 0.0004))), min(o, px) * (1 - abs(rng.gauss(0, 0.0004)))
            rows.append((round(o, 2), round(hi, 2), round(lo, 2), round(px, 2)))
        out.append(pd.DataFrame(rows, columns=['open', 'high', 'low', 'close'], index=pd.date_range(f'{d} 09:15', periods=375, freq='min')))
    return pd.concat(out)


DAYS = [d.strftime('%Y-%m-%d') for d in pd.bdate_range('2026-09-01', periods=30)]
NAMES = ['AAA', 'BBB', 'CCC', 'DDD', 'EEE']


@pytest.fixture(scope='module')
def frames():
    return {s: _frame(DAYS, i) for i, s in enumerate(NAMES)}


@pytest.fixture(scope='module')
def reader(frames):
    return lambda s, a, b: frames[s].loc[a:b] if s in frames else None


def test_the_movers_are_the_furthest_from_yesterdays_close(frames, reader):
    p = hre.prepare(NAMES + ['ZZZ'], DAYS[1], DAYS[-1], 2, read=reader)
    assert p.no_data == ['ZZZ'] and p.sessions == DAYS[1:]
    for i, d in enumerate(DAYS[1:], 1):
        gap = {s: frames[s].loc[f'{d} 09:15', 'open'] / frames[s].loc[f'{DAYS[i - 1]} 15:29', 'close'] - 1 for s in NAMES}
        want = sorted(NAMES, key=lambda s: -abs(gap[s]))[:2]
        got = [sd for sd in p.days if sd.day == d]
        assert [sd.symbol for sd in got] == want and [sd.rank for sd in got] == [1, 2]
    again = hre.prepare(NAMES[::-1], DAYS[1], DAYS[-1], 2, read=reader)
    assert [(s.day, s.symbol) for s in again.days] == [(s.day, s.symbol) for s in p.days]


GRID = dict(range_min=(10, 15), entry_until=('12:00', '15:00'), max_risk_pct=(0.0, 0.6), target_r=(0.0, 2.0), top_n=(1, 3))


def test_every_sweep_row_is_the_run_of_its_settings(reader):
    p = hre.prepare(NAMES, DAYS[1], DAYS[-1], 3, read=reader)
    res = hre.sweep(p, {'buffer_pct': 0.04}, {s: 50 for s in NAMES}, grid=GRID, min_trades=8, keep=30)
    assert res['combos'] == 2 * 2 * 2 * 3 * 2 * 2 * 2 * 2 * 4 and len(res['rows']) >= 30
    for r in res['rows']:
        want = hre.run(p, {'buffer_pct': 0.04, **{k: r[k] for k in hre.SWEPT}})
        # Settings with the same entry share one walk, so a board trade may name another setting's range for the same order.
        same = lambda ts: [{k: v for k, v in t.items() if k not in ('range_high', 'range_low', 'signal_candle', 'confirm_candle')} for t in ts]
        assert same(r['_trades']) == same(want) and r['trades'] == len(want)
        net = 0
        for t in want:
            a, b = t['entry_price'] * 50, t['exit_price'] * 50
            net += round(round(t['pnl'] * 50, 2) - hre.futures_charges(*((a, b) if t['type'] == 'Long' else (b, a))), 2)
        assert r['net'] == pytest.approx(net, abs=0.02) and r['h1'] + r['h2'] == pytest.approx(net, abs=0.02)
        assert r['targets'] + r['stops'] + r['trailed'] + r['time_exits'] == r['trades']


# ── The routes ──
def _client(monkeypatch, reader, market=False):
    from route_app import build_route_app
    from trading_app.app.routes import api
    from trading_app.service import cpr_option_service as cos
    app = build_route_app()
    app.config.update(TESTING=True, SECRET_KEY='t')
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(api, '_fno_lot_sizes', lambda: {**{s: 50 for s in NAMES}, 'BBB': 75, 'NIFTY': 65})
    monkeypatch.setattr(api, '_ict_top_up', lambda *a: [])
    monkeypatch.setattr(api, '_sc_option_leg_cap', lambda: api._SC_OPTION_LEGS_MARKET if market else 3000)
    monkeypatch.setattr(cos, 'stock_spec', lambda s: {'lot': 50} if s != 'DDD' else None)     # DDD: off the saved list; BBB's there is old
    monkeypatch.setattr(ice, 'read_store', lambda s, a, b: None)
    real = hre.prepare
    monkeypatch.setattr(hre, 'prepare', lambda *a, **k: real(*a, **{**k, 'read': reader}))
    monkeypatch.setattr(hre, 'SWEEP_GRID', {**hre.SWEEP_GRID, **GRID})
    monkeypatch.setattr(hre, 'MIN_TRADES', 8)
    monkeypatch.setattr(hre.sweep, '__defaults__', (*hre.sweep.__defaults__[:-1], 8))
    monkeypatch.setattr(api, '_HRB_MIN_PRICED', 5)
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(username='t', user_authenticated=True, authenticated=True)
    return c


@pytest.fixture
def asked(monkeypatch):
    """A stand-in for the option pricing: CCC has no prices, BBB's are not saved until they are fetched."""
    from trading_app.Backtest import st_bb_rsi_engine as sbr
    calls = []

    def attach(sym, trades, premium, bar, **kw):
        calls.append((sym, premium, kw['cache_only'], len(trades)))
        cold = sym == 'BBB' and kw['cache_only'] and not any(c[0] == 'BBB' and not c[2] for c in calls)
        if sym == 'CCC' or cold:
            return [], {'lot': 65, 'not_cached': list(range(len(trades))) if cold else []}
        out = []
        for t in trades:
            pnl = round(t['pnl'] / 2, 2)
            out.append({**t, 'index_pnl': t['pnl'], 'entry_premium': 40.0, 'exit_premium': round(40 + pnl, 2), 'pnl': pnl, 'strike': 1000,
                        'option_type': 'CE' if t['type'] == 'Long' else 'PE', 'expiry': '2026-10-27'})
        return out, {'lot': 65, 'not_cached': []}
    monkeypatch.setattr(sbr, 'attach_option_legs', attach)
    return calls


def _go(c, url, **body):
    r = c.post(url, json={'start_date': DAYS[1], 'end_date': DAYS[-1], **body}).get_json()
    assert r.get('success'), r
    for _ in range(600):
        d = c.get(f"/api/backtest/triple-supertrend/status/{r['task_id']}").get_json()
        if d['status'] != 'running':
            assert d['status'] == 'complete', d
            return d
        time.sleep(0.05)
    raise AssertionError('did not finish')


RUN, OPT = '/api/backtest/range-break-ha', '/api/backtest/range-break-ha/optimise'


@pytest.mark.parametrize('options', [True, False])
def test_backtest_of_a_board_row_shows_the_rows_figures(monkeypatch, reader, asked, options):
    c = _client(monkeypatch, reader)
    board = _go(c, OPT, price_options=options)
    assert board['rows'] and board['meta']['movers'] and not any('_trades' in r for r in board['rows'] + [board['star']])
    for r in [board['star']] + board['rows'][:6]:
        got = _go(c, RUN, price_options=options, **{k: r[k] for k in hre.SWEPT})
        s = got['summary']
        assert (r['trades'], r['win'], r['pf'], r['dd']) == (s['total_trades'], s['win_rate'], s['profit_factor_rupees'], -s['max_drawdown_rupees'])
        assert r['net'] == pytest.approx(s['total_pnl_rupees'], abs=0.02) and r['score'] == s['score']
        ev = sorted([(t['entry_time'], 1, t['capital']) for t in got['trades']] + [(t['exit_time'], 0, -t['capital']) for t in got['trades']])
        most = max(sum(c for _t, _o, c in ev[:i + 1]) for i in range(len(ev)))
        assert r['cap_peak'] == pytest.approx(most * (1 if options else 0.2), abs=1)         # Capital ₹ = this + max drawdown
        assert (r['targets'], r['stops'], r['trailed'], r['time_exits']) == (s['targets'], s['stops'], s['trailed'], s['time_exits'])


def test_unpriced_trades_are_left_out_and_counted_and_market_hours_ask_for_nothing(monkeypatch, reader, asked):
    c = _client(monkeypatch, reader)
    got = _go(c, RUN)
    assert {t['symbol'] for t in got['trades']} <= set(NAMES) - {'CCC'} and any(t['symbol'] == 'BBB' for t in got['trades'])
    assert 'no option price' in got['summary']['warning'] and 'not read yet' not in got['summary']['warning']
    assert all(p is None for _s, p, _c, _n in asked) and not any(not co for s, _p, co, _n in asked if s != 'BBB')
    asked.clear()
    got = _go(_client(monkeypatch, reader, market=True), RUN)
    assert all(co for _s, _p, co, _n in asked) and 'after 15:45' in got['summary']['warning']
    assert not any(t['symbol'] == 'BBB' for t in got['trades'])


def test_my_list_trades_every_name_and_a_wrong_form_is_refused(monkeypatch, reader, asked):
    c = _client(monkeypatch, reader)
    got = _go(c, RUN, stocks='list', symbols='aaa, bbb, ddd', price_options=False)
    assert {t['symbol'] for t in got['trades']} == {'AAA', 'BBB', 'DDD'} and got['summary']['pnl_basis'] == 'stock'
    assert {t['qty'] for t in got['trades']} == {50}
    for bad in ({'stocks': 'list', 'symbols': 'NOPE'}, {'stocks': 'list', 'symbols': ''}, {'range_min': 7}, {'trail': 'x'}, {'confirm': 'yes'},
                {'buffer_pct': 'nan'}, {'top_n': 0}, {'entry_until': '15:20'}, {'lots': 28}, {'start_date': '2027-01-01'}, {'direction': 'up'}):
        r = c.post(RUN, json={'start_date': DAYS[1], 'end_date': DAYS[-1], **bad})
        assert r.status_code == 400 and r.get_json()['error'], bad


def test_the_option_board_ranks_rows_with_few_prices_last(monkeypatch, reader, asked):
    from trading_app.app.routes import api
    c = _client(monkeypatch, reader)
    monkeypatch.setattr(api, '_HRB_MIN_PRICED', 12)
    rows = _go(c, OPT)['rows']
    keys = [(r['trades'] < 12, -r['score'], -r['net']) for r in rows]
    assert keys == sorted(keys) and all(r['found'] >= r['trades'] for r in rows)


def test_the_page_carries_the_form_and_sends_what_the_route_reads():
    root = os.path.join(os.path.dirname(__file__), '..')
    html = open(os.path.join(root, 'templates/backtest.html'), encoding='utf-8').read()
    js = open(os.path.join(root, 'static/js/backtest.js'), encoding='utf-8').read()
    assert html.count('value="range_break_ha"') == 1
    assert '<option value="mine" selected>' in html and '<option value="range_break_ha" selected>' in html      # the page opens on it
    assert "'overnight', true" not in js
    body = js[js.index('function hrbPayload()'):js.index('function hrbStocksChanged()')]
    for k in (*hre.DEFAULTS, 'stocks', 'symbols', 'price_options', 'lots'):
        assert f'{k}:' in body, k
    for i in set(__import__('re').findall(r"v\('(hrb\w+)'", body)) | {'hrbOptions', 'hrbOptimisePanel', 'hrbOptGrid'}:
        assert f'id="{i}"' in html, i
