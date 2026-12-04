"""OI + Premium Momentum backtest (Backtest/oi_momentum_engine.py, service/oi_momentum_data.py)."""
import time

import pytest

from trading_app.Backtest import oi_momentum_engine as eng
from route_app import build_route_app


def _t(m):
    return f'{m // 60:02d}:{m % 60:02d}'


def _flat_prev(level=80.0):
    """A quiet previous session: 5-minute ranges of ~4 points (the ATR run-in)."""
    out = []
    for m in range(9 * 60 + 15, 15 * 60 + 30):
        o = level + (2 if (m // 5) % 2 else -2)
        out.append({'time': _t(m), 'open': o, 'high': o + 2, 'low': o - 2, 'close': o, 'volume': 100, 'oi': 1e6})
    return out


def _series(start, step, oi_step=0.0, oi0=1e6):
    """09:15-09:19 flat at `start`, then `step` a minute — no upper wick going up, no lower going down."""
    out, p = [], start
    for m in range(9 * 60 + 15, 15 * 60 + 30):
        k = m - (9 * 60 + 20)
        if m < 9 * 60 + 20:
            o = c = start
        else:
            o, c = p, p + step
        p = c if m >= 9 * 60 + 20 else p
        out.append({'time': _t(m), 'open': o, 'high': max(o, c), 'low': min(o, c), 'close': c,
                    'volume': 1000, 'oi': oi0 + oi_step * max(k, 0)})
    return out


def _day(pe_oi_step=2000.0, vix=15.0):
    strikes = [22300, 22400, 22500, 22600, 22700]
    chain = {}
    for k in strikes:
        chain[('CE', k)] = _series(100.0, 0.5, 0.0)
        chain[('PE', k)] = _series(100.0, -0.5, pe_oi_step)
    return eng.DayData(
        day='2026-10-06', expiry='2026-10-07', atm=22500, strikes=strikes,
        trade_strike={'CE': 22500, 'PE': 22500}, chain=chain,
        prev={'CE': _flat_prev(), 'PE': _flat_prev()},
        vix={_t(m): vix for m in range(9 * 60 + 15, 15 * 60 + 30)},
        index={_t(m): {'open': 25000.0 + m - 555, 'high': 0, 'low': 0, 'close': 0} for m in range(9 * 60 + 15, 15 * 60 + 30)})


# ── readings ──────────────────────────────────────────────────────────────

def test_oi_share_reads_the_opposite_side():
    assert eng.oi_share(20, 60) == pytest.approx(75.0)          # both added: 60 / (20 + 60)
    assert eng.oi_share(-38, 61) == pytest.approx(100.0)        # calls unwound, puts written
    assert eng.oi_share(0, 0) == 50.0
    assert eng.oi_share(60, 20) == pytest.approx(25.0)


def test_chain_readings_measure_from_the_first_candle_close():
    d = _day()
    r = eng.chain_readings(d, 9 * 60 + 30)
    # the 09:19 bar closes 100; ten minutes of +0.5 → 105 a strike
    assert r['CE_prem'] == pytest.approx(5.0) and r['PE_prem'] == pytest.approx(-5.0)
    assert r['CE_oi'] == 0 and r['PE_oi'] > 0


def test_resample_anchors_at_0915():
    cs = eng.resample(_series(100.0, 0.5)[:12], 5)
    assert [c['time'] for c in cs] == ['09:15', '09:20', '09:25']
    assert cs[1]['open'] == 100.0 and cs[1]['close'] == 102.5 and cs[1]['end'] == '09:25'


# ── the day ───────────────────────────────────────────────────────────────

def test_a_clean_up_move_buys_the_ce_and_reaches_its_target():
    trades, diag = eng.run_day(_day())
    assert trades, diag
    t = trades[0]
    # 09:25 close: premium +2.5 % and one momentum candle only → the 09:30 close signals, bought at its open
    assert t['option_type'] == 'CE' and t['signal_time'] == '09:25' and t['entry_time'].endswith('09:30:00')
    assert t['entry_premium'] == 105.0
    assert t['exit_reason'] == 'Target'
    assert t['pnl'] == pytest.approx(t['target'] - t['entry_premium'], abs=0.01)
    # (15 − 10) × 70 % × ATR
    assert t['target'] - t['entry_premium'] == pytest.approx(5 * 0.7 * t['atr'], abs=0.02)
    assert t['stop'] == pytest.approx(105.0 - 3 * t['atr'], abs=0.02)        # 3 × the candle ATR
    t1 = eng.run_day(_day(), eng.Params(sl_atr_tf=1))[0][0]
    assert t1['stop'] == pytest.approx(105.0 - 3 * t1['sl_atr'], abs=0.02) and t1['sl_atr'] < t1['atr']


def test_no_puts_written_means_no_trade():
    trades, diag = eng.run_day(_day(pe_oi_step=0.0))
    assert trades == []
    assert diag['fails'].get('oi', 0) > 0


def test_low_vix_takes_no_trade():
    trades, diag = eng.run_day(_day(vix=9.5))
    assert trades == [] and diag['fails'].get('vix', 0) > 0


def test_direction_pe_only_skips_the_ce():
    trades, _ = eng.run_day(_day(), eng.Params(direction='pe'))
    assert trades == []


# ── exits ─────────────────────────────────────────────────────────────────

def _bar(t, o, h, l, c):
    return {'time': t, 'open': o, 'high': h, 'low': l, 'close': c}


def test_the_lock_jumps_to_90_percent_and_exits_there():
    p = eng.Params()
    bars = [_bar('10:00', 100, 101, 99.5, 101),
            _bar('10:01', 110, 119.5, 117, 117.5)]       # red: up to 95 % (119), then down through 118
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 20.0)
    assert (px, why) == (118.0, 'Profit lock') and m == 601


def test_the_trail_follows_the_completed_candles_high():
    p = eng.Params()
    bars = [_bar(_t(600 + i), 100 + i, 101 + i, 100 + i, 101 + i) for i in range(5)]     # 10:00-10:04, high 105
    bars.append(_bar('10:05', 104, 104, 89.5, 90))                                       # stop 85 + (105 − 100) = 90
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, why, m) == (90.0, 'Trailing SL', 605)


def test_a_gap_through_the_stop_fills_at_the_open():
    p = eng.Params()
    bars = [_bar('10:00', 100, 100, 99, 99.5), _bar('10:01', 80, 82, 79, 81)]
    px, _, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, why) == (80, 'Stop loss')


def test_square_off_at_the_cutoff_open():
    p = eng.Params(exit_cutoff='10:02')
    bars = [_bar(_t(600 + i), 100, 100.5, 99.5, 100) for i in range(5)]
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, m, why) == (100, 602, 'Time exit')


def test_target_rules():
    p = eng.Params()
    assert eng._target_distance(p, 18.0, 10.0, 200.0, {})[0] == pytest.approx(56.0)      # 8 × 70 % × 10
    assert eng._target_distance(p, 40.0, 30.0, 200.0, {})[0] == 200.0                   # cap
    assert eng._target_distance(p, 12.0, 30.0, 200.0, {})[0] == 15.0                    # sideways cap
    t, why = eng._target_distance(p, 18.0, 10.0, 200.0, {'opp prev high': 240.0, 'own open': 230.0})
    assert t == pytest.approx(30.0) and 'opp prev high' in why                         # 10 under 240; the open is no target line


# ── the route ─────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def test_route_runs_in_the_background(client, monkeypatch):
    from trading_app.app.routes import api
    from trading_app.service import oi_momentum_data as omd
    monkeypatch.setattr(api, 'check_auth', lambda: None)       # it would build a data provider
    monkeypatch.setattr(omd, 'load', lambda start, end, budget=None, cache_only=False, progress=None: (
        [_day()], {'sessions': 2, 'loaded': 1, 'missing_data': 1, 'running': 0, 'no_vix': 0,
                   'no_index': 0, 'requests': 0, 'budget': 0, 'missing_days': [], 'cache_only': True}))
    r = client.post('/api/backtest/oi-momentum', json={'start_date': '2026-10-01', 'end_date': '2026-10-31'})
    tid = r.get_json()['task_id']
    for _ in range(50):
        body = client.get(f'/api/backtest/st-bb-rsi/status/{tid}').get_json()
        if body.get('status') == 'complete':
            break
        time.sleep(0.05)
    assert body['success'] and body['ran']['strategy'] == 'oi_momentum'
    assert body['summary']['total_trades'] == len(body['trades']) >= 1
    assert 'pnl_rupees' in body['trades'][0]                       # booked in ₹ at the Lots box's size
    assert '1 of 2 sessions left out' in body['warning']
    assert client.post('/api/backtest/oi-momentum', json={}).status_code == 400


# ── the Option Chart popup ────────────────────────────────────────────────

def test_chart_day_draws_what_the_run_traded():
    j = eng.chart_day(_day())
    trades, _ = eng.run_day(_day())
    assert j['trades'] == trades
    ce = j['sides']['CE']
    assert ce['strike'] == 22500 and ce['candles'][0]['time'] == '09:15' and len(ce['candles']) == 75
    assert all(k in ce['candles'][-1] for k in ('st', 'trend', 'vwap', 'atr'))
    assert set(ce['levels']) >= {'own prev high', 'own prev low', 'opp prev high', 'own open'}
    r = {x['time']: x for x in j['readings']}
    assert r['09:25']['ce_prem'] == pytest.approx(5.0) and r['09:25']['pe_prem'] == pytest.approx(-5.0)
    assert r['09:25']['oi_share_ce_buy'] == pytest.approx(100.0) and r['09:25']['vix'] == 15.0


def test_day_route(client, monkeypatch):
    from trading_app.app.routes import api
    from trading_app.service import oi_momentum_data as omd
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    seen = {}

    def fake_load(start, end, budget=None, cache_only=False, progress=None):
        seen.update(start=start, end=end, budget=budget)
        return [_day()], {'sessions': 1, 'running': 0, 'no_vix': 0}
    monkeypatch.setattr(omd, 'load', fake_load)
    body = client.post('/api/backtest/oi-momentum/day', json={'date': '2026-10-06', 'target_pct': 50}).get_json()
    assert body['success'] and body['day'] == '2026-10-06' and body['sides']['PE']['candles']
    assert seen['start'] == seen['end'] and seen['budget'] <= 14            # one session, a dozen requests at most
    assert '50%' in body['trades'][0]['target_why']                        # the page's boxes reach the engine
    monkeypatch.setattr(omd, 'load', lambda *a, **k: ([], {'sessions': 1, 'running': 1, 'no_vix': 0}))
    monkeypatch.setattr(omd, 'last_drawable', lambda d: __import__('datetime').date(2026, 12, 1))
    r = client.post('/api/backtest/oi-momentum/day', json={'date': '2026-12-02'})
    assert r.status_code == 404 and 'still trading' in r.get_json()['error']
    assert r.get_json()['suggest'] == '2026-12-01'                      # the popup opens that day instead
    assert client.post('/api/backtest/oi-momentum/day', json={}).status_code == 400


def test_range_multiplier_follows_vix_when_auto():
    assert eng.range_atr_for(eng.Params(), 11.0) == 3.0                     # the video's setting, whatever VIX
    auto = eng.Params(max_range_atr=0)
    assert [eng.range_atr_for(auto, v) for v in (16, 14, 12, 10)] == [3.0, 2.5, 2.0, 1.5]


def test_the_running_trail_lifts_inside_the_candle():
    bars = [_bar('10:00', 100, 110, 100, 109), _bar('10:01', 109, 109, 94, 95)]   # +10 inside the first candle
    assert eng._walk(eng.Params(), bars, 600, 100.0, 85.0, 0.0)[2] == 'Session end'      # his rule: not before a close
    px, m, why = eng._walk(eng.Params(trail='running'), bars, 600, 100.0, 85.0, 0.0)
    assert (px, m, why) == (95.0, 601, 'Trailing SL')                                    # 85 + 10


def test_the_target_pull_modes():
    lv = {'opp prev high': 140.0}
    p = eng.Params()
    assert eng._target_distance(p, 18.0, 10.0, 100.0, lv)[0] == pytest.approx(30.0)    # 10 under 140
    # run_day hands the levels over only while sr is active: off (or after_fail before a failure) → full target
    trades, _ = eng.run_day(_day(), eng.Params(sr_block='off', sr_target='with_sr'))
    assert 'under' not in trades[0]['target_why']
    assert eng._target_distance(eng.Params(sr_target='off'), 18.0, 10.0, 100.0, lv)[0] == pytest.approx(56.0)


def test_index_side_and_stop_after_a_win():
    d = _day()
    for b in d.index.values():
        b['close'] = b['open']                              # NIFTY 25,000 → 25,374 over the day
    d.prev_close = 26000.0                                  # NIFTY stays under it: calls are off
    assert eng.run_day(d)[0] == []
    assert eng.run_day(d, eng.Params(index_side=False))[0]
    d.prev_close = 24000.0
    trades, _ = eng.run_day(d)
    assert trades and all(t['option_type'] == 'CE' for t in trades)
    assert len(trades) == 1 and trades[0]['pnl'] > 0        # a win, then nothing more that day
    assert len(eng.run_day(d, eng.Params(stop_after_win=False))[0]) >= 1


def test_the_trail_path_records_each_move_of_the_stop():
    path = []
    bars = [_bar(_t(600 + i), 100 + i, 101 + i, 100 + i, 101 + i) for i in range(5)]
    bars.append(_bar('10:05', 104, 104, 89.5, 90))
    eng._walk(eng.Params(), bars, 600, 100.0, 85.0, 0.0, path)
    assert path == [(600, 85.0), (605, 90.0)]                 # fixed stop, then the 10:00 candle's high 105 lifts it
    t = eng.run_day(_day())[0][0]
    assert t['trail_path'][0] == {'time': t['entry_time'][11:16], 'stop': t['stop']}


# ── Find Best Params ──────────────────────────────────────────────────────

def test_sweep_rows_equal_their_backtest_and_the_star_is_the_base():
    from dataclasses import replace
    days = [_day(), _day(pe_oi_step=500.0)]
    grid = {'target_pct': [25.0, 70.0], 'sr_block': ['after_fail', 'off']}
    walk = {'sl_atr': [2.0, 3.0]}
    out = eng.sweep(days, eng.Params(), grid=grid, walk=walk, walk_from=2, min_trades=1)
    assert out['star']['_current'] and out['star']['target_pct'] == 70.0 and out['star']['sl_atr'] == 3.0
    assert out['tested'] >= 4
    nets = [r['net_pnl_rupees'] for r in out['results']]
    assert nets == sorted(nets, reverse=True)
    for r in out['results']:
        p = replace(eng.Params(), **{k: r[k] for k in out['swept']})
        direct = eng.score_trades(eng.run_all(days, p), 65.0, 1, 103.0, out['split'])
        assert {k: r[k] for k in direct} == direct


def test_score_trades_books_brokerage_and_drawdown():
    ts = [{'pnl': 10.0, 'entry_time': '2026-01-02 09:30:00'}, {'pnl': -5.0, 'entry_time': '2026-06-02 09:30:00'},
          {'pnl': 4.0, 'entry_time': '2026-07-02 09:30:00'}]
    s = eng.score_trades(ts, 65.0, 1, 103.0, '2026-06-01')
    assert s['net_pnl_rupees'] == round(10 * 65 - 103 - 5 * 65 - 103 + 4 * 65 - 103, 2)
    assert s['max_drawdown_rupees'] == 5 * 65 + 103
    assert s['first_half_rupees'] == 10 * 65 - 103
    assert s['win_rate'] == round(200 / 3, 1)


def test_optimise_route(client, monkeypatch):
    from trading_app.app.routes import api
    from trading_app.service import oi_momentum_data as omd
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(omd, 'load', lambda start, end, budget=None, cache_only=False, progress=None: (
        [_day()], {'sessions': 1, 'loaded': 1, 'missing_data': 0, 'running': 0, 'no_vix': 0,
                   'no_index': 0, 'requests': 0, 'budget': 0, 'missing_days': [], 'cache_only': True}))
    monkeypatch.setattr(eng, 'SWEEP_GRID', {'target_pct': [25.0, 70.0]})
    monkeypatch.setattr(eng, 'SWEEP_WALK', {'sl_atr': [2.0, 3.0]})
    monkeypatch.setattr(eng, 'MIN_TRADES', 0)
    r = client.post('/api/backtest/oi-momentum/optimise',
                    json={'start_date': '2026-10-01', 'end_date': '2026-10-31', 'target_pct': 70, 'sr_target': False})
    tid = r.get_json()['task_id']
    for _ in range(100):
        body = client.get(f'/api/backtest/st-bb-rsi/status/{tid}').get_json()
        if body.get('status') == 'complete':
            break
        time.sleep(0.05)
    assert body['success'], body
    star = body['results'][0]
    assert star['_current'] and star['target_pct'] == 70 and star['sr_target'] == 'off'
    assert client.post('/api/backtest/oi-momentum/optimise', json={}).status_code == 400
