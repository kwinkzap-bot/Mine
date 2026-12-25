"""📊 RSI VWAP Logic engine — indicators, touches, side pick, trail and SMA exits, on synthetic minutes."""
import math

from trading_app.Backtest import rsi_vwap_engine as rve


def _mins(start='09:15', end='15:29'):
    a, b = rve._mins(start), rve._mins(end)
    return [rve._hm(m) for m in range(a, b + 1)]


def _rows(prices, vol=100):
    """One 1-minute row per price (flat bar), 09:15 onwards."""
    return [{'time': t, 'open': p, 'high': p, 'low': p, 'close': p, 'volume': vol} for t, p in zip(_mins(), prices)]


def test_rsi_matches_wilder_and_sma():
    close = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    r = rve.rsi(close, 14)
    assert all(math.isnan(x) for x in r[:13])
    assert abs(r[14] - 70.53) < 0.1           # the textbook Wilder example
    s = rve.sma([1, 2, 3, 4, 5, 6, 7], 6)
    assert math.isnan(s[4]) and s[5] == 3.5 and s[6] == 4.5


def test_candles_are_0915_anchored_and_vwap_is_equal_weight_without_volume():
    rows = _rows([100 + i for i in range(12)], vol=0)
    cs = rve.candles(rows, 'd')
    assert [c['time'] for c in cs] == ['09:15', '09:20', '09:25']
    assert cs[0]['open'] == 100 and cs[0]['close'] == 104 and cs[0]['high'] == 104
    v = rve.vwap(cs)
    tp = [(c['high'] + c['low'] + c['close']) / 3 for c in cs]
    assert abs(v[1] - (tp[0] + tp[1]) / 2) < 1e-9


def test_ma_types():
    x = [float(i) for i in range(20)]
    assert abs(rve.ma(x, 'sma', 5)[-1] - 17.0) < 1e-9
    assert abs(rve.ma(x, 'ema', 5)[-1] - 17.0) < 1e-9        # a straight line: every MA lags by (n-1)/2
    assert abs(rve.ma(x, 'wma', 5)[-1] - (15 * 1 + 16 * 2 + 17 * 3 + 18 * 4 + 19 * 5) / 15) < 1e-9


def _day(ce, pe, idx, prev_ce=None, prev_pe=None, prev_idx=None):
    to_dict = lambda rows: {r['time']: r for r in rows}
    return rve.DayData(day='2026-12-09', expiry='2026-12-15', close_0920=25955.0, strikes={'CE': 25900, 'PE': 26000},
                       index=to_dict(idx), index_prev=to_dict(prev_idx or []),
                       opt={'CE': ce, 'PE': pe}, opt_prev={'CE': prev_ce or [], 'PE': prev_pe or []})


def test_trail_moves_every_step_and_is_touched():
    p = {**rve.DEFAULTS, 'sma_exit': False}
    # bought at 100 at 10:20; climbs to 145 (two steps: stop to cost, then +20), then falls through 120
    prices = []
    for t in _mins():
        m = rve._mins(t)
        if m < rve._mins('10:20'):
            prices.append(100.0)
        elif m < rve._mins('10:50'):
            prices.append(100.0 + (m - rve._mins('10:20')) * 1.5)      # 145 at 10:50
        else:
            prices.append(max(60.0, 145.0 - (m - rve._mins('10:50')) * 2))
    d = _day(_rows(prices), _rows(prices), _rows([25900.0] * len(prices)))
    t = rve._walk(d, {'CE': rve.chart([], d.opt['CE'], 'p', d.day, p)}, 'CE', '10:15', p)
    assert t['entry_premium'] == 100.0 and t['entry_time'].endswith('10:20:00')
    # flat 1-minute bars step 2 points: the 10:53 bar opens at 119, under the 120 stop → filled at that open
    assert t['exit_reason'] == 'Trail SL' and t['exit_premium'] == 119.0
    assert [s for _, s in t['trail_path']] == [80.0, 100.0, 120.0]


def test_close_below_sma_exits_at_the_candle_close():
    p = dict(rve.DEFAULTS)
    prices = [100.0] * len(_mins())
    k = _mins().index('10:30')
    for i in range(k, k + 5):                    # the 10:30 candle closes at 95, under SMA 6 (≈ 99)
        prices[i] = 95.0
    d = _day(_rows(prices), _rows(prices), _rows([25900.0] * len(prices)))
    t = rve._walk(d, {'CE': rve.chart([], d.opt['CE'], 'p', d.day, p)}, 'CE', '10:15', p)
    assert t['exit_reason'] == 'Close < SMA' and t['exit_premium'] == 95.0 and t['exit_time'].endswith('10:35:00')


def test_initial_stop_and_gap_fill():
    p = {**rve.DEFAULTS, 'sma_exit': False}
    prices = [100.0] * len(_mins())
    k = _mins().index('10:40')
    for i in range(k, len(prices)):
        prices[i] = 70.0                          # gaps through the 80 stop
    d = _day(_rows(prices), _rows(prices), _rows([25900.0] * len(prices)))
    t = rve._walk(d, {'CE': rve.chart([], d.opt['CE'], 'p', d.day, p)}, 'CE', '10:15', p)
    assert t['exit_reason'] == 'Stop loss' and t['exit_premium'] == 70.0


def test_auto_side_buys_the_option_turning_up():
    """Touch tolerances wide open (every candle touches): auto buys the option above its SMA with RSI over its MA."""
    p = {**rve.DEFAULTS, 'touch_pct': 100, 'index_touch_pct': 100, 'rsi_touch': 100, 'start': '10:15', 'end': '10:20'}
    wave = [100.0 + 5 * math.sin(i / 9) for i in range(375)]
    rising = [100.0 + (i - 50) * 0.3 if i > 50 else 100.0 for i in range(len(_mins()))]
    ce, pe = _rows(rising), _rows([200.0 - x for x in rising])
    d = _day(ce, pe, _rows([25900.0 + x for x in rising]), _rows(wave), _rows([200.0 - x for x in wave]), _rows(wave))
    r = rve.run_day(d, p)
    assert r['signal']['ce_up'] and not r['signal']['pe_up']
    assert len(r['trades']) == 1 and r['trades'][0]['option_type'] == 'CE' and r['trades'][0]['strike'] == 25900
    assert r['trades'][0]['entry_time'].endswith('10:20:00')


def test_a_cross_between_two_candles_is_a_touch_and_the_window_holds_it():
    p = {**rve.DEFAULTS, 'touch_pct': 0, 'rsi_touch': 0}
    # price falls hard into 10:05 then jumps: SMA 6 under VWAP, then crossing back above it
    px = []
    for t in _mins():
        m = rve._mins(t) - rve._mins('09:15')
        px.append(100.0 - m * 0.5 if m < 55 else 73.0 + (m - 55) * 4.0)
    ch = rve.chart([], _rows(px), 'p', '2026-12-09', p)
    crossed = [c['time'] for c, f in zip(ch['candles'], ch['price_touch']) if f]
    assert crossed and all(rve._mins(t) >= rve._mins('10:10') for t in crossed)
    first = crossed[0]
    later = rve._hm(rve._mins(first) + 5)
    # the touch counts at its own candle's close and one candle later (window 1), not two
    assert rve.confluence({**ch, 'rsi_touch': [True] * len(ch['candles'])}, later, p)['sma_vwap'] == first
    two_on = rve._hm(rve._mins(first) + 10)
    got = rve.confluence({**ch, 'price_touch': [c['time'] == first for c in ch['candles']],
                          'rsi_touch': [True] * len(ch['candles'])}, two_on, p)
    assert got is None


def test_no_touch_no_trade():
    flat = _rows([100.0 + (i % 2) * 0.01 for i in range(len(_mins()))])
    up = _rows([100.0 + i for i in range(len(_mins()))])            # SMA far above VWAP all day
    d = _day(up, up, up)
    r = rve.run_day(d, dict(rve.DEFAULTS))
    assert r['trades'] == [] and r['why'] == 'no confluence on all charts'
    assert flat  # silence the linter


def test_forced_side_and_one_trade_a_day():
    p = {**rve.DEFAULTS, 'touch_pct': 100, 'index_touch_pct': 100, 'rsi_touch': 100, 'side': 'pe', 'start': '10:15', 'end': '11:00',
         'max_trades': 1}
    prev = _rows([100.0 + math.sin(i / 3) for i in range(375)])
    today = _rows([100.0 + math.sin(i / 3) for i in range(375)])
    d = _day(today, today, today, prev, prev, prev)
    r = rve.run_day(d, p)
    assert len(r['trades']) == 1 and r['trades'][0]['option_type'] == 'PE'
    assert r['trades'][0]['entry_time'].endswith('10:20:00')



# ── the route (bare route app; the loader is faked, so nothing reaches a broker) ──
import time

import pytest


@pytest.fixture
def client(monkeypatch):
    import trading_app.app.routes.api as api
    from trading_app.service import rsi_vwap_data as rvd
    from trading_app.service import cpr_option_service as cos
    from route_app import build_route_app
    wave = [100.0 + 5 * math.sin(i / 9) for i in range(375)]
    rising = [100.0 + (i - 50) * 0.3 if i > 50 else 100.0 for i in range(len(_mins()))]
    d = _day(_rows(rising), _rows([200.0 - x for x in rising]), _rows([25900.0 + x for x in rising]),
             _rows(wave), _rows([200.0 - x for x in wave]), _rows(wave))
    info = {'sessions': 1, 'loaded': 1, 'missing_data': 0, 'no_index': 0, 'running': 0, 'requests': 0,
            'budget': 0, 'missing_days': []}
    monkeypatch.setattr(rvd, 'load', lambda *a, **k: ([d], dict(info)))
    monkeypatch.setattr(cos, 'lot_size', lambda s: 65)
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def test_the_route_books_the_option_in_rupees_and_refuses_bad_input(client):
    body = {'start_date': '2026-12-09', 'end_date': '2026-12-09', 'touch_pct': 5, 'index_touch_pct': 1,
            'rsi_touch': 100, 'lots': 2}
    start = client.post('/api/backtest/rsi-vwap', json=body).get_json()
    assert start['success'], start
    for _ in range(200):
        data = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}").get_json()
        if data.get('status') != 'running':
            break
        time.sleep(0.05)
    assert data['success'], data
    t = data['trades'][0]
    assert t['option_type'] == 'CE' and t['qty'] == 130
    assert t['pnl_rupees'] == round(t['pnl'] * 130 - 158, 2)          # 2 lots' brokerage
    assert data['summary']['total_pnl_rupees'] == t['pnl_rupees'] and data['summary']['pnl_basis'] == 'stock_option'
    assert client.post('/api/backtest/rsi-vwap', json={'start': '10:17'}).status_code == 400
    assert client.post('/api/backtest/rsi-vwap', json={'start': '10:30', 'end': '10:20'}).status_code == 400
    assert client.post('/api/backtest/rsi-vwap', json={'start_date': '2026-03-01', 'end_date': '2026-02-01'}).status_code == 400


# ── ⚡ Find Best Params ──
def _wavy_days(n=8):
    """Sessions of sine-wave minutes (different phase each day) — enough touches for the sweep to book trades."""
    out = []
    for k in range(n):
        def series(base, amp, sign=1, ph=k):
            return [base + sign * amp * math.sin((i + 37 * ph) / 11) + sign * 0.02 * i for i in range(375)]
        ce, pe, ix = series(150, 12), series(150, 12, -1), series(25900, 30)
        ce_p, pe_p, ix_p = series(150, 12, 1, k + 5), series(150, 12, -1, k + 5), series(25900, 30, 1, k + 5)
        d = _day(_rows(ce), _rows(pe), _rows(ix), _rows(ce_p), _rows(pe_p), _rows(ix_p))
        d.day = f'2026-11-{k + 10:02d}'
        out.append(d)
    return out


GRID = dict(end=('10:15', '11:00', '13:00'), window=(0, 1), touch_pct=(0.5, 50.0), index_touch_pct=(0.02, 10.0),
            rsi_touch=(1.0, 50.0), charts=('all', 'options'))
EXITS = dict(sl_pts=(0.0, 10.0), trail_step=(0.0, 5.0), target_pts=(0.0, 8.0), sma_exit=(True, False))


def test_every_board_row_is_its_backtest():
    days = _wavy_days()
    rupees = lambda pts: round(pts * 65 - 103, 2)
    res = rve.sweep(days, {}, rupees, grid=GRID, exit_grid=EXITS, min_trades=1, keep=500)
    assert res['rows'], 'the synthetic days booked nothing'
    for r in res['rows']:
        p = rve.combo_params(r, {})
        trades = rve.run_all(days, p)['trades']
        st = rve.stats([rupees(t['pnl']) for t in trades])
        assert (st['trades'], st['net'], st['dd'], st['win']) == (r['trades'], r['net'], r['dd'], r['win']), r


def test_the_sweep_drops_what_skip_drops_and_collapses_identical_rows():
    days = _wavy_days()
    rupees = lambda pts: pts
    full = rve.sweep(days, {}, rupees, grid=GRID, exit_grid=EXITS, min_trades=1, keep=500)
    first = days[0].day
    cut = rve.sweep(days, {}, rupees, grid=GRID, exit_grid=EXITS, min_trades=1, keep=500,
                    skip=lambda et: et.startswith(first))
    assert sum(r['trades'] for r in cut['rows']) < sum(r['trades'] for r in full['rows'])
    outcomes = [(r['trades'], r['net'], r['dd'], r['worst']) for r in full['rows']]
    assert len(outcomes) == len(set(outcomes)) and all(r['same'] >= 1 for r in full['rows'])


def test_the_optimise_route_returns_a_board_and_the_star(client, monkeypatch):
    from trading_app.Backtest import rsi_vwap_engine as eng
    from trading_app.service import rsi_vwap_data as rvd
    days = _wavy_days(4)
    info = {'sessions': 4, 'loaded': 4, 'missing_data': 0, 'no_index': 0, 'running': 0, 'requests': 0,
            'budget': 0, 'missing_days': []}
    monkeypatch.setattr(rvd, 'load', lambda *a, **k: (days, dict(info)))
    monkeypatch.setattr(eng, 'SWEEP_GRID', GRID)
    monkeypatch.setattr(eng, 'EXIT_GRID', EXITS)
    monkeypatch.setattr(eng, 'MIN_TRADES', 1)
    start = client.post('/api/backtest/rsi-vwap/optimise', json={'start_date': '2026-11-10', 'end_date': '2026-11-13'}).get_json()
    assert start['success'], start
    for _ in range(400):
        data = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}").get_json()
        if data.get('status') != 'running':
            break
        time.sleep(0.05)
    assert data['success'], data
    assert data['combos'] > 0 and 'star' in data and data['star']['end'] == eng.DEFAULTS['end']
    assert data['meta']['start_candle'] == '09:20'
    assert all(r['cap_peak'] > 0 and 'prem_peak' not in r for r in data['rows'])
    assert client.post('/api/backtest/rsi-vwap/optimise', json={'square_off': '12:00'}).status_code == 400


def test_signals_run_from_the_0920_candle_until_the_1500_one():
    assert (rve.DEFAULTS['start'], rve.DEFAULTS['end']) == ('09:20', '15:00')
    p = {**rve.DEFAULTS, 'touch_pct': 100, 'index_touch_pct': 100, 'rsi_touch': 100, 'side': 'ce', 'sl_pts': 0,
         'trail_step': 0, 'sma_exit': False}
    prev = _rows([100.0 + math.sin(i / 3) for i in range(375)])
    today = _rows([100.0 + math.sin(i / 3) for i in range(375)])
    t = rve.run_day(_day(today, today, today, prev, prev, prev), p)['trades'][0]
    assert t['signal_candle'] == '09:20' and t['entry_time'].endswith('09:25:00')
    # a day with nothing until the 15:00 candle still trades it (bought 15:05); 15:05 is past Signal until
    late = {**p, 'start': '15:00'}
    assert rve.run_day(_day(today, today, today, prev, prev, prev), late)['trades'][0]['entry_time'].endswith('15:05:00')
