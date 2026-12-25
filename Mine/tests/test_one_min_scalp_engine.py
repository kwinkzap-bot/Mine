"""⚡ 1-Minute Option Selling Scalp: the rule candle by candle, the exits, the expiry days, sweep = run, routes = board."""
import os
import re
import time
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import one_min_scalp_engine as ose
from trading_app.service import one_min_scalp_data as osd

P = dict(ose.DEFAULTS)
WED, NEAR, FAR = date(2026, 11, 4), date(2026, 11, 10), date(2026, 11, 17)
SQ = 369                                                    # 15:24


def day(close=25010.0, sma=25000.0, rsi=50.0, adx=20.0, **at):
    """A flat session; at = {'rsi_30': 34, 'close_40': …}: one candle's reading."""
    d = ose.Day(WED, *(np.full(ose.N_MIN, float(v)) for v in (close, sma, rsi, adx)), expiry={'PE': NEAR, 'CE': NEAR})
    for k, v in at.items():
        name, i = k.rsplit('_', 1)
        getattr(d, name)[int(i)] = v
    return d


def bars(*legs, start=100.0):
    """Option minutes that step to a price: (from minute, price); each minute opens where the last closed."""
    c = np.full(ose.N_MIN, start)
    for m, px in legs:
        c[m:] = px
    o = np.concatenate(([start], c[:-1]))
    return np.array([o, np.maximum(o, c), np.minimum(o, c), c])


def test_a_dip_above_the_average_sells_a_put_and_a_bounce_below_it_a_call():
    assert ose.signals(day(rsi_30=34.9), P)[30] == 1 and ose.signals(day(rsi_30=65.1), P)[30] == 0
    assert ose.signals(day(close=24990, rsi_30=65.1), P)[30] == -1 and ose.signals(day(close=24990, rsi_30=34.9), P)[30] == 0
    assert ose.signals(day(rsi_30=35.0), P)[30] == 0                                       # "under 35"
    assert ose.signals(day(rsi_30=30, adx_30=15), P)[30] == 0 and ose.signals(day(rsi_30=30, adx_30=np.nan), P)[30] == 0
    assert ose.signals(day(rsi_30=30), {**P, 'side': 'ce'})[30] == 0


def test_first_sale_is_0930_and_the_last_1500():
    s = np.flatnonzero(ose.signals(day(rsi=30), P))
    assert (s[0], s[-1]) == (14, 344)                                                      # the 09:29 candle … the 14:59 one
    t, _ = ose.run_day(day(rsi=30), P, lambda c, d: bars())
    assert t[0]['entry_time'] == '2026-11-04 09:30:00' and t[0]['signal_candle'] == '09:29'
    assert t[0]['exit_time'] == '2026-11-04 15:24:00' and t[0]['exit_reason'] == 'Square-off' and len(t) == 1


def test_cross_needs_rsi_to_come_back_first():
    d = day(rsi_30=34, rsi_31=33, rsi_40=30)
    assert np.flatnonzero(ose.signals(d, P)).tolist() == [30, 31, 40]
    assert np.flatnonzero(ose.signals(d, {**P, 'trigger': 'cross'})).tolist() == [30, 40]


def test_the_strike_is_100_in_the_money_of_the_nearest_50():
    d = day(close=24574.9)
    assert ose.contract_of(d, 0, 'CE', 100) == (NEAR, 24450, 'CE') and ose.contract_of(d, 0, 'PE', 100) == (NEAR, 24650, 'PE')
    assert ose.contract_of(day(close=24575), 0, 'PE', 0)[1] == 24600


@pytest.mark.parametrize('legs, want', [
    ([(20, 111)], (20, 110.0, 'Stop')),                                                     # traded through 110
    ([(20, 59)], (20, 60.0, 'Target')),
    ([(20, 79), (30, 101)], (30, 100.0, 'Stop at cost')),                                   # 20 % made, then back to cost
    ([(20, 81), (30, 109)], (SQ, 109.0, 'Square-off')),                                     # 19 % made: the stop stays at 110
    ([(20, 79), (30, 59)], (30, 60.0, 'Target')),
])
def test_exits(legs, want):
    assert ose.exit_of(bars(*legs), 15, 100.0, 10, 40, 20, SQ) == pytest.approx(want)


def test_gaps_fill_at_the_open_and_both_in_one_minute_is_the_stop():
    b = bars()
    b[:, 20] = 130, 131, 129, 130
    assert ose.exit_of(b, 15, 100.0, 10, 40, 20, SQ) == (20, 130.0, 'Stop')
    b[:, 20] = 50, 51, 49, 50
    assert ose.exit_of(b, 15, 100.0, 10, 40, 20, SQ) == (20, 50.0, 'Target')
    b[:, 20] = 100, 111, 55, 100
    assert ose.exit_of(b, 15, 100.0, 10, 40, 20, SQ)[2] == 'Stop'
    b[:, 20] = 100, 105, 79, 100                                                            # the minute that makes 20 % does not stop itself at cost
    assert ose.exit_of(b, 15, 100.0, 10, 40, 20, SQ) == (21, 100.0, 'Stop at cost')


def test_one_at_a_time_then_sells_again_and_slippage_costs_both_sides():
    t, _ = ose.run_day(day(rsi=30), P, lambda c, d: bars((20, 111)))
    assert t[0]['exit_time'][11:16] == '09:35' and t[1]['entry_time'][11:16] == '09:36' and t[0]['pnl'] == -10
    s, _ = ose.run_day(day(rsi_14=30), {**P, 'slippage_pct': 1.0}, lambda c, d: bars())
    assert (s[0]['entry_premium'], s[0]['exit_premium'], s[0]['pnl']) == (99.0, 101.0, -2.0)


def test_the_stop_follows_the_low_once_it_is_at_cost():
    ex = lambda *legs, **k: ose.exit_of(bars(*legs), 15, 100.0, 10, 0, 20, SQ, 20)
    assert ex((20, 79), (30, 100)) == (30, pytest.approx(99.0), 'Trailing stop')             # low 79 → stop 99
    assert ex((20, 79), (25, 60), (30, 81)) == (30, pytest.approx(80.0), 'Trailing stop')
    assert ex((20, 79), (25, 60), (30, 79)) == (SQ, 79.0, 'Square-off')
    b = bars((20, 79))
    b[:, 21] = 79, 95, 50, 60                                                               # its own low moves the stop from the NEXT minute
    b[:, 22] = 60, 71, 60, 71
    assert ose.exit_of(b, 15, 100.0, 10, 0, 20, SQ, 20) == (22, pytest.approx(70.0), 'Trailing stop')
    assert ose.exit_of(bars((20, 79), (30, 100)), 15, 100.0, 10, 0, 0, SQ, 20)[2] == 'Square-off'                      # no lock, no trail


def test_max_loss_is_the_nearer_of_the_two_stops():
    assert ose.exit_of(bars((20, 130)), 15, 100.0, 20, 0, 0, SQ, 0, 5) == (20, 105.0, 'Stop')
    assert ose.exit_of(bars((20, 130)), 15, 100.0, 20, 0, 0, SQ, 0, 50) == (20, 120.0, 'Stop')
    assert ose.exit_of(bars((20, 130)), 15, 100.0, 0, 0, 0, SQ, 0, 25) == (20, 125.0, 'Stop')


def test_no_sale_near_the_average_or_before_the_day_has_moved_or_just_after_a_loss():
    d = day(close=25010, rsi=30)                                                            # 0.04 % over the SMA
    assert ose.signals(d, {**P, 'min_gap_pct': 0.03}).any() and not ose.signals(d, {**P, 'min_gap_pct': 0.05}).any()
    d.moved = np.linspace(0, 1, ose.N_MIN)
    s = np.flatnonzero(ose.signals(d, {**P, 'min_range': 0.5}))
    assert s[0] == int(np.flatnonzero(d.moved > 0.5)[0])
    d.moved = None                                                                          # not known: trades
    assert ose.signals(d, {**P, 'min_range': 0.5}).any()
    t, _ = ose.run_day(day(rsi=30), {**P, 'cooldown': 15}, lambda c, d: bars((20, 111)))
    assert t[0]['exit_time'][11:16] == '09:35' and t[1]['entry_time'][11:16] == '09:51'     # 09:35 + 15, sold a minute after its candle


def test_the_day_range_is_read_against_the_ten_sessions_before():
    idx = pd.DatetimeIndex([t for d in pd.bdate_range('2026-10-01', periods=12) for t in pd.date_range(d + pd.Timedelta('9h15min'), periods=375, freq='min')])
    n = np.arange(len(idx)) % 375
    c = 25000 + np.where(n < 100, 0, 50.0)
    c[-1] = 25500                                                                           # the last candle of the last day
    df = pd.DataFrame({'open': c, 'high': c + 25, 'low': c - 25, 'close': c}, index=idx)
    got = ose.index_days(df, P, idx[0].date(), idx[-1].date())
    assert got[9].moved is None and got[10].moved[0] == 0.5 and got[10].moved[100] == 1.0 and got[11].moved[373] == 1.0 and got[11].moved[374] == 5.5


def test_an_option_that_does_not_trade_is_passed_over():
    b = bars()
    b[:, 15:18] = np.nan
    t, none = ose.run_day(day(rsi_14=30, rsi_60=30), P, lambda c, d: b)
    assert [x['entry_time'][11:16] for x in t] == ['10:16'] and none == 1
    assert ose.run_day(day(rsi_14=30), P, lambda c, d: None) == ([], 1)


def test_expiry_days_as_said_now_and_the_same_distance_in_the_thursday_years():
    cal = [d.date() for d in pd.bdate_range('2024-01-01', '2024-12-31')] + [d.date() for d in pd.bdate_range('2026-11-02', '2026-11-30')]
    nxt = lambda rule, side, d, e: ose.uses_next(rule, side, d, e, cal)
    for rule in ('video', 'weekday'):                                                       # expiry Tuesday 10 Nov 2026
        got = {s: [nxt(rule, s, date(2026, 11, n), NEAR) for n in (4, 5, 6, 9, 10)] for s in ('PE', 'CE')}      # Wed Thu Fri Mon Tue
        assert got == {'PE': [False, False, True, True, True], 'CE': [False, False, False, True, True]}
    thu = date(2024, 3, 14)                                                                 # an expiry Thursday
    assert [nxt('video', 'PE', thu - timedelta(days=n), thu) for n in (6, 3, 2, 1, 0)] == [False, False, True, True, True]
    assert [nxt('video', 'CE', thu - timedelta(days=n), thu) for n in (2, 1, 0)] == [False, True, True]
    assert nxt('next', 'CE', WED, NEAR) and not nxt('current', 'PE', NEAR, NEAR)


def test_the_lines_run_on_across_sessions_and_do_not_move_with_the_from_date():
    rng = np.random.default_rng(3)
    idx = pd.DatetimeIndex([t for d in pd.bdate_range('2026-10-01', periods=20) for t in pd.date_range(d + pd.Timedelta('9h15min'), periods=375, freq='min')])
    c = 25000 + np.cumsum(rng.normal(0, 4, len(idx)))
    df = pd.DataFrame({'open': c, 'high': c + 3, 'low': c - 3, 'close': c}, index=idx)
    whole = ose.index_days(df, P, idx[0].date(), idx[-1].date())
    late = ose.index_days(df[idx >= idx[375 * 8]], P, idx[-1].date(), idx[-1].date())
    assert whole[1].sma[0] == pytest.approx(c[176:376].mean())
    for k in ('sma', 'rsi', 'adx'):
        assert np.allclose(getattr(whole[-1], k), getattr(late[0], k), atol=1e-6)


# ── The sweep and the routes, on made-up sessions ────────────────────────────

GRID = dict(rsi_hi=(60.0, 65.0), adx_min=(0.0, 15.0), side=ose.SIDES, trigger=ose.TRIGGERS, sl_pct=(10.0, 20.0), target_pct=(20.0, 0.0), lock_pct=(0.0, 10.0, 20.0))


@pytest.fixture(scope='module')
def world():
    """(days, reader): NIFTY and options that wander; one contract in nine has no prices."""
    rng = np.random.default_rng(11)
    days = []
    for d in pd.bdate_range('2026-10-05', periods=14):
        c = 25000 + np.cumsum(rng.normal(0, 6, ose.N_MIN))
        days.append(ose.Day(d.date(), c, np.full(ose.N_MIN, 25000.0), np.clip(50 + np.cumsum(rng.normal(0, 5, ose.N_MIN)) % 70 - 35, 1, 99),
                            rng.uniform(5, 40, ose.N_MIN), {'PE': NEAR, 'CE': FAR}))
    made = {}

    def read(con, when):
        key = con, when
        if key not in made:
            r = np.random.default_rng(con[1] + when.toordinal() + (con[2] == 'CE'))
            c = 150 * np.exp(np.cumsum(r.normal(0, 0.02, ose.N_MIN)))
            o = np.concatenate(([150.0], c[:-1]))
            b = np.array([o, np.maximum(o, c) * 1.005, np.minimum(o, c) * 0.995, c])
            b[:, r.random(ose.N_MIN) < 0.1] = np.nan
            made[key] = None if con[1] % 450 == 0 else b
        return made[key]
    return days, read


def test_every_sweep_row_is_the_run_of_its_settings(world):
    days, read = world
    p, skip = {**P, 'slippage_pct': 0.3}, lambda ts: ts[:10] == '2026-10-08'
    res = ose.sweep(days, p, read, 65, 103.0, skip=skip, grid=GRID, keep=400, keep_net=400, min_trades=5)
    assert res['combos'] == 2 * 2 * 3 * 2 * 2 * 5 and len(res['rows']) > 100               # a lock at the target is no setting of its own
    for r in res['rows'][::7]:
        t = [x for d in days for x in ose.run_day(d, {**p, **{k: r[k] for k in ose.SWEPT}}, read)[0] if not skip(x['entry_time'])]
        got = ose.figures([round(round(x['pnl'] * 65, 2) - 103, 2) for x in t], [x['exit_reason'] for x in t], [x['entry_time'][:10] for x in t], res['half'])
        assert {k: r[k] for k in got} == got


def test_the_new_filters_are_swept_as_they_run(world):
    days, read = world
    rng = np.random.default_rng(5)
    for d in days:
        d.moved = np.maximum.accumulate(rng.uniform(0, 1.2, ose.N_MIN) * np.linspace(0, 1, ose.N_MIN))
    try:
        grid = dict(rsi_hi=(60.0,), adx_min=(0.0,), side=ose.SIDES, trigger=('level',), sl_pct=(10.0,), target_pct=(0.0,), lock_pct=(0.0, 8.0),
                    trail_pct=(0.0, 6.0), max_loss_pts=(0.0, 9.0), min_gap_pct=(0.0, 0.05), min_range=(0.0, 0.4), cooldown=(0, 15))
        res = ose.sweep(days, P, read, 65, 103.0, grid=grid, keep=400, min_trades=5)
        assert res['combos'] == 3 * 3 * 2 * 2 * 2 * 2 and len(res['rows']) > 60            # a trail without a lock is no setting of its own
        reasons = set()
        for r in res['rows']:
            t = [x for d in days for x in ose.run_day(d, {**P, **{k: r[k] for k in ose.SWEPT}}, read)[0]]
            reasons |= {x['exit_reason'] for x in t}
            got = ose.figures([round(round(x['pnl'] * 65, 2) - 103, 2) for x in t], [x['exit_reason'] for x in t], [x['entry_time'][:10] for x in t], res['half'])
            assert {k: r[k] for k in got} == got
        assert {'Trailing stop', 'Stop at cost', 'Stop'} <= reasons
    finally:
        for d in days:
            d.moved = None


def test_the_widest_entry_covers_every_contract_a_row_can_sell(world):
    days, read = world
    asked = set()
    for d in days:
        wide = set(ose.contracts_for(d, ose.widest({**P, 'rsi_lo': 45.0}, GRID)))
        ose.sweep([d], P, lambda c, when: asked.add((c, when)) or read(c, when), 65, 103.0, grid=GRID, min_trades=1)
        ose.run_day(d, {**P, 'rsi_lo': 45.0}, lambda c, when: asked.add((c, when)) or read(c, when))
        assert {c for c, when in asked if when == d.day} <= wide


class _Fetch:
    spent, budget, adapter = 3, 400, object()


@pytest.fixture
def client(monkeypatch, world):
    from route_app import build_route_app
    from trading_app.app.routes import api
    from trading_app.service import cpr_option_service as cos
    days, read = world

    class Reader:
        unread = days[2].day

        def __init__(self, *a):
            self.fetch = _Fetch()

        def __call__(self, con, when):
            if when == self.unread:
                raise ose.NotRead('x')
            return read(con, when)

        def drop(self, when):
            pass
    app = build_route_app()
    app.config.update(TESTING=True, SECRET_KEY='t')
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(cos, 'lot_size', lambda s: 65)
    monkeypatch.setattr(osd, 'load', lambda *a, **k: list(days))
    monkeypatch.setattr(osd, 'Reader', Reader)
    monkeypatch.setattr(ose, 'SWEEP_GRID', GRID)
    monkeypatch.setattr(ose.sweep, '__kwdefaults__', {**ose.sweep.__kwdefaults__, 'min_trades': 5})
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(username='t', user_authenticated=True, authenticated=True)
    return c


RUN = '/api/backtest/one-min-scalp'
DATES = {'start_date': '2026-10-01', 'end_date': '2026-10-30'}


def _go(c, url, **body):
    r = c.post(url, json={**DATES, **body}).get_json()
    assert r.get('success'), r
    for _ in range(600):
        d = c.get(f"/api/backtest/triple-supertrend/status/{r['task_id']}").get_json()
        if d['status'] != 'running':
            assert d['status'] == 'complete', d
            return d
        time.sleep(0.02)
    raise AssertionError('did not finish')


def test_backtest_of_a_board_row_shows_the_rows_figures(client):
    board = _go(client, RUN + '/optimise', lots=2)
    assert board['meta']['loaded'] == 13 and board['meta']['sessions'] == 14 and '1 of 14 days' in board['meta']['notes'][0]
    for r in [board['star']] + board['rows'][:5]:
        got = _go(client, RUN, lots=2, **{k: r[k] for k in ose.SWEPT})
        s = got['summary']
        assert (r['trades'], r['win'], r['pf'], r['dd']) == (s['total_trades'], s['win_rate'], s['profit_factor_rupees'], -s['max_drawdown_rupees'])
        assert r['net'] == pytest.approx(s['total_pnl_rupees'], abs=0.02) and r['score'] == s['score'] and r['cap_peak'] == 400000
        assert (r['targets'], r['stops'], r['at_cost'], r['trailed'], r['time_exits']) == (s['targets'], s['stops'], s['at_cost'], s['trailed'], s['time_exits'])
        assert all(t['qty'] == 130 and t['brokerage'] == 158 for t in got['trades'])
        assert sum(t['pnl_rupees'] for t in got['trades']) == pytest.approx(s['total_pnl_rupees'], abs=0.02)


def test_an_event_day_is_set_aside_in_both(client, monkeypatch):
    from trading_app.Backtest import event_blackout_filter as ebf
    monkeypatch.setattr(ebf, '_by_day', lambda: {'2026-10-08': [{'from': '09:00', 'until': '15:30', 'label': 'RBI', 'date': '2026-10-08', 'start': '10:00', 'end': '10:15'}]})
    got = _go(client, RUN)
    assert got['event_excluded'] and not any(t['entry_time'].startswith('2026-10-08') for t in got['trades'])
    assert _go(client, RUN + '/optimise')['star']['trades'] == len(got['trades'])


@pytest.mark.parametrize('bad', [{'side': 'x'}, {'trigger': 'x'}, {'expiry_rule': 'x'}, {'itm_pts': 75}, {'sl_pct': 'nan'}, {'lots': 28}, {'entry_until': '15:24'},
                                 {'square_off': '15:30'}, {'entry_from': '9:30'}, {'start_date': '2027-01-01'}, {'rsi_hi': 40}, {'capital_per_lot': 0}])
def test_a_wrong_form_is_refused(client, bad):
    r = client.post(RUN, json={**DATES, **bad})
    assert r.status_code == 400 and r.get_json()['error']


def test_the_page_carries_the_form_and_sends_what_the_route_reads():
    root = os.path.join(os.path.dirname(__file__), '..')
    html = open(os.path.join(root, 'templates/backtest.html'), encoding='utf-8').read()
    js = open(os.path.join(root, 'static/js/backtest.js'), encoding='utf-8').read()
    assert html.count('value="one_min_scalp"') == 1 and re.search(r"mine: .*'one_min_scalp'", js)
    assert '<option value="mine" selected>' in html and '<option value="one_min_scalp" selected>' in html      # the page opens on it
    body = js[js.index('function mscPayload()'):js.index('let _mscRun')]
    for k in (*ose.DEFAULTS, 'capital_per_lot', 'lots'):
        assert f'{k}:' in body, k
    ids = set(re.findall(r"v\('(msc\w+)'", body))
    for i in ids | {'oneMinScalpParamsRow', 'mscOptimisePanel', 'mscOptGrid', 'mscOptMeta', 'mscRecalcOptBtn'}:
        assert html.count(f'id="{i}"') == 1, i
    want = dict(mscRsiLo=35, mscRsiHi=65, mscAdx=15, mscSl=10, mscTarget=40, mscLock=20, mscSma=200, mscSlip=0)
    want.update(dict(zip(('mscTrail', 'mscMaxLoss', 'mscGap', 'mscRange', 'mscCool'), (20, 50, 0.05, 0.5, 15))))
    assert ose.PAGE_FILTERS == dict(trail_pct=20, max_loss_pts=50, min_gap_pct=0.05, min_range=0.5, cooldown=15) and not any(ose.DEFAULTS[k] for k in ose.PAGE_FILTERS)
    for i, v in want.items():
        assert re.search(rf'id="{i}" value="{v}"', html), i
