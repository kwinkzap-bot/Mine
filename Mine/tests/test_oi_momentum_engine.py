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
    trades, diag = eng.run_day(_day(), eng.video_params(sl_atr_tf=5, target_pct=70))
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
    t1 = eng.run_day(_day(), eng.video_params(sl_atr_tf=1, target_pct=70))[0][0]
    assert t1['stop'] == pytest.approx(105.0 - 3 * t1['sl_atr'], abs=0.02) and t1['sl_atr'] < t1['atr']


def test_no_puts_written_means_no_trade():
    trades, diag = eng.run_day(_day(pe_oi_step=0.0))
    assert trades == []
    assert diag['fails'].get('oi', 0) > 0


def test_low_vix_takes_no_trade():
    trades, diag = eng.run_day(_day(vix=9.5), eng.video_params())
    assert trades == [] and diag['fails'].get('vix', 0) > 0


def test_direction_pe_only_skips_the_ce():
    trades, _ = eng.run_day(_day(), eng.video_params(direction='pe'))
    assert trades == []


# ── exits ─────────────────────────────────────────────────────────────────

def _bar(t, o, h, l, c):
    return {'time': t, 'open': o, 'high': h, 'low': l, 'close': c}


def test_the_lock_jumps_to_90_percent_and_exits_there():
    p = eng.video_params()
    bars = [_bar('10:00', 100, 101, 99.5, 101),
            _bar('10:01', 110, 119.5, 117, 117.5)]       # red: up to 95 % (119), then down through 118
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 20.0)
    assert (px, why) == (118.0, 'Profit lock') and m == 601


def test_the_trail_follows_the_completed_candles_high():
    p = eng.video_params()
    bars = [_bar(_t(600 + i), 100 + i, 101 + i, 100 + i, 101 + i) for i in range(5)]     # 10:00-10:04, high 105
    bars.append(_bar('10:05', 104, 104, 89.5, 90))                                       # stop 85 + (105 − 100) = 90
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, why, m) == (90.0, 'Trailing SL', 605)


def test_a_gap_through_the_stop_fills_at_the_open():
    p = eng.video_params()
    bars = [_bar('10:00', 100, 100, 99, 99.5), _bar('10:01', 80, 82, 79, 81)]
    px, _, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, why) == (80, 'Stop loss')


def test_square_off_at_the_cutoff_open():
    p = eng.video_params(exit_cutoff='10:02')
    bars = [_bar(_t(600 + i), 100, 100.5, 99.5, 100) for i in range(5)]
    px, m, why = eng._walk(p, bars, 600, 100.0, 85.0, 0.0)
    assert (px, m, why) == (100, 602, 'Time exit')


def test_target_rules():
    p = eng.video_params(target_pct=70)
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
    j = eng.chart_day(_day(), eng.video_params())
    trades, _ = eng.run_day(_day(), eng.video_params())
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
    assert eng.range_atr_for(eng.video_params(), 11.0) == 1.5                     # his default (2026-12-04), whatever VIX
    auto = eng.video_params(max_range_atr=0)
    assert [eng.range_atr_for(auto, v) for v in (16, 14, 12, 10)] == [3.0, 2.5, 2.0, 1.5]


def test_the_running_trail_lifts_inside_the_candle():
    bars = [_bar('10:00', 100, 110, 100, 109), _bar('10:01', 109, 109, 94, 95)]   # +10 inside the first candle
    assert eng._walk(eng.video_params(), bars, 600, 100.0, 85.0, 0.0)[2] == 'Session end'      # his rule: not before a close
    px, m, why = eng._walk(eng.video_params(trail='running'), bars, 600, 100.0, 85.0, 0.0)
    assert (px, m, why) == (95.0, 601, 'Trailing SL')                                    # 85 + 10


def test_the_target_pull_modes():
    lv = {'opp prev high': 140.0}
    p = eng.video_params(target_pct=70)
    assert eng._target_distance(p, 18.0, 10.0, 100.0, lv)[0] == pytest.approx(30.0)    # 10 under 140
    # run_day hands the levels over only while sr is active: off (or after_fail before a failure) → full target
    trades, _ = eng.run_day(_day(), eng.video_params(sr_block='off', sr_target='with_sr'))
    assert 'under' not in trades[0]['target_why']
    assert eng._target_distance(eng.video_params(sr_target='off', target_pct=70), 18.0, 10.0, 100.0, lv)[0] == pytest.approx(56.0)


def test_index_side_and_stop_after_a_win():
    d = _day()
    for b in d.index.values():
        b['close'] = b['open']                              # NIFTY 25,000 → 25,374 over the day
    d.prev_close = 26000.0                                  # NIFTY stays under it: calls are off
    assert eng.run_day(d, eng.video_params())[0] == []
    assert eng.run_day(d, eng.video_params(index_side=False))[0]
    d.prev_close = 24000.0
    trades, _ = eng.run_day(d, eng.video_params())
    assert trades and all(t['option_type'] == 'CE' for t in trades)
    assert len(trades) == 1 and trades[0]['pnl'] > 0        # a win, then nothing more that day
    assert len(eng.run_day(d, eng.video_params(stop_after_win=False))[0]) >= 1


def test_the_trail_path_records_each_move_of_the_stop():
    path = []
    bars = [_bar(_t(600 + i), 100 + i, 101 + i, 100 + i, 101 + i) for i in range(5)]
    bars.append(_bar('10:05', 104, 104, 89.5, 90))
    eng._walk(eng.video_params(), bars, 600, 100.0, 85.0, 0.0, path)
    assert path == [(600, 85.0), (605, 90.0)]                 # fixed stop, then the 10:00 candle's high 105 lifts it
    t = eng.run_day(_day())[0][0]
    assert t['trail_path'][0] == {'time': t['entry_time'][11:16], 'stop': t['stop']}


# ── Find Best Params ──────────────────────────────────────────────────────

def test_sweep_rows_equal_their_backtest_and_the_star_is_the_base():
    from dataclasses import replace
    days = [_day(), _day(pe_oi_step=500.0)]
    grid = {'target_pct': [25.0, 70.0], 'sr_block': ['after_fail', 'off']}
    walk = {'sl_atr': [2.0, 3.0]}
    out = eng.sweep(days, eng.video_params(target_pct=70), grid=grid, walk=walk, walk_from=2, min_trades=1)
    assert out['star']['_current'] and out['star']['target_pct'] == 70.0 and out['star']['sl_atr'] == 3.0
    assert out['tested'] >= 4
    nets = [r['net_pnl_rupees'] for r in out['results']]
    assert nets == sorted(nets, reverse=True)
    for r in out['results']:
        p = replace(eng.video_params(), **{k: r[k] for k in out['swept']})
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


# ── momentum reading, RBI windows, the running weekly (2026-12-04) ────────

def test_momentum_rules_read_the_three_candles_differently():
    cs = [{'open': 10, 'high': 20, 'low': 5, 'close': 15},
          {'open': 15, 'high': 22, 'low': 12, 'close': 18},     # higher high, close > prev close, close < prev high
          {'open': 18, 'high': 21, 'low': 14, 'close': 19},     # lower high, close > prev close
          {'open': 19, 'high': 30, 'low': 18, 'close': 29}]     # all three
    from dataclasses import replace
    def mom(rule):
        p = replace(eng.video_params(), momentum_rule=rule)
        ch = eng.signal_checks(p, 'CE', cs, 3, [5.0] * 4, [None] * 4, [0.0] * 4,
                               {'CE_prem': 0, 'PE_prem': 0, 'CE_oi': 0, 'PE_oi': 0}, 15.0, False, {})
        return ch['momentum']
    assert mom('high') and mom('close') and not mom('close_high')
    assert eng.video_params().momentum_rule == 'high'


def test_an_rbi_window_entry_is_set_aside_and_holds_no_slot(monkeypatch):
    from trading_app.Backtest import event_blackout_filter as ebf
    d = _day()
    on = eng.video_params(skip_events=True)
    first, _ = eng.run_day(d, on)
    assert first
    t0 = first[0]['entry_time'][11:16]
    ev = {'id': 'x', 'date': d.day, 'label': 'RBI policy', 'start': t0, 'end': t0, 'from': '09:00',
          'until': f'{int(t0[:2]):02d}:{int(t0[3:]) + 1:02d}' if int(t0[3:]) < 59 else f'{int(t0[:2]) + 1:02d}:00'}
    monkeypatch.setattr(ebf, '_by_day', lambda: {d.day: [ev]})
    d2 = _day()
    trades, diag = eng.run_day(d2, on)
    assert trades[0].get('event_blackout') and diag['event_skipped'] >= 1
    taken = [t for t in trades if not t.get('event_blackout')]
    assert taken and taken[0]['entry_time'] > first[0]['entry_time']      # the next signal trades
    assert all(not t.get('event_blackout') for t in eng.run_all([_day()], on))
    assert eng.video_params().skip_events is False and eng.video_params().sl_atr_tf == 5     # defaults since 2026-12-04
    assert eng.video_params().target_pct == 25.0 and eng.video_params().stop_after_win is False and eng.video_params().max_range_atr == 1.5
    from dataclasses import replace
    off = eng.run_day(_day(), replace(eng.video_params(), skip_events=False))[0]
    assert [t['entry_time'] for t in off] == [t['entry_time'] for t in first]


def test_a_listed_contract_is_read_from_kite_not_the_disk(monkeypatch):
    from datetime import date, timedelta
    from trading_app.service import oi_momentum_data as omd
    calls = []
    monkeypatch.setattr(omd, 'listed_minutes', lambda e, k, s, d: calls.append((e, k, s, d)) or [{'time': '09:15'}])
    f = omd._Fetcher.__new__(omd._Fetcher)
    f.cache_only, f.cached = False, lambda *a: (_ for _ in ()).throw(AssertionError('disk read'))
    live = date.today() + timedelta(days=3)
    assert f.get(live, 25000, 'CE', date.today()) == [{'time': '09:15'}]
    assert not f.is_cached(live, 25000, 'CE', date.today())
    f.cache_only = True
    assert f.get(live, 25000, 'CE', date.today()) is None
    assert len(calls) == 1


def test_the_day_goal_lets_a_small_win_trade_again(monkeypatch):
    """Part 1, 33 min: he stops at ~5 % of capital a day, not after any win."""
    calls = []
    real = eng._walk
    def walk(p, bars, t0, entry, sl, tdist, path=None):
        calls.append(t0)
        return entry + 10.0, t0 + 1, 'Target'          # every trade: +10 points one minute later
    monkeypatch.setattr(eng, '_walk', walk)
    any_win = eng.run_day(_day(), eng.video_params(need_pullback=False, stop_after_win=True))[0]
    assert len(any_win) == 1
    goal = eng.run_day(_day(), eng.video_params(need_pullback=False, stop_after_win=True, day_goal_pts=25))[0]
    assert len(eng.run_day(_day(), eng.video_params(need_pullback=False))[0]) > 1      # default: off, he trades on
    assert len(goal) == 3 or (len(goal) > 1 and sum(t['pnl'] for t in goal[:-1]) < 25 <= sum(t['pnl'] for t in goal))


def test_a_resistance_just_above_the_entry_still_caps_the_target():
    p = eng.video_params(target_pct=70)
    lv = {'own prev high': 405.0, 'opp prev high': 460.0}
    t, why = eng._target_distance(p, 16.0, 30.0, 400.0, lv)             # formula ~126, level 5 above, buffer 10
    assert t == 2.5 and 'halfway' in why
    t2, why2 = eng._target_distance(eng.video_params(sr_near='next', target_pct=70), 16.0, 30.0, 400.0, lv)
    assert t2 == 50.0 and 'opp prev high' in why2                          # 10 under 460
    t3, _ = eng._target_distance(p, 16.0, 30.0, 300.0, lv)                 # far below: 10 under 405
    assert t3 == 95.0


def test_a_lock_stop_above_the_market_fills_at_the_market():
    p = eng.video_params(lock_at=50, lock_to=90, trail='candle')
    bars = [{'time': '10:00', 'open': 100, 'high': 101, 'low': 99, 'close': 100},
            {'time': '10:01', 'open': 100, 'high': 106, 'low': 100, 'close': 104},   # 50 % of a 10-pt target: lock
            {'time': '10:02', 'open': 104, 'high': 104.5, 'low': 103, 'close': 103.5}]
    px, m, why = eng._walk(p, bars, 600, 100.0, 80.0, 10.0)
    assert why == 'Profit lock' and px <= 106.0                          # never the 109 it never traded at


# ── the AFL slides (2026-12-07): each slide's own worked example ─────────────────

def _flat(price, n=5):
    return [{'time': _t(9 * 60 + 15 + i), 'open': price, 'high': price, 'low': price, 'close': price,
             'volume': 0, 'oi': 0} for i in range(n)]


def test_parity_cstrike_example():
    # 09:15 close 23,340 → ATM 23,300; CE 150, PE 70 → B1 80 → FPO1 23,380 → CSTRIKE 23,400
    chain = {('CE', 23300): _flat(150.0), ('PE', 23300): _flat(70.0)}
    assert eng.parity_center(chain, 23300) == 23400
    d = _day()
    assert eng.basket_strikes(d, eng.Params()) == [22300, 22400, 22500, 22600, 22700]   # CE 100 = PE 100: CSTRIKE = ATM
    assert eng.basket_strikes(d, eng.Params(basket='atm')) == d.strikes
    del d.chain[('CE', 22500)]
    assert eng.basket_strikes(d, eng.Params()) is None


def test_afl_target_and_stop_example():
    # entry 100, ATR 6, VIX 14: multiplier max(0.5, 4 × 100 %) = 4 → 24 → target 124; SL 100 − 1.5 × 6 = 91
    p = eng.Params()
    assert eng._target_distance(p, 14.0, 6.0, 100.0, {})[0] == 24.0
    assert 100.0 - p.sl_atr * 6.0 == 91.0
    assert eng._target_distance(p, 10.5, 6.0, 100.0, {})[0] == 3.0            # floor of 0.5 × 6
    assert eng._target_distance(p, 30.0, 6.0, 100.0, {})[0] == 50.0           # cap 50
    assert eng._target_distance(p, 14.0, 6.3, 100.0, {})[0] == 25.0           # 25.2 floored


def _c(s, o, h, l, c):
    return {'time': _t(s), 'end': _t(s + 5), 'open': o, 'high': h, 'low': l, 'close': c}


def test_afl_trail_near_target_and_order():
    p = eng.Params()
    s0 = 10 * 60
    # entry 100 (candle 0 opens there; nothing checked on it), SL 91; highs 104, 110 → trail 91 + 10 = 101
    cs = [_c(s0, 100, 120, 80, 105), _c(s0 + 5, 105, 104, 102, 103), _c(s0 + 10, 103, 110, 102, 108),
          _c(s0 + 15, 108, 109, 100.5, 100.8)]
    assert eng._walk_candles(p, cs, 0, 100.0, 91.0, 24.0)[:3] == (100.8, s0 + 20, 'Trailing SL')   # closed under 101
    from dataclasses import replace
    assert eng._walk_candles(replace(p, tsl_exit='touch'), cs, 0, 100.0, 91.0, 24.0)[:3] == (101.0, s0 + 15, 'Trailing SL')
    # near target: high 122.8 (95 % of 24) → lock 121.6, touched in the same candle
    cs2 = [_c(s0, 100, 100, 100, 100), _c(s0 + 5, 100, 122.9, 99, 121)]
    assert eng._walk_candles(p, cs2, 0, 100.0, 91.0, 24.0)[:3] == (pytest.approx(121.6), s0 + 5, 'Profit lock')
    # target before stops when one candle spans both
    cs3 = [_c(s0, 100, 100, 100, 100), _c(s0 + 5, 100, 125, 85, 90)]
    assert eng._walk_candles(p, cs3, 0, 100.0, 91.0, 24.0)[:3] == (124.0, s0 + 5, 'Target')
    # initial stop on a touch that closes back above it
    cs4 = [_c(s0, 100, 100, 100, 100), _c(s0 + 5, 100, 101, 90, 95)]
    assert eng._walk_candles(p, cs4, 0, 100.0, 91.0, 24.0)[:3] == (91.0, s0 + 5, 'Stop loss')


def test_afl_sr_example():
    # CALL: ATR × multiplier 18.x, cap 20 → 18; close 100 → 100..118; CE PDH 112 is inside → blocked
    p = eng.Params()
    assert eng.afl_sr_block(p, 'CE', 100.0, None, 18.4, {'CALL PDH': 112.0}) is not None
    assert eng.afl_sr_block(p, 'CE', 100.0, None, 18.4, {'CALL PDH': 119.0}) is None
    assert eng.afl_sr_block(p, 'CE', 100.0, None, 40.0, {'CALL PDH': 119.0}) is not None           # cap 20
    # filter 2: the PUT's way down from its close
    assert eng.afl_sr_block(p, 'CE', 100.0, 90.0, 18.4, {'PUT PDL': 75.0}) is not None
    # a PUT buy uses a fixed 30
    assert eng.afl_sr_block(p, 'PE', 100.0, None, 5.0, {'PUT PDH': 129.0}) is not None


def test_afl_premium_momentum_example():
    p = eng.Params()
    cs = [_c(9 * 60 + 15 + 5 * i, 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(4)]
    read = {'CE_prem': 9.0, 'PE_prem': -7.0, 'CE_oi': 0.0, 'PE_oi': 10.0}
    path = [{'CE_prem': a, 'PE_prem': b} for a, b in ((6.0, -3), (7.5, -5), (7.1, -4), (9.0, -7))]
    ck = eng.signal_checks(p, 'CE', cs, 3, [5.0] * 4, [(90.0, 1)] * 4, [95.0] * 4, read, 14.0, False, {}, path)
    assert ck['momentum'] and ck['opp_momentum'] and ck['premium'] and ck['oi']
    bad = [{'CE_prem': a, 'PE_prem': b} for a, b in ((9.0, -3), (7.5, -5), (7.1, -4), (9.0, -7))]
    assert not eng.signal_checks(p, 'CE', cs, 3, [5.0] * 4, [(90.0, 1)] * 4, [95.0] * 4, read, 14.0, False, {}, bad)['momentum']
    # the other side only has to be below 0 %
    assert eng.signal_checks(p, 'CE', cs, 3, [5.0] * 4, [(90.0, 1)] * 4, [95.0] * 4,
                             {**read, 'PE_prem': -0.5}, 14.0, False, {}, path)['premium']


def test_afl_defaults_trade_the_clean_up_move():
    trades, diag = eng.run_day(_day())
    assert trades, diag
    t = trades[0]
    assert t['option_type'] == 'CE' and t['basket'] == '22300-22700'
    assert t['stop'] == pytest.approx(t['entry_premium'] - 1.5 * t['atr'], abs=0.02)


def test_afl_put_sr_skips_the_open_levels_and_the_last_signal_is_the_1445_candle():
    p = eng.Params()
    assert eng.afl_sr_block(p, 'PE', 100.0, None, 5.0, {'PUT Open': 110.0}) is None          # his PUT script's ';'
    assert eng.afl_sr_block(p, 'CE', 100.0, None, 18.4, {'PUT Open': 110.0}) is not None
    from dataclasses import replace
    assert eng.afl_sr_block(replace(p, pe_sr_open=True), 'PE', 100.0, None, 5.0, {'PUT Open': 110.0}) is not None
    assert p.entry_end == '14:50' and eng.video_params().entry_end == '14:45'
