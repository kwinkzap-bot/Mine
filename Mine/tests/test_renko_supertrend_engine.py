"""🧱 Renko SuperTrend (Backtest/renko_supertrend_engine.py and its two routes) on synthetic minutes."""
import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import renko_supertrend_engine as rse

START, END = '2026-02-02', '2026-04-30'


@pytest.fixture(scope='module')
def minutes():
    """A wandering index: 85 sessions of 1-minute bars."""
    rng = np.random.default_rng(7)
    idx = pd.DatetimeIndex(np.concatenate([pd.date_range(f'{d:%Y-%m-%d} 09:15', periods=375, freq='1min').values
                                           for d in pd.bdate_range('2026-01-02', '2026-04-30')]))
    c = 25000 + np.cumsum(rng.normal(0, 7, len(idx)))
    o = np.concatenate(([c[0]], c[:-1]))
    return pd.DataFrame({'open': o, 'high': np.maximum(o, c) + 2, 'low': np.minimum(o, c) - 2, 'close': c}, index=idx)


def _prep(minutes, mins=5):
    a = pd.Timedelta(hours=9, minutes=15)
    bars = minutes.groupby((minutes.index - a).floor(f'{mins}min') + a).agg(
        open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'))
    return rse.Prep(bars, minutes, mins)


@pytest.fixture(scope='module')
def prep(minutes):
    return _prep(minutes)


def test_a_turn_takes_two_bricks():
    closes = np.array([100., 109, 110, 135, 121, 111, 110, 100, 110, 120.])
    o, c, n = rse.build_bricks(closes, np.full(len(closes), 10.))
    assert list(zip(o, c)) == [(100, 110), (110, 120), (120, 130), (120, 110), (110, 100), (110, 120)]
    assert n.tolist() == [0, 0, 1, 3, 3, 3, 4, 5, 5, 6]      # 121 and 111 are not two bricks under 130


def test_brick_size_is_known_before_the_day(prep):
    sizes = prep.sizes(0.1, 'pct')
    for d in range(1, 5):
        day = np.nonzero(prep.day == d)[0]
        assert np.allclose(sizes[day], prep.c[day[0] - 1] * 0.001)
    assert set(prep.sizes(25, 'pts')) == {25.0}


@pytest.mark.parametrize('params', [{}, {'entry_rule': 'trend', 'exit_bricks': 2, 'max_trades': 5},
                                    {'target_bricks': 3, 'st_mult': 1.5, 'max_trades': 5},
                                    {'entry_rule': 'trend', 'day_range': True, 'max_trades': 5},
                                    {'entry_rule': 'trend', 'max_adx': 25, 'fresh': True, 'max_trades': 5}])
def test_nothing_is_read_from_the_future(minutes, params):
    """Cutting the candles after a day leaves every earlier trade as it was."""
    full = rse.run(_prep(minutes), START, '2026-03-31', **params)
    cut = rse.run(_prep(minutes[minutes.index < '2026-04-01']), START, '2026-03-31', **params)
    assert len(full) > 5 and full == cut


def test_the_trades_follow_the_rule(prep):
    p = {**rse.DEFAULTS, 'entry_rule': 'trend', 'exit_bricks': 2, 'target_bricks': 4.0, 'max_trades': 20}
    trades = rse.run(prep, START, END, **p)
    s, free, reasons = prep.state(p), '', set()
    for t in trades:
        side = 1 if t['type'] == 'Long' else -1
        i = prep.idx.get_loc(pd.Timestamp(t['signal_date']))
        assert s['dir'][i] == side == s['colour'][i]
        assert s['dir'][i - 1] == -side or s['colour'][i - 1] == -side
        assert t['entry_price'] == round(prep.c[i], 2) and t['entry_time'][:10] == t['exit_time'][:10]
        assert '09:20' <= t['entry_time'][11:16] <= '14:30' and t['exit_time'][11:16] <= '15:15'
        assert t['entry_time'] >= free
        free = t['exit_time']
        reasons.add(t['exit_reason'])
        if t['exit_reason'] == 'Target':
            assert t['pnl'] == pytest.approx(4 * t['brick_points'], abs=0.05) and t['intrabar_exit']
            continue
        k = prep.idx.get_loc(pd.Timestamp(t['exit_time']) - prep.step)
        assert t['exit_price'] == round(prep.c[k], 2)
        hit = [s['dir'][j] == -side or (s['colour'][j] == -side and s['run'][j] >= 2) for j in range(i + 1, k + 1)]
        assert not any(hit[:-1]) and hit[-1] == (not t['exit_reason'].startswith('Square-off'))
    assert {'Target', 'Brick reversal', 'Square-off 15:15'} <= reasons


def test_a_turn_closes_one_trade_and_opens_the_other(prep):
    trades = rse.run(prep, START, END, st_mult=1.5, max_trades=20)
    turned = [(a, b) for a, b in zip(trades, trades[1:]) if a['exit_time'] == b['entry_time']]
    assert turned and all(a['type'] != b['type'] and a['exit_price'] == b['entry_price'] for a, b in turned)


def test_direction_and_daily_limit(prep):
    assert {t['direction'] for t in rse.run(prep, START, END, direction='sell')} == {'SELL'}
    per_day = pd.Series([t['entry_time'][:10] for t in rse.run(prep, START, END, st_mult=1.5, max_trades=2)]).value_counts()
    assert per_day.max() == 2


def test_an_event_window_is_set_aside_and_holds_no_slot(prep):
    free = rse.run(prep, START, END, max_trades=1, st_mult=1.5)
    first = free[0]['entry_time']
    ev = {'label': 'RBI', 'date': first[:10], 'start': '10:00', 'end': '10:15', 'from': '09:00', 'until': '10:45'}
    out = []
    got = rse.run(prep, START, END, out, lambda s: ev if s == first else None, max_trades=1, st_mult=1.5)
    assert [t['entry_time'] for t in out] == [first] and out[0]['event_blackout']
    assert first not in {t['entry_time'] for t in got}


def test_entry_filters(minutes, prep):
    p = {'entry_rule': 'trend', 'st_mult': 1.5, 'max_trades': 20}
    days = minutes.groupby(minutes.index.normalize()).agg({'high': 'max', 'low': 'min', 'close': 'last'})
    prev, gap = days.shift(1), (days['close'] - days['close'].ewm(span=5).mean()).shift(1)
    sign = lambda t: 1 if t['type'] == 'Long' else -1
    day = lambda t: pd.Timestamp(t['entry_time'][:10])
    beyond = rse.run(prep, START, END, **p, day_range=True)
    assert len(beyond) > 10
    assert all(t['entry_price'] > prev['high'][day(t)] if sign(t) > 0 else t['entry_price'] < prev['low'][day(t)] for t in beyond)
    fresh = rse.run(prep, START, END, **p, fresh=True)
    assert len(fresh) > 10 and all(gap[day(t)] * sign(t) < 0 for t in fresh)
    calm = rse.run(prep, START, END, **p, max_adx=20)
    at = {str(a + pd.Timedelta(minutes=5)): x for a, x in zip(prep.idx, prep.filters()['adx'])}
    assert 10 < len(calm) < len(rse.run(prep, START, END, **p)) and all(at[t['entry_time']] < 20 for t in calm)


def test_the_shortlist_is_not_one_setting_many_times(prep, monkeypatch):
    monkeypatch.setattr(rse, 'MIN_TRADES', 15)
    rows, _n = rse.sweep(prep, START, END, {})
    fam = [tuple(r['d'][k] for k in rse.SWEPT if k not in ('exit_bricks', 'target_bricks', 'max_trades')) for r in rows]
    assert len(rows) == 15 and max(fam.count(f) for f in fam) <= rse.FAMILY


def test_every_board_row_is_the_backtest_of_its_settings(prep, monkeypatch):
    monkeypatch.setattr(rse, 'SWEEP_GRID', {**rse.SWEEP_GRID, 'brick': (0.1, 0.2), 'st': ((10, 1.5), (10, 3.0))})
    monkeypatch.setattr(rse, 'MIN_TRADES', 15)
    rows, tried = rse.sweep(prep, START, END, {'entry_end': '14:00'}, top=40)
    assert tried == len(rse.combos()) and len(rows) >= 25
    for r in rows:
        # the row shows its middle brick start, and that start's figures are the backtest's
        got = [rse.score([t['pnl'] - t['entry_price'] * rse.COST_PCT / 100
                          for t in rse.run(prep, START, END, entry_end='14:00', shift=x, **r['d'])]) for x in rse.SHIFTS]
        assert all(g['trades'] >= 15 for g in got)
        assert sorted(g['score'] for g in got)[2] == pytest.approx(r['points']['score'], abs=0.02)
        assert any(g['trades'] == r['points']['trades'] and g['net'] == pytest.approx(r['points']['net'], abs=1.5) for g in got)


def test_the_brick_start_moves_every_brick_by_a_fifth():
    closes, sizes = np.array([100.0, 104.0, 111.0, 125.0, 96.0]), np.full(5, 10.0)
    for shift in rse.SHIFTS:
        bo, bc, _n = rse.build_bricks(closes, sizes, shift)
        assert bo[0] == 100 + 2 * shift and np.allclose((np.append(bo, bc) - bo[0]) % 10, 0)
    assert rse.middle([5, 1, 9, 3, 7]) == 0 and rse.middle([1.0] * 5) in range(5)


# ── the routes, with the candles and the option prices stubbed ──

@pytest.fixture
def client(minutes, monkeypatch):
    from route_app import build_route_app
    from trading_app.app.routes import api
    from trading_app.Backtest import st_bb_rsi_engine as sbr

    def legs(symbol, trades, premium=250, bar=5, progress=None, cache_only=False, sl_pct=0, be_pct=0, lock_pct=0, alt_exits=None, **_kw):
        """Half the index move as premium; entries before April are not in the cache."""
        got = [dict(t, index_pnl=t['pnl'], pnl=round(t['pnl'] / 2, 2), entry_premium=250.0, exit_premium=250 + t['pnl'] / 2)
               for t in trades if not (cache_only and t['entry_time'] < '2026-04')]
        # stand-in exits: a trade ending under its stop left at the stop; a small loser had been up and left at the lock
        def points(t, sl, be, lock):
            end = (t['exit_premium'] / 250 - 1) * 100
            return -2.5 * sl if sl and end < -sl else 2.5 * lock if be and -be < end < 0 else None
        for t in got:
            if alt_exits:
                alt = [points(t, sl, *(be or (0, 0))) for sl, _tg, *be in alt_exits]
                t['alt_exits'] = [None if x is None else {'exit': 250 + x, 'time': '15:29', 'kind': 'Stop Loss' if x < 0 else 'Trailing SL'} for x in alt]
            hit = points(t, sl_pct, be_pct, lock_pct)
            if hit is not None:
                t['pnl'] = hit
        have = {t['_k'] for t in got}
        return got, {'lot': 65, 'unpriced': len(trades) - len(got), 'not_cached': [n for n, t in enumerate(trades) if t['_k'] not in have]}
    monkeypatch.setattr(sbr, 'attach_option_legs', legs)
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda: object())
    monkeypatch.setattr(api, '_sp_instrument_token', lambda *_a: 'x')
    monkeypatch.setattr(api, '_sbr_load_minutes', lambda *_a, **_k: (minutes, 0))
    app = build_route_app()
    app.secret_key = 'test'
    app.before_request_funcs = {}
    c = app.test_client()
    with c.session_transaction() as s:
        s['username'] = s['user_id'] = 'Mine'
        s['user_authenticated'] = True
    return c


def _finish(client, url, **body):
    import time
    r = client.post(url, json={'start_date': START, 'end_date': END, 'st_mult': 1.5, **body}).get_json()
    assert r and r.get('task_id'), r
    for _ in range(600):
        d = client.get(f"/api/backtest/triple-supertrend/status/{r['task_id']}").get_json()
        if d.get('status') != 'running':
            assert d['success'], d
            return d
        time.sleep(0.05)
    raise AssertionError('never finished')


def test_the_board_and_backtest_agree(client, monkeypatch):
    monkeypatch.setattr(rse, 'SWEEP_GRID', {**rse.SWEEP_GRID, 'brick': (0.1,), 'st': ((10, 1.5),), 'direction': ('both',)})
    monkeypatch.setattr(rse, 'PREMIUM_EXITS', ((4.0, 0.0, 0.0), (8.0, 0.0, 0.0), (4.0, 4.0, 1.0)))
    from trading_app.app.routes import api
    monkeypatch.setattr(api, '_sc_option_leg_cap', lambda: 10 ** 6)
    board = _finish(client, '/api/backtest/renko-supertrend/optimise', sl_pct=12)
    assert board['star']['shift'] == 0 and all(r['score_lo'] <= r['score'] <= r['score_hi'] and r['net_lo'] <= r['net'] <= r['net_hi']
                                               for r in [board['star'], *board['rows']])
    assert len({r['shift'] for r in board['rows']}) > 1
    assert board['star']['sl_pct'] == 12 and {r['sl_pct'] for r in board['rows']} - {12}
    assert all(r['sl_pct'] > 0 for r in board['rows']) and any(r['be_pct'] for r in board['rows'])
    assert board['rows'] and board['star'] and board['meta']['unpriced'] == 0
    for r in [board['star'], *board['rows'][:4]]:
        s = _finish(client, '/api/backtest/renko-supertrend', timeframe=r['timeframe'],
                    **{k: r[k] for k in (*rse.SWEPT, 'brick_unit', 'shift', 'vote', 'sl_pct', 'be_pct', 'lock_pct')})['summary']
        assert s['total_trades'] == r['trades'] and s['pnl_basis'] == 'option'
        assert s['win_rate'] == pytest.approx(r['win'], abs=0.1)
        assert s['total_pnl_rupees'] == pytest.approx(r['net'], abs=2)
        assert s['max_drawdown_rupees'] == pytest.approx(r['dd'], abs=2)
        # the trades the Combined popup merges are the row's own: their net is the row's
        assert len(r['book']) == r['trades'] and sum(e[9] for e in r['book']) == pytest.approx(r['net'], abs=r['trades'])
        assert all(e[8] - e[9] == pytest.approx(103, abs=1) and e[0] <= e[1] for e in r['book'])


def test_trades_without_option_candles_are_left_out_and_counted(client, monkeypatch):
    from trading_app.app.routes import api
    monkeypatch.setattr(api, '_sc_option_leg_cap', lambda: 3)
    d = _finish(client, '/api/backtest/renko-supertrend')
    left = d['summary']['signals'] - len(d['trades'])
    assert left > 0 and d['summary']['warning'].startswith(f'{left} of ') and 'run it again' in d['summary']['warning']


@pytest.mark.parametrize('body, word', [({'timeframe': 'day'}, 'Timeframe'), ({'entry_start': '15:00'}, 'Entries'),
                                        ({'start_date': '2026-05-01'}, 'From'), ({'brick': 'x'}, 'convert')])
def test_bad_input_is_refused(client, body, word):
    r = client.post('/api/backtest/renko-supertrend', json={'start_date': START, 'end_date': END, **body})
    assert r.status_code == 400 and word in r.get_json()['error']


def test_the_profit_lock_on_the_premium():
    from trading_app.service.cpr_option_service import _premium_stop
    bar = lambda t, o, h, l, c: {'time': t, 'open': o, 'high': h, 'low': l, 'close': c}
    bars = [bar('10:00', 100, 130, 70, 100), bar('10:01', 100, 119, 99, 118), bar('10:02', 118, 121, 90, 120),
            bar('10:03', 120, 122, 110, 111), bar('10:04', 111, 112, 101, 102), bar('10:05', 99, 99, 60, 61)]
    stop = lambda **k: _premium_stop(bars, 100.0, '10:00', k.pop('out', '15:14'), k.pop('sl', 25.0), 0.0, 0.0, **k)
    # up 20 % at 10:02: locked from the NEXT bar on, so that bar's own low (90) does not sell; 10:04 trades through 103
    assert stop(be_pct=20, lock_pct=3) == {'price': 103.0, 'time': '10:04', 'kind': 'Trailing SL'}
    assert stop(be_pct=20, lock_pct=0)['price'] == 99                      # opened under the lock: the open
    assert stop(be_pct=30, lock_pct=3) == stop() == {'price': 75.0, 'time': '10:05', 'kind': 'Stop Loss'}
    assert stop(sl=0.0, be_pct=20, lock_pct=3)['price'] == 103 and stop(sl=0.0) is None
    assert stop(be_pct=20, lock_pct=3, out='10:03') is None


def test_the_majority_vote_is_the_middle_of_five_brick_sets(prep):
    p = {**rse.DEFAULTS, 'st_mult': 1.5}
    one = [prep.state({**p, 'shift': s}) for s in rse.SHIFTS]
    got = prep.state({**p, 'vote': True})
    up = sum((x['dir'] == 1).astype(int) for x in one)
    down = sum((x['dir'] == -1).astype(int) for x in one)
    assert ((got['dir'] == 1) == (up >= 3)).all() and ((got['dir'] == -1) == (down >= 3)).all()
    assert ((got['colour'] == -1) & (got['run'] >= 2) == (sum(((x['colour'] == -1) & (x['run'] >= 2)).astype(int) for x in one) >= 3)).all()
    assert any((got['dir'] != x['dir']).any() for x in one)


def test_a_board_short_of_option_prices_finishes_whole_rows_and_lists_the_rest_last(client, monkeypatch):
    """ABB, 2026-12-20: 31 of a row's 76 trades were priced, it ranked first, and BACKTEST then showed all 76."""
    from trading_app.app.routes import api
    from trading_app.Backtest import st_bb_rsi_engine as sbr
    monkeypatch.setattr(rse, 'SWEEP_GRID', {**rse.SWEEP_GRID, 'brick': (0.1,), 'st': ((10, 1.5),), 'direction': ('both',)})
    saved, read = set(), sbr.attach_option_legs

    def legs(symbol, trades, premium=250, bar=5, progress=None, cache_only=False, **kw):
        """Nothing is saved at the start; what is fetched stays saved."""
        if not cache_only:
            saved.update(rse.trade_key(t) for t in trades)
        ok = [n for n, t in enumerate(trades) if rse.trade_key(t) in saved]
        got, inf = read(symbol, [trades[n] for n in ok], premium, bar, progress, **kw)
        return got, {**inf, 'unpriced': len(trades) - len(got), 'not_cached': [n for n in range(len(trades)) if n not in ok]}
    monkeypatch.setattr(sbr, 'attach_option_legs', legs)
    monkeypatch.setattr(api, '_sc_option_leg_cap', lambda: 250)
    rows = _finish(client, '/api/backtest/renko-supertrend/optimise')['rows']
    waiting = [r['pending'] > 0 for r in rows]
    assert not waiting[0] and waiting[-1] and waiting == sorted(waiting)
    assert all(r['cover'] == 1 for r in rows if not r['pending'])
    s = _finish(client, '/api/backtest/renko-supertrend', timeframe=rows[0]['timeframe'],
                **{k: rows[0][k] for k in (*rse.SWEPT, 'brick_unit', 'shift', 'vote', 'sl_pct', 'be_pct', 'lock_pct')})['summary']
    assert s['total_trades'] == rows[0]['trades'] and s['total_pnl_rupees'] == pytest.approx(rows[0]['net'], abs=2)


def test_the_fast_supertrend_is_the_shared_one():
    from trading_app.Backtest.st_bb_rsi_engine import supertrend
    c = 25000 + np.cumsum(np.random.default_rng(3).choice([-25.0, 25.0], 3000))
    hi, lo = c + np.random.default_rng(4).random(3000) * 25, c - 25
    for n, mult in ((10, 3.0), (7, 2.0), (14, 1.5)):
        for size in (3000, n, n - 1, 1):
            a, b = supertrend(hi[:size], lo[:size], c[:size], n, mult), rse._supertrend(hi[:size], lo[:size], c[:size], n, mult)
            assert np.array_equal(a[0], b[0], equal_nan=True) and np.array_equal(a[1], b[1])
