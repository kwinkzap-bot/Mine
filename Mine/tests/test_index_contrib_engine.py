"""🧮 Index Contribution Top 5 backtest (Backtest/index_contrib_engine.py + POST /api/backtest/index-contrib).

Synthetic: an index built as Σ k·P of three stocks, so the weight fit, the side, the picks, the break entry and every
exit are known in advance. Nothing here reads the real store, Breeze or a broker."""
import time

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import index_contrib_engine as ice

K = {'AAA': 2.0, 'BBB': 1.0, 'CCC': 0.5}
AT930 = {'decide_at': '09:29', 'ref': 'after', 'exit_on': 'stock', 'sl_pct': 0.5, 'target_pct': 1.0, 'refit': 'month'}
# 'decide_at' includes that minute's close (stockmojo's reading at HH:MM): '09:29' = decided at 09:30:00.
# ↑ the first version: 09:30, first candle after, SL / target on the stock. Defaults since: 09:20, the 09:15 candle, premium.
FIT_DAYS = ['2026-01-26', '2026-01-27', '2026-01-28', '2026-01-29']
DAY = '2026-02-02'


def _frame(day, closes, highs=None, lows=None, opens=None):
    idx = pd.date_range(f'{day} 09:15', periods=len(closes), freq='1min')
    c = np.asarray(closes, float)
    o = np.asarray(opens if opens is not None else np.r_[c[0], c[:-1]], float)
    h = np.asarray(highs if highs is not None else np.maximum(o, c) + 0.05, float)
    l = np.asarray(lows if lows is not None else np.minimum(o, c) - 0.05, float)
    return pd.DataFrame({'open': o, 'high': h, 'low': l, 'close': c}, index=idx)


def _trade_day_series():
    """AAA climbs to 09:29 (+10), then a flat 09:30-09:34 candle (high 1010.5), breaks it at 09:36 and runs to +1 %.
    BBB falls 2, CCC rises 2 — green clearly on top (AAA 20 + CCC 1 vs BBB 2)."""
    a = np.r_[np.linspace(1000, 1010, 15), np.full(5, 1010.0), np.linspace(1010.6, 1025, 20), np.full(335, 1025.0)]
    b = np.r_[np.linspace(500, 498, 15), np.full(360, 498.0)]
    c = np.r_[np.linspace(200, 202, 15), np.full(360, 202.0)]
    return {'AAA': a, 'BBB': b, 'CCC': c}


def _bars():
    rng = np.random.default_rng(7)
    out = {s: [] for s in K}
    out['NIFTY'] = []
    for d in FIT_DAYS:
        walks = {s: 100 * (i + 2) + np.cumsum(rng.normal(0, 1, 375)) for i, s in enumerate(K)}
        for s, w in walks.items():
            out[s].append(_frame(d, w))
        out['NIFTY'].append(_frame(d, sum(K[s] * walks[s] for s in K)))
    series = _trade_day_series()
    for s, w in series.items():
        out[s].append(_frame(DAY, w))
    out['NIFTY'].append(_frame(DAY, sum(K[s] * series[s] for s in K)))
    return {s: pd.concat(v) for s, v in out.items()}


BARS = _bars()


def fake_read(sym, a, b):
    df = BARS.get(sym)
    return None if df is None else df.loc[a:pd.Timestamp(b) + pd.Timedelta(days=1)]


def test_the_weights_are_recovered_and_green_on_top_buys_the_top_contributor():
    r = ice.run(list(K), DAY, DAY, {'top_n': 1, **AT930}, read=fake_read)
    fit = r['fits']['2026-02']
    assert fit['r2'] > 0.999 and fit['sessions'] == FIT_DAYS
    day = r['days'][0]
    assert day['side'] == 'long' and [p['symbol'] for p in day['picks']] == ['AAA']
    assert day['green'] == pytest.approx(2 * (series_at('AAA', 14) - series_at('AAA', 0)) + 0.5 * (series_at('CCC', 14) - series_at('CCC', 0)), abs=0.05)
    (t,) = r['trades']
    assert t['symbol'] == 'AAA' and t['direction'] == 'BUY'
    assert t['entry_time'] == f'{DAY} 09:35:00'                    # the 09:35 minute opens past 1010.05: at its open
    assert t['exit_reason'] == 'Target' and t['exit_price'] == pytest.approx(t['entry_price'] * 1.01, abs=0.01)


def series_at(sym, m):
    return _trade_day_series()[sym][m]


def test_the_default_reads_the_side_at_0920_and_breaks_the_0915_candle_in_the_next_one():
    assert ice.DEFAULTS['decide_at'] == '09:20' and ice.DEFAULTS['ref'] == 'open'
    r = ice.run(list(K), DAY, DAY, {'top_n': 1}, read=fake_read)
    day = r['days'][0]
    a = _trade_day_series()['AAA']
    assert day['side'] == 'long' and day['picks'][0]['symbol'] == 'AAA'
    assert ice.DEFAULTS['refit'] == 'week' and '2026-W06' in r['fits']
    assert day['picks'][0]['points'] == pytest.approx(2 * (a[5] - a[0]), abs=0.01)     # the 09:20 minute's close
    (t,) = r['trades']
    hi = max(a[:5]) + 0.05                                                          # the 09:15 candle's high
    # the 09:20 minute already traded above it, but the side is known only at 09:21:00: in at the 09:21 open
    assert t['entry_time'] == f'{DAY} 09:21:00' and t['entry_price'] == pytest.approx(a[5], abs=0.01)
    assert t['ref_high'] == pytest.approx(hi, abs=0.01)


def test_the_09_15_candle_not_broken_by_09_24_is_no_trade():
    f = _day(np.r_[np.full(5, 100.0), [100.0, 99.99, 99.98, 99.99, 100.0], np.linspace(100, 103, 365)])
    assert ice.trade_day(DAY, f, 'long', dict(ice.DEFAULTS)) is None          # it breaks only at 09:25: too late


def test_the_side_needs_its_lead_and_its_direction():
    assert ice.run(list(K), DAY, DAY, {'min_lead': 100, **AT930}, read=fake_read)['trades'] == []
    assert ice.run(list(K), DAY, DAY, {'direction': 'short', **AT930}, read=fake_read)['trades'] == []


def _day(closes, highs=None, lows=None, opens=None):
    df = _frame(DAY, closes, highs, lows, opens)
    return ice.by_day(df)[DAY]


P = {**ice.DEFAULTS, **AT930}


def test_no_break_in_the_next_candle_is_no_trade():
    f = _day(np.full(375, 100.0))
    assert ice.trade_day(DAY, f, 'long', P) is None


def test_a_short_breaks_the_low_and_is_stopped():
    c = np.r_[np.full(20, 100.0), [99.8, 99.7], np.linspace(99.7, 101, 10), np.full(343, 101.0)]
    t = ice.trade_day(DAY, _day(c), 'short', P)
    assert t['direction'] == 'SELL' and t['entry_price'] == pytest.approx(99.95)
    assert t['exit_reason'] == 'Stop' and t['exit_price'] == pytest.approx(99.95 * 1.005, abs=0.01)


def test_a_strong_red_candle_closes_a_long_at_its_close():
    c = np.r_[np.full(20, 100.0), [100.2, 100.3, 100.3, 100.3, 100.3],      # break 09:35, entry candle 09:35-09:39
              [100.3, 100.1, 99.95, 99.9, 99.85], np.full(345, 99.85)]      # 09:40 candle: red, all body
    t = ice.trade_day(DAY, _day(c), 'long', {**P, 'sl_pct': 2})
    assert t['exit_reason'] == 'Strong candle' and t['exit_time'] == f'{DAY} 09:45:00' and t['exit_price'] == 99.85
    t = ice.trade_day(DAY, _day(c), 'long', {**P, 'sl_pct': 2, 'strong_exit': False})
    assert t['exit_reason'] == 'Square-off 15:15'


# ── the route ────────────────────────────────────────────────────────────────
@pytest.fixture
def client(monkeypatch):
    import trading_app.app.routes.api as api
    from trading_app.service import index_contrib as icx
    from trading_app.service import cpr_option_service as cos
    from trading_app.Backtest import st_bb_rsi_engine as sbr
    from route_app import build_route_app
    real_prepare = ice.prepare
    monkeypatch.setattr(ice, 'prepare', lambda *a, **k: real_prepare(*a, **{**k, 'read': fake_read}))
    monkeypatch.setattr(icx, 'constituents', lambda key: [{'symbol': s} for s in K])
    monkeypatch.setattr(ice, 'top_up', lambda *a, **k: {'fetched': [], 'failed': [], 'current': len(K)})   # never Fyers
    monkeypatch.setattr(cos, 'lot_size', lambda s: 100)

    def fake_legs(sym, trades, premium, lots, cache_only=False, **kw):
        return [dict(t, entry_premium=20.0, exit_premium=24.0, pnl=4.0, index_pnl=t['pnl'], strike=1000,
                     option_type='CE' if t['type'] == 'Long' else 'PE', expiry='2026-02-24') for t in trades], {'lot': 100}
    monkeypatch.setattr(sbr, 'attach_option_legs', fake_legs)
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def _finish(client, body):
    start = client.post('/api/backtest/index-contrib', json=body).get_json()
    assert start['success'], start
    for _ in range(200):
        res = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}")
        data = res.get_json()
        if data.get('status') != 'running':
            assert res.status_code == 200, data
            return data
        time.sleep(0.05)
    raise AssertionError('run did not finish')


def test_the_route_books_the_option_in_rupees(client):
    data = _finish(client, {'start_date': DAY, 'end_date': DAY, 'top_n': 1, 'lots': 2, **AT930})
    (t,) = data['trades']
    assert t['symbol'] == 'AAA' and t['qty'] == 200 and t['entry_premium'] == 20.0
    assert t['gross_pnl_rupees'] == 800.0 and t['pnl_rupees'] == 800.0 - t['brokerage']
    # entry / exit are the stock's option: its contract and premiums; the stock's move rides beside them
    assert t['option'] == 'AAA 1000 CE 2026-02-24' and (t['entry_premium'], t['exit_premium']) == (20.0, 24.0)
    assert t['stock_pnl'] == pytest.approx(t['exit_price'] - t['entry_price'], abs=0.01) and t['result'] == 'WIN'
    s = data['summary']
    assert s['pnl_basis'] == 'stock_option' and s['long_days'] == 1 and s['targets'] == 1 and s['multi_symbol']


def test_the_route_on_stock_points_and_its_bad_input(client):
    data = _finish(client, {'start_date': DAY, 'end_date': DAY, 'top_n': 1, 'price_options': False, **AT930})
    assert data['summary']['pnl_basis'] == 'stock' and data['trades'][0]['gross_pnl_rupees'] > 0
    assert client.post('/api/backtest/index-contrib', json={'decide_at': '15:00'}).status_code == 400
    # a premium SL / target needs the option's prices
    assert client.post('/api/backtest/index-contrib', json={'exit_on': 'premium', 'price_options': False}).status_code == 400
    assert client.post('/api/backtest/index-contrib', json={'start_date': '2026-03-01', 'end_date': '2026-02-01'}).status_code == 400


# ── ⚡ Find Best Params ────────────────────────────────────────────────────────
def _many_days():
    """Fifteen trade days of random walks (index = Σ k·P), so every exit path occurs."""
    rng = np.random.default_rng(11)
    days = pd.bdate_range('2026-02-02', periods=15).strftime('%Y-%m-%d')
    bars = {s: [BARS[s]] for s in list(K) + ['NIFTY']}
    for d in days[1:]:
        walks = {s: 100 * (i + 2) + np.cumsum(rng.normal(0, 0.6, 375)) for i, s in enumerate(K)}
        for s, w in walks.items():
            bars[s].append(_frame(d, w, highs=np.r_[w[0], w[:-1]].clip(min=w) + rng.uniform(0, 0.4, 375),
                                  lows=np.r_[w[0], w[:-1]].clip(max=w) - rng.uniform(0, 0.4, 375)))
        bars['NIFTY'].append(_frame(d, sum(K[s] * walks[s] for s in K)))
    bars = {s: pd.concat(v) for s, v in bars.items()}
    return days, (lambda sym, a, b: bars[sym].loc[a:pd.Timestamp(b) + pd.Timedelta(days=1)])


def test_every_sweep_row_is_the_backtest_of_its_settings(monkeypatch):
    monkeypatch.setattr(ice, 'MIN_TRADES', 1)
    days, read = _many_days()
    prep = ice.prepare(list(K), days[0], days[-1], {'exit_on': 'stock'}, read=read, max_n=3)
    grid = dict(top_n=(1, 3), min_lead=(0.0,), direction=('both', 'long'), break_bars=(1, 3), buffer_pct=(0.0, 0.1),
                sl_pct=(0.2, 0.5), rr=(1.0, 2.0), strong=('off', '60/0.1'), square_off=('11:00', '15:15'))
    res = ice.sweep(prep, {s: 10 for s in K}, cost=1.0, grid=grid, keep=10_000)
    assert res['combos'] == len(res['rows']) > 100
    reasons = set()
    for r in res['rows']:
        tr = ice.run(list(K), days[0], days[-1], ice.combo_params(r, prep.params), prep=prep)['trades']
        key = lambda x: (x['symbol'], x['entry_time'], x['exit_time'], round(x['pnl'], 2))
        assert sorted(map(key, tr)) == sorted(map(key, r['_trades']))
        assert r['net'] == pytest.approx(sum(t['pnl'] * 10 - 1.0 for t in tr), abs=0.05 * len(tr) + 0.01)   # trade pnl is rounded
        reasons |= {t['exit_reason'].split(' ')[0] for t in tr}
    assert {'Stop', 'Target', 'Strong', 'Square-off'} <= reasons


def test_the_optimise_route_ranks_on_the_option(client, monkeypatch):
    monkeypatch.setattr(ice, 'MIN_TRADES', 1)
    monkeypatch.setattr(ice, 'SWEEP_GRID', {**ice.SWEEP_GRID, 'top_n': (1, 2), 'min_lead': (0.0,),
                                            'break_bars': (1,), 'buffer_pct': (0.0,), 'sl_pct': (0.5,)})
    data = _finish_url(client, '/api/backtest/index-contrib/optimise',
                       {'start_date': DAY, 'end_date': DAY, **AT930})
    assert data['rows'] and data['star']['star'] and data['meta']['verified'] >= 1
    top = data['rows'][0]
    assert top['basis'] == 'stock_option' and top['opt_trades'] >= 1 and '_trades' not in top and top['cap_peak'] > 0


def _finish_url(client, url, body):
    start = client.post(url, json=body).get_json()
    assert start['success'], start
    for _ in range(400):
        res = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}")
        data = res.get_json()
        if data.get('status') != 'running':
            assert res.status_code == 200, data
            return data
        time.sleep(0.05)
    raise AssertionError('run did not finish')


def test_a_board_row_and_its_backtest_are_the_same_figures(client, monkeypatch):
    """USE → BACKTEST (options off) reads what the board read: trades, win %, net, max DD, PF — with an RBI-day
    window dropping the same entries from both."""
    from trading_app.app.utils import event_blackout as eb
    days, read = _many_days()
    eb.add({'date': days[3], 'start': '09:00', 'end': '10:00', 'resume_after': 30})
    monkeypatch.setattr(ice, 'MIN_TRADES', 1)
    monkeypatch.setattr(ice, 'prepare', lambda *a, **k: _orig_prepare(*a, **{**k, 'read': read}))
    monkeypatch.setattr(ice, 'SWEEP_GRID', {**ice.SWEEP_GRID, 'top_n': (2, 3), 'min_lead': (0.0,), 'direction': ('both',),
                                            'break_bars': (1, 3), 'buffer_pct': (0.0,), 'rr': (2.0,)})
    body = {'start_date': days[0], 'end_date': days[-1], 'price_options': False, 'lots': 2, 'exit_on': 'stock',
            'sl_pct': 0.5, 'target_pct': 1.0}
    board = _finish_url(client, '/api/backtest/index-contrib/optimise', body)
    assert board['rows']
    for r in board['rows'][:6] + [board['star']]:
        p = ice.combo_params(r, {**ice.DEFAULTS, 'exit_on': 'stock'})
        bt = _finish_url(client, '/api/backtest/index-contrib', {**body, **{k: p[k] for k in (
            'top_n', 'min_lead', 'direction', 'break_bars', 'buffer_pct', 'sl_pct', 'target_pct', 'strong_exit',
            'strong_body_pct', 'strong_min_pct', 'square_off')}})
        s = bt['summary']
        assert (s['total_trades'], s['win_rate']) == (r['trades'], r['win'])
        assert s['total_pnl_rupees'] == pytest.approx(r['net'], abs=0.02 * r['trades'] + 0.01)
        assert -s['max_drawdown_rupees'] == pytest.approx(r['dd'], abs=0.02 * r['trades'] + 0.01)
        assert s['profit_factor_rupees'] == pytest.approx(r['pf'], abs=0.011)
        most = max(sum(t['capital'] for t in bt['trades'] if t['entry_time'] <= x['entry_time'] < t['exit_time']) for x in bt['trades'])
        assert r['cap_peak'] == pytest.approx(most * 0.2, rel=0.001)            # stock's own price: a fifth of its value
    excl = [t for t in bt['event_excluded']]
    assert excl and all(str(t.get('entry_time', t.get('date', '')))[:10] == days[3] for t in excl)


_orig_prepare = ice.prepare



# ── SL / target on the option premium (the default since the user's "move to premium") ─────────────────────
def test_the_premium_target_and_stop_on_the_option_bars():
    from trading_app.service.cpr_option_service import _premium_stop
    bars = [{'time': f'09:{m:02d}', 'open': o, 'high': h, 'low': l, 'close': c}
            for m, (o, h, l, c) in zip(range(20, 26), [(20, 20.5, 19.8, 20.2), (20.2, 21, 20, 20.8), (20.8, 24.2, 20.6, 24),
                                                      (24, 24.5, 23, 23.5), (23.5, 23.6, 17, 17.5), (17.5, 18, 17, 17.2)])]
    assert _premium_stop(bars, 20.0, '09:20', '09:25', 10, 0, 0, tgt_pct=20) == {'price': 24.0, 'time': '09:22', 'kind': 'Target'}
    assert _premium_stop(bars, 20.0, '09:20', '09:25', 10, 0, 0, tgt_pct=25)['kind'] == 'Stop Loss'     # 25.0 never; 18.0 at 09:24
    assert _premium_stop(bars, 20.0, '09:20', '09:25', 10, 0, 0) == {'price': 18.0, 'time': '09:24', 'kind': 'Stop Loss'}
    gap = [{'time': '09:21', 'open': 26.0, 'high': 27, 'low': 25.5, 'close': 26}]
    assert _premium_stop(gap, 20.0, '09:20', '09:30', 10, 0, 0, tgt_pct=20)['price'] == 26.0      # opened past it


def _fake_option_legs(sym, trades, premium, bm, calendar=None, index_minutes=None, cache_only=False,
                      sl_pct=0.0, tgt_pct=0.0, alt_exits=None, **kw):
    """legs_at on a synthetic premium: 20 + 0.5 × the stock's move since the fill (a PE mirrors it), walked through
    the real _premium_stop — so the route's premium exits and its board are tested on one honest path."""
    from trading_app.service.cpr_option_service import _premium_stop
    out = []
    for t in trades:
        long = t['type'] == 'Long'
        day = t['entry_time'][:10]
        df = index_minutes.loc[day]
        f = (lambda x: 20 + 0.5 * (x - t['entry_price'])) if long else (lambda x: 20 + 0.5 * (t['entry_price'] - x))
        bars = [{'time': ts.strftime('%H:%M'), 'open': round(f(r.open), 2),
                 'high': round(f(r.high if long else r.low), 2), 'low': round(f(r.low if long else r.high), 2),
                 'close': round(f(r.close), 2)} for ts, r in df.iterrows()]
        t_in, t_out = t['entry_time'][11:16], t['exit_time'][11:16]
        plain = round(f(t['exit_price']), 2)
        x = dict(t, entry_premium=20.0, exit_premium=plain, strike=1000, option_type='CE' if long else 'PE',
                 expiry='2026-02-24', index_pnl=t['pnl'])
        if alt_exits:
            x['exit_plain'] = plain
            x['alt_exits'] = [(lambda h: {'exit': h['price'], 'time': h['time'], 'kind': h['kind']} if h else None)(
                _premium_stop(bars, 20.0, t_in, t_out, a, 0, 0, tgt_pct=b)) for a, b in alt_exits]
        if sl_pct or tgt_pct:
            h = _premium_stop(bars, 20.0, t_in, t_out, sl_pct, 0, 0, tgt_pct=tgt_pct)
            if h:
                x.update(exit_premium=h['price'], exit_reason=h['kind'], exit_time=f"{day} {h['time']}:00")
        x['pnl'] = round(x['exit_premium'] - 20.0, 2)
        out.append(x)
    return out, {'lot': 100}


def test_premium_exits_board_rows_are_what_backtest_books(client, monkeypatch):
    from trading_app.Backtest import st_bb_rsi_engine as sbr
    days, read = _many_days()
    monkeypatch.setattr(sbr, 'attach_option_legs', _fake_option_legs)
    monkeypatch.setattr(ice, 'prepare', lambda *a, **k: _orig_prepare(*a, **{**k, 'read': read}))
    monkeypatch.setattr(ice, 'MIN_TRADES', 1)
    monkeypatch.setattr(ice, 'SWEEP_GRID', {**ice.SWEEP_GRID, 'top_n': (2, 3), 'min_lead': (0.0,), 'direction': ('both',),
                                            'break_bars': (1, 3), 'buffer_pct': (0.0,), 'strong': ('off', '60/0.1')})
    body = {'start_date': days[0], 'end_date': days[-1], 'lots': 1}         # defaults: premium SL 10 % / target 20 %
    board = _finish_url(client, '/api/backtest/index-contrib/optimise', body)
    assert board['meta']['exit_on'] == 'premium' and board['rows'] and board['star']['basis'] == 'premium'
    kinds = set()
    for r in board['rows'][:8] + [board['star']]:
        p = ice.combo_params(r, {**ice.DEFAULTS})
        bt = _finish_url(client, '/api/backtest/index-contrib', {**body, **{k: p[k] for k in (
            'top_n', 'min_lead', 'direction', 'break_bars', 'buffer_pct', 'sl_pct', 'target_pct', 'strong_exit',
            'strong_body_pct', 'strong_min_pct', 'square_off')}})
        s = bt['summary']
        assert s['pnl_basis'] == 'stock_option' and s['exit_on'] == 'premium'
        assert (s['total_trades'], s['win_rate']) == (r['trades'], r['win'])
        assert s['total_pnl_rupees'] == pytest.approx(r['net'], abs=0.01) and -s['max_drawdown_rupees'] == pytest.approx(r['dd'], abs=0.01)
        assert (s['targets'], s['stops']) == (r['targets'], r['stops'])
        kinds |= {t['exit_reason'] for t in bt['trades']}
        assert all(t['sl_price'] is None for t in bt['trades'])           # nothing on the stock's price
    assert {'Target', 'Stop Loss'} <= kinds



def test_a_day_with_a_stock_missing_is_skipped_not_picked_from_a_partial_index():
    days, read = _many_days()
    gone = days[-1]

    def holey(sym, start, end):
        df = read(sym, start, end)
        return df[df.index.strftime('%Y-%m-%d') != gone] if sym == 'BBB' and df is not None else df
    prep = ice.prepare(list(K), days[0], days[-1], AT930, read=holey)
    d = {x['date']: x for x in prep.days}[gone]
    assert d['side'] is None and 'BBB' in d['why']
    assert not [p for p in prep.picks if p[0] == gone]


def test_top_up_fetches_only_the_stale_tail(monkeypatch, tmp_path):
    from trading_app.Backtest import minute_candle_store as store
    import pickle
    monkeypatch.setattr(ice, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(store, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(store, '_mem', {})
    idx = pd.date_range('2026-11-02 09:15', '2026-11-02 15:29', freq='1min')
    old = pd.DataFrame({'open': 1.0, 'high': 1.0, 'low': 1.0, 'close': 1.0, 'volume': 0}, index=idx)
    for s in ('AAA', 'BBB'):
        pickle.dump({'df': old if s == 'AAA' else old.copy(), 'earliest': idx[0], 'updated_at': pd.Timestamp('2026-11-02')},
                    open(tmp_path / f'fyers_{s}.pkl', 'wb'))
    new = pd.date_range('2026-11-03 09:15', '2026-11-03 15:29', freq='1min')
    asked = []

    class Fy:
        def historical_data(self, instrument_token, from_date, to_date, interval, **kw):
            asked.append((instrument_token, from_date, to_date))
            return [{'date': t, 'open': 2, 'high': 2, 'low': 2, 'close': 2, 'volume': 0} for t in new]
    pickle.dump({'df': pd.concat([old, old.rename(index=lambda t: t + pd.Timedelta(days=1))]), 'earliest': idx[0],
                 'updated_at': pd.Timestamp('2026-11-03')}, open(tmp_path / 'fyers_BBB.pkl', 'wb'))
    got = ice.top_up(['AAA', 'BBB'], '2026-11-03', fetcher=Fy(), pace=0)
    assert got == {'fetched': ['AAA'], 'failed': [], 'current': 1}
    assert [a[0] for a in asked] == ['NSE:AAA-EQ']
    assert str(ice.stored_through('AAA'))[:16] == '2026-11-03 15:29'



def test_the_break_window_is_the_candle_after_the_reference_from_the_decision_on():
    assert ice.break_window(5, 6, 5, 1, 360) == (6, 10)          # 09:20 decision (09:21:00): 09:21-09:24
    assert ice.break_window(5, 6, 5, 2, 360) == (6, 15)
    assert ice.break_window(5, 16, 5, 1, 360) == (16, 21)        # a decision past the candle: the next 5 minutes
