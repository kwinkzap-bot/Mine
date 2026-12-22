import pytest
"""🧱 CPR Stack Reversal engine (Backtest/cpr_stack_engine.py) on synthetic minutes."""
import numpy as np
import pandas as pd

from trading_app.Backtest import cpr_stack_engine as cse


def _day(day, o, h, l, c, path=None):
    """375 one-minute bars 09:15-15:29; `path` = closes to walk (else a straight o → c with h / l touched)."""
    idx = pd.date_range(f'{day} 09:15', f'{day} 15:29', freq='1min')
    n = len(idx)
    if path is None:
        closes = np.linspace(o, c, n)
        closes[n // 3] = h
        closes[2 * n // 3] = l
    else:
        closes = np.interp(np.linspace(0, len(path) - 1, n), np.arange(len(path)), path)
    opens = np.concatenate(([o], closes[:-1]))
    return pd.DataFrame({'open': opens, 'high': np.maximum(opens, closes) + 0.5,
                         'low': np.minimum(opens, closes) - 0.5, 'close': closes, 'volume': 0}, index=idx)


def _bars(minutes, mins=5):
    key = (minutes.index - pd.Timedelta(hours=9, minutes=15)).floor(f'{mins}min') + pd.Timedelta(hours=9, minutes=15)
    return minutes.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'),
                                    close=('close', 'last'))


def test_cpr_formula():
    z = cse.cpr_of(110, 90, 104)
    assert round(z['pivot'], 4) == round(304 / 3, 4)
    assert z['bc'] == 100 and round(z['tc'], 4) == round(2 * 304 / 3 - 100, 4)
    assert z['bot'] == 100 and z['top'] > z['bot']


def test_touching_and_gap():
    a = {'bot': 100, 'top': 101, 'pivot': 100.5}
    b = {'bot': 100.5, 'top': 102, 'pivot': 101}
    c = {'bot': 101.05, 'top': 102, 'pivot': 101.5}
    far = {'bot': 103, 'top': 104, 'pivot': 103.5}
    assert cse.gap_pct(a, b) < 0 and cse.touching(a, b, 0)
    assert cse.touching(a, c, 0.1) and not cse.touching(a, c, 0.0)
    assert not cse.touching(a, far, 0.1)


def _stack(n_flat):
    """`n_flat` balanced sessions closing at the pivot (narrow CPRs, all on top of each other) after trending ones."""
    days = pd.bdate_range('2026-01-05', periods=30)
    frames, price = [], 20000.0
    for k, d in enumerate(days):
        ds = d.strftime('%Y-%m-%d')
        if k < len(days) - n_flat - 1:            # trending: CPRs walk away from each other
            frames.append(_day(ds, price, price + 300, price - 20, price + 280))
            price += 300
        else:                                     # balanced: H/L symmetric, close at the middle
            frames.append(_day(ds, price, price + 100, price - 100, price))
    return pd.concat(frames), days


def test_qualify_counts_the_stack():
    m, days = _stack(3)
    cprs = cse.period_cprs(m, 'day')
    last = days[-1].strftime('%Y-%m-%d')
    assert cse.qualify(cprs[last], 0.1, 0.2, True) is None
    m4, days4 = _stack(5)
    last4 = days4[-1].strftime('%Y-%m-%d')
    assert cse.qualify(cse.period_cprs(m4, 'day')[last4], 0.1, 0.2, True) == 'more than 3'
    assert cse.qualify(cse.period_cprs(m4, 'day')[last4], 0.1, 0.2, False) is None
    assert cse.qualify(cse.period_cprs(m, 'day')[last], 0.1, 0.0, True) == 'not narrow'


def test_reversal_buy_off_the_cpr_and_supertrend_stop():
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    cprs = cse.period_cprs(m, 'day')
    z = cprs[last]['cpr']
    top = z['top']
    # The last day: opens 60 above the CPR, dips into it by 10:30, closes back above, rallies, then falls away.
    path = [top + 60, top + 40, top + 5, top - 3, top + 15, top + 40, top + 80, top + 120, top + 60, top - 80]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, top + 60, 0, 0, 0, path=path)])
    bars = _bars(m)
    stats = {}
    trades = cse.run(bars, m, last, last, 5, stats=stats, st_period=10, st_mult=3.0, st_agree=False, max_trades=1,
                     entry_rule='reversal')
    assert stats['qualified_days'] == 1
    assert len(trades) == 1
    t = trades[0]
    assert t['direction'] == 'BUY' and t['entry_price'] > top
    assert t['exit_reason'] in ('ST stop', 'Square-off 15:15')
    assert t['entry_time'] < t['exit_time']


def test_no_trade_on_a_day_that_does_not_qualify():
    m, days = _stack(5)                           # four touching → excluded
    last = days[-1].strftime('%Y-%m-%d')
    trades = cse.run(_bars(m), m, last, last, 5, exclude_more=True)
    assert trades == []


def test_an_entry_in_an_event_window_is_set_aside():
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    top = cse.period_cprs(m, 'day')[last]['cpr']['top']
    path = [top + 60, top + 40, top + 5, top - 3, top + 15, top + 40, top + 80, top + 120, top + 60, top - 80]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, top + 60, 0, 0, 0, path=path)])
    out = []
    ev = {'label': 'RBI', 'date': last, 'start': '09:00', 'end': '15:30', 'from': '09:00', 'until': '15:30'}
    trades = cse.run(_bars(m), m, last, last, 5, excluded=out, event_for=lambda _t: ev, st_agree=False,
                     entry_rule='reversal')
    assert trades == [] and 'RBI' in out[0]['event_blackout']
    assert out[0]['direction'] == 'BUY'
    assert len(out) == len({t['direction'] for t in out})      # one per side per window, not one per candle


def test_every_sweep_row_is_the_backtest_of_its_settings(monkeypatch):
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    top = cse.period_cprs(m, 'day')[last]['cpr']['top']
    path = [top + 60, top + 40, top + 5, top - 3, top + 15, top + 40, top + 80, top + 120, top + 60, top - 80]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, top + 60, 0, 0, 0, path=path)])
    monkeypatch.setattr(cse, 'SWEEP_GRID', {**cse.SWEEP_GRID, 'near_pct': (0.1,), 'narrow_pct': (0.2,),
                                            'tol_pct': (0.02,), 'st': ((10, 3.0), (7, 2.0))})
    first = days[0].strftime('%Y-%m-%d')
    pr = cse.Prep(_bars(m), m, 5, 'day')
    res, trades = cse.sweep(pr, first, last, {'entry_rule': 'reversal'})
    assert len(res) == len(cse.combos('reversal')) and any(keys for _d, keys in res)
    for d, keys in res:
        direct = cse.run(_bars(m), m, first, last, 5, entry_rule='reversal', **d)
        assert [cse.trade_key(t) for t in direct] == keys
        assert all(trades[k]['pnl'] == t['pnl'] for k, t in zip(keys, direct))


def test_score_reads_net_drawdown_and_win_rate():
    r = cse.score([100.0, -50.0, 200.0, -100.0])
    assert r['trades'] == 4 and r['net'] == 150 and r['dd'] == 100 and r['win'] == 50.0
    assert r['score'] == 1.5 and r['worst'] == -100 and r['pf'] == 2.0


def test_the_timeframe_picks_the_cpr_period():
    assert cse.CPR_BY_TF == {'5minute': 'day', '60minute': 'week'}
    ts = pd.Timestamp('2026-12-14 10:15')            # a Monday
    assert cse.period_key(ts, 'week') == cse.period_key(pd.Timestamp('2026-12-18 15:00'), 'week')
    assert cse.period_key(ts, 'week') != cse.period_key(pd.Timestamp('2026-12-11 15:00'), 'week')
    m, _days = _stack(3)
    weeks = cse.period_cprs(m, 'week')
    assert all(k.count('-W') == 1 for k in weeks)
    # this week's CPR is built from last week's high / low / close
    keys = sorted(weeks)
    prev = m[[cse.period_key(t, 'week') == keys[-2] for t in m.index]]
    z = cse.cpr_of(prev['high'].max(), prev['low'].min(), prev['close'].iloc[-1])
    assert weeks[keys[-1]]['cpr'] == z


def test_one_hour_weekly_is_positional_and_carries_overnight():
    assert cse.tf_rule('60minute') == {'cpr_period': 'week', 'positional': True}
    assert cse.tf_rule('5minute') == {'cpr_period': 'day', 'positional': False}
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    top = cse.period_cprs(m, 'day')[last]['cpr']['top']
    # the signal day dips into the CPR and closes back above, then the rally runs on into the next sessions
    path = [top + 60, top + 40, top + 5, top - 3, top + 15, top + 40, top + 80, top + 120, top + 150, top + 160]
    nxt = [d.strftime('%Y-%m-%d') for d in pd.bdate_range(pd.Timestamp(last) + pd.Timedelta(days=1), periods=3)]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, top + 60, 0, 0, 0, path=path),
                   _day(nxt[0], top + 160, 0, 0, 0, path=[top + 160, top + 200, top + 240]),
                   _day(nxt[1], top + 240, 0, 0, 0, path=[top + 240, top + 250, top + 245]),
                   _day(nxt[2], top + 245, 0, 0, 0, path=[top + 245, top + 100, top - 200])])
    pr = cse.Prep(_bars(m), m, 5, 'day')
    # SuperTrend pinned well under price until the last session's close, then above it: the stop is that close.
    line = np.full(len(pr.c), top - 1000.0)
    line[pr.day_range[nxt[2]][1] - 1] = top + 10_000.0
    pr._lines[(10, 3.0)] = line
    intraday = cse.run(None, m, last, last, 5, prep=pr, entry_rule='reversal')
    held = cse.run(None, m, last, last, 5, prep=pr, positional=True, entry_rule='reversal')
    assert len(intraday) == 1 and intraday[0]['exit_time'][:10] == last
    assert len(held) == 1 and held[0]['entry_time'] == intraday[0]['entry_time']
    assert held[0]['exit_time'][:10] > last and held[0]['days_held'] >= 1
    assert held[0]['exit_time'][:10] == nxt[2] and held[0]['exit_reason'] == 'ST stop'
    assert held[0]['exit_time'][11:16] == '15:30' and held[0]['positional'] is True
    assert intraday[0]['exit_reason'] == 'Square-off 15:15'


def test_cpr_carries_r1_s1_and_the_previous_high_low():
    z = cse.cpr_of(110, 90, 104)
    p = 304 / 3
    assert round(z['r1'], 6) == round(2 * p - 90, 6) and round(z['s1'], 6) == round(2 * p - 110, 6)
    assert z['ph'] == 110 and z['pl'] == 90


def _breakout_day(up_path_end):
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    z = cse.period_cprs(m, 'day')[last]['cpr']
    lvl = max(z['r1'], z['ph'])
    # opens just under the level, drifts, then closes through it and runs on
    path = [lvl - 30, lvl - 20, lvl - 25, lvl - 10, lvl + 15, lvl + 40, lvl + up_path_end]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, lvl - 30, 0, 0, 0, path=path)])
    return m, last, z, lvl


def test_breakout_buys_the_close_through_r1_and_the_previous_high():
    m, last, z, lvl = _breakout_day(80)
    pr = cse.Prep(_bars(m), m, 5, 'day')
    pr._lines[(10, 3.0)] = np.full(len(pr.c), lvl - 500.0)       # SuperTrend under price all day
    trades = cse.run(None, m, last, last, 5, prep=pr)            # entry_rule 'break' is the default
    assert len(trades) == 1
    t = trades[0]
    assert t['direction'] == 'BUY' and t['entry_rule'] == 'break'
    assert t['break_level'] == round(lvl, 2) and t['entry_price'] > lvl
    # the candle before the entry closed at or under the level: the FIRST close through it
    k = pr.idx.get_loc(pd.Timestamp(t['signal_date']))
    assert pr.c[k - 1] <= lvl < pr.c[k]
    # the same day read as a reversal finds nothing (it never came from above the CPR)
    assert cse.run(None, m, last, last, 5, prep=pr, entry_rule='reversal') == []


def test_breakout_combos_do_not_sweep_the_touch_tolerance():
    assert {d['tol_pct'] for d in cse.combos('break')} == {0.0}
    assert len(cse.combos('reversal')) == 3 * len(cse.combos('break'))


def test_adanient_oct_2020_breakout_from_the_users_chart():
    """The 1-hour chart the breakout entry was asked from: weekly CPRs stacked, the 29 Oct 15:15 candle closes
    through weekly R1 and last week's high. Reads the Fyers store; skipped where it is not on disk."""
    import os
    f = os.path.join(os.path.dirname(cse.__file__), '..', 'data', 'minute_candles', 'fyers_ADANIENT.pkl')
    if not os.path.exists(f):
        pytest.skip('no ADANIENT minutes on disk')
    m = pd.read_pickle(f)['df']
    m = m[~m.index.duplicated()].sort_index()
    m = m[(m.index >= '2020-08-01') & (m.index < '2021-01-01')]
    a = pd.Timedelta(hours=9, minutes=15)
    k = (m.index - a).floor('60min') + a
    b = m.groupby(k).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'),
                         close=('close', 'last')).dropna()
    tr = cse.run(b, m, '2020-10-26', '2020-10-30', 60, near_pct=0.35, narrow_pct=0.5, **cse.tf_rule('60minute'))
    assert [t['signal_date'] for t in tr] == ['2020-10-29 15:15']
    t = tr[0]
    assert t['direction'] == 'BUY' and t['entry_time'] == '2020-10-29 15:28:00'
    assert t['entry_price'] > max(t['r1'], t['prev_high'])
    assert t['days_held'] > 30 and t['exit_reason'] == 'ST stop'


def test_a_run_with_no_trades_says_why():
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    pr = cse.Prep(_bars(m), m, 5, 'day')
    # the stack holds on the last day, but nothing on it closes through R1 + the previous high
    why = cse.explain_no_trades(pr, last, last, {'cpr_period': 'day'})
    assert 'stacked on 1 of 1 days' in why and 'R1' in why
    # narrow 0 → never stacks; the reason counts the sessions and names looser settings that would
    why = cse.explain_no_trades(pr, last, last, {'cpr_period': 'day', 'narrow_pct': 0.0})
    assert why.startswith('The 3 CPRs never stacked') and 'not narrow' in why
    assert cse.explain_no_trades(pr, '2030-01-01', '2030-01-02', {}) .startswith('No candles')


def test_one_hour_sweeps_its_own_weekly_steps():
    h1 = cse.combos('break', '60minute')
    assert {d['near_pct'] for d in h1} == set(cse.SWEEP_GRID_BY_TF['60minute']['near_pct'])
    assert {d['narrow_pct'] for d in h1} == set(cse.SWEEP_GRID_BY_TF['60minute']['narrow_pct'])
    assert {d['near_pct'] for d in cse.combos('break')} == set(cse.SWEEP_GRID['near_pct'])
    assert cse.MIN_TRADES_BY_TF['60minute'] < cse.MIN_TRADES


def test_run_hands_out_its_own_copies_of_the_shared_trades():
    """A Prep keeps each trade for every combo of a sweep; changing a run's trade must not reach the next run."""
    m, days = _stack(3)
    last = days[-1].strftime('%Y-%m-%d')
    top = cse.period_cprs(m, 'day')[last]['cpr']['top']
    path = [top + 60, top + 40, top + 5, top - 3, top + 15, top + 40, top + 80, top + 120, top + 60, top - 80]
    m = pd.concat([m[m.index.strftime('%Y-%m-%d') != last], _day(last, top + 60, 0, 0, 0, path=path)])
    pr = cse.Prep(_bars(m), m, 5, 'day')
    kw = dict(prep=pr, entry_rule='reversal', st_agree=False)
    first = cse.run(None, m, last, last, 5, **kw)
    assert first
    pnl = first[0]['pnl']
    first[0]['pnl'] = 1e9
    assert cse.run(None, m, last, last, 5, **kw)[0]['pnl'] == pnl


def test_the_closing_session_after_15_29_is_not_part_of_any_candle():
    """INDHOTEL 2026-12-18: 903.95 at 15:29, the official close 904.7 printed at 15:39. The 1-hour 15:15 candle closes at
    15:28, where live decides it (since 2026-12-22), and the 5-minute one at 15:30: never on the closing session."""
    import pandas as pd
    from trading_app.Backtest import cpr_stack_engine as cse
    day = pd.Timestamp('2026-12-18')
    idx = pd.date_range(day + pd.Timedelta(hours=9, minutes=15), day + pd.Timedelta(hours=15, minutes=39), freq='1min')
    m = pd.DataFrame({'open': 900.0, 'high': 901.0, 'low': 899.0, 'close': 900.0, 'volume': 0.0}, index=idx)
    m.loc[day + pd.Timedelta(hours=15, minutes=29), ['high', 'close']] = [904.0, 903.95]
    m.loc[m.index.hour * 60 + m.index.minute >= 15 * 60 + 30, ['open', 'high', 'low', 'close']] = 904.7
    key = (m.index - pd.Timedelta(hours=9, minutes=15)).floor('60min') + pd.Timedelta(hours=9, minutes=15)
    bars = m.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'))
    assert bars['close'].iloc[-1] == 904.7                     # what the store's minutes gave before
    pr = cse.Prep(bars, m, 60)
    assert pr.c[-1] == 900.0 and pr.h[-1] == 901.0 and len(pr.c) == len(bars) and pr.endm[-1] == 15 * 60 + 28
    assert (pr.mi.hour * 60 + pr.mi.minute).max() == 15 * 60 + 29
    # 5-minute candles made only of the closing session are dropped
    key5 = (m.index - pd.Timedelta(hours=9, minutes=15)).floor('5min') + pd.Timedelta(hours=9, minutes=15)
    b5 = m.groupby(key5).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'))
    pr5 = cse.Prep(b5, m, 5)
    assert pd.Timestamp(pr5.idx[-1]).strftime('%H:%M') == '15:25' and pr5.c[-1] == 903.95
