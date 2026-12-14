"""3 SuperTrend Touch backtest (Backtest/triple_supertrend_engine.py) — pure, no broker.

The fixture is LUPIN's Fyers daily bars 2018-01-01 → 2026-11-30, the stock the
user's eight sample candles were taken from."""
import os

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import triple_supertrend_engine as e
from trading_app.filters import triple_supertrend_scanner as ts

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'lupin_daily_fyers.csv')
SAMPLES = {  # the user's eight, with the side each one trades
    '2019-08-23': 'up', '2022-12-20': 'up', '2023-12-21': 'up', '2024-09-23': 'up',
    '2025-02-07': 'down', '2025-04-24': 'down', '2025-08-14': 'down', '2026-04-02': 'up',
}


@pytest.fixture(scope='module')
def lupin():
    return pd.read_csv(FIXTURE, index_col='date', parse_dates=True)


def test_every_sample_candle_is_a_signal_on_its_side(lupin):
    got = {s['date']: s['side'] for s in e.signals(lupin, '2019-01-01', '2026-11-30')}
    assert {d: got.get(d) for d in SAMPLES} == SAMPLES


def test_the_sample_that_stopped_short_needs_the_tolerance(lupin):
    exact = {s['date'] for s in e.signals(lupin, '2024-09-01', '2024-09-30', tol_pct=0)}
    assert '2024-09-23' not in exact


def test_signals_rest_on_the_scanners_touch(lupin):
    # One rule, two drivers: each signal's touch day is the scanner's touch
    # (any shape); the signal candle is strong the trade's way.
    for s in e.signals(lupin, '2025-01-01', '2026-11-30'):
        touch_row = ts.evaluate(lupin, s['touch_date'])
        assert ts.touch(touch_row, s['side'], ts.DEFAULT_TOL, 0.0)
        assert e.strong_candle(s, s['side'], ts.DEFAULT_WICK, 'any')
        assert s['date'] >= s['touch_date']


def test_a_candle_that_opened_on_the_line_and_ran_is_not_a_rejection():
    row = {'open': 100.0, 'high': 110.0, 'low': 99.5, 'close': 109.0, 'all_dir': 1,
           'st_3': 100.0, 'st_3_5': 98.0, 'st_4': 96.0}
    assert ts.touch(row, 'up', 0.1, 0) == ['10,3']
    assert ts.rejection_wick_pct(row, 'up') < 25
    assert ts.touch(row, 'up', 0.1, 25) is None


def test_trades_exit_on_a_close_beyond_the_far_line_and_never_overlap(lupin):
    trades = e.run_symbol(lupin, '2019-01-01', '2026-11-30', entry='next_open', overlap=False)
    assert trades
    df = lupin.sort_index()
    lines, _, _ = e._lines(df)
    far = pd.Series(lines[2], index=df.index.normalize())
    prev_exit = None
    for t in trades:
        entry_day = pd.Timestamp(t['entry_time'][:10])
        exit_day = pd.Timestamp(t['exit_time'][:10])
        assert prev_exit is None or entry_day > prev_exit
        prev_exit = exit_day
        assert entry_day > pd.Timestamp(t['signal_date'])          # next open
        assert t['entry_price'] == pytest.approx(df.loc[entry_day, 'open'], abs=0.01)
        if t['exit_reason'] == 'ST stop':
            close = df.loc[exit_day, 'close']
            assert t['exit_price'] == pytest.approx(close, abs=0.01)
            assert (close < far[exit_day]) if t['direction'] == 'BUY' else (close > far[exit_day])
        sign = 1 if t['direction'] == 'BUY' else -1
        assert t['pnl'] == pytest.approx(sign * (t['exit_price'] - t['entry_price']), abs=0.02)


def test_a_target_fills_at_the_level_or_the_gap_open(lupin):
    trades = e.run_symbol(lupin, '2019-01-01', '2026-11-30', rr=2.0)
    hits = [t for t in trades if t['exit_reason'] == 'Target']
    assert hits
    for t in hits:
        if t['direction'] == 'BUY':
            assert t['exit_price'] >= t['target_price'] - 0.01
        else:
            assert t['exit_price'] <= t['target_price'] + 0.01


def test_direction_filter_and_close_entry(lupin):
    buys = e.run_symbol(lupin, '2019-01-01', '2026-11-30', direction='buy')
    assert buys and all(t['direction'] == 'BUY' for t in buys)
    at_close = e.run_symbol(lupin, '2019-01-01', '2026-11-30', entry='close')
    for t in at_close:
        assert t['entry_time'][:10] == t['signal_date']


def test_synthetic_uptrend_touch_trades_until_the_far_line_breaks():
    n = 120
    c = np.r_[np.linspace(100, 200, 80), np.linspace(199, 150, 40)]
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({'open': o, 'high': np.maximum(o, c) + 1, 'low': np.minimum(o, c) - 1,
                       'close': c}, index=pd.bdate_range('2025-01-01', periods=n))
    lines, _, _ = e._lines(df)
    k = 70                                           # make day 70 a rejection off the 10,3 line
    day = df.index[k]
    df.loc[day, 'low'] = lines[0][k] - 3
    df.loc[day, 'open'] = df.loc[day, 'close'] - 0.5
    trades = e.run_symbol(df, df.index[60].strftime('%Y-%m-%d'), df.index[-1].strftime('%Y-%m-%d'),
                          entry='next_open')
    assert trades and trades[0]['signal_date'] == day.strftime('%Y-%m-%d')
    assert trades[0]['exit_reason'] in ('ST stop', 'Open at end')


def test_every_sweep_combo_equals_the_backtest_of_it(lupin):
    sweep = e.sweep_symbol(lupin, '2019-01-01', '2026-11-30')
    assert len(sweep) == e.OPT_COMBOS
    assert all(key[-1] is False for key in sweep)          # one trade per stock at a time
    for n, (key, rows) in enumerate(sorted(sweep.items(), key=repr)):
        if n % 17:                     # a spread sample: every combo would be minutes
            continue
        direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr, overlap = key
        direct = e.run_symbol(lupin, '2019-01-01', '2026-11-30', direction, tol, wick, entry, rr,
                              break_days=bdays, color=color, confirm_days=confirm, overlap=overlap,
                              gap=gap, buffer_pct=buf)
        assert rows == [(t['entry_time'], t['direction'], t['pnl'], t['entry_price'], t['exit_price'],
                         t['exit_time']) for t in direct], key


def test_score_combos_ranks_by_net_and_drops_thin_combos():
    rows = [('2025-01-0%dT09:15:00' % d, 'BUY', 100.0 - 50 * (d % 2), 400.0 - 200 * (d % 2))
            for d in range(1, 10)]
    per = {('both', 0.1, 25.0, 'any', 1, 'break', 1, 'skip', 0.5, None, False): rows * 4,
           ('buy', 0.1, 25.0, 'any', 1, 'break', 1, 'skip', 0.5, 2.0, False): rows[:3]}
    out = e.score_combos(per, '2025-01-05', min_trades=5)
    assert len(out) == 1 and out[0]['rr'] == 'none' and out[0]['total_trades'] == 36
    assert out[0]['net_pnl_rupees'] == round(sum(r[2] for r in rows) * 4, 2)
    assert out[0]['recent_trades'] == 20


def test_capital_sizing_buys_whole_shares_up_to_the_amount():
    qty, gross, charges = e.size_trade(2111.0, 2200.0, 'BUY', 89.0, 10000)
    assert qty == 4 and gross == 356.0                     # 4 × 2,111 = 8,444 ≤ 10,000
    # STT 0.1 % of 17,244 + stamp on the buy + DP ₹15.93 + exchange/SEBI/GST.
    assert charges == e.delivery_charges(8444.0, 8800.0)
    assert 33 < charges < 36
    assert e.size_trade(10550.0, 10600.0, 'BUY', 50.0, 10000) is None   # one share > ₹10,000
    # A short books the buy-back as the buy side.
    assert e.size_trade(500.0, 480.0, 'SELL', 20.0, 10000)[2] == e.delivery_charges(480.0 * 20, 500.0 * 20)


def test_zero_capital_falls_back_to_lots():
    assert e.size_trade(2111.0, 2200.0, 'BUY', 89.0, 0, lot_size=350, lots=2) == (700, 62300.0, 300.0)


def test_every_sample_is_entered_at_its_level_on_the_next_days_break(lupin):
    df = lupin.sort_index()
    # Every signal (overlap), so a sample inside an earlier trade is still read.
    skip = {t['signal_date']: t for t in e.run_symbol(lupin, '2019-01-01', '2026-11-30', overlap=True,
                                                      buffer_pct=0)}
    at_open = {t['signal_date']: t for t in e.run_symbol(lupin, '2019-01-01', '2026-11-30', gap='open',
                                                         overlap=True, buffer_pct=0)}
    for day, side in SAMPLES.items():
        i = df.index.get_loc(pd.Timestamp(day))
        sig, nxt = df.iloc[i], df.iloc[i + 1]
        level = sig['high'] if side == 'up' else sig['low']
        gapped = nxt['open'] > level if side == 'up' else nxt['open'] < level
        t = at_open[day]
        assert t['entry_time'][:10] == df.index[i + 1].strftime('%Y-%m-%d')
        assert t['entry_price'] == pytest.approx(nxt['open'] if gapped else level, abs=0.01)
        if gapped:
            assert day not in skip                     # never traded at the level
        else:
            assert skip[day]['entry_price'] == pytest.approx(level, abs=0.01)


def test_no_break_no_trade_and_a_gap_is_skipped(lupin):
    # Every signal: traded iff the next session trades through it without
    # opening past it (or opening past it, with gap='open').
    df = lupin.sort_index()
    p = e._Prep(df, '2026-11-30')
    for sig in e.signals(df, '2019-01-01', '2026-11-30'):
        i = sig['i']
        nxt = df.iloc[i + 1]
        if sig['side'] == 'up':
            broke, gapped = nxt['high'] > sig['high'], nxt['open'] > sig['high']
        else:
            broke, gapped = nxt['low'] < sig['low'], nxt['open'] < sig['low']
        assert (e._simulate(p, sig, 'break', None, 1, 'skip', 0.0) is not None) == (broke and not gapped), sig['date']
        assert (e._simulate(p, sig, 'break', None, 1, 'open', 0.0) is not None) == broke, sig['date']


def test_cochinship_like_red_touch_that_never_breaks_is_not_traded():
    # 2026-11-20: red candle touching the green line, next day falls away.
    c = np.r_[np.linspace(900, 1150, 70), [1138.2, 1125.0, 1090.0, 1082.0]]
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({'open': o, 'high': np.maximum(o, c) + 5, 'low': np.minimum(o, c) - 5,
                       'close': c}, index=pd.bdate_range('2026-08-01', periods=len(c)))
    lines, _, _ = e._lines(df)
    k = 71
    day = df.index[k]
    df.loc[day, ['open', 'high', 'low', 'close']] = [1138.2, 1144.8, lines[0][k] - 1, 1125.0]
    df.loc[df.index[k + 1], 'high'] = 1138.1           # never above 1,144.8
    start, end = df.index[60].strftime('%Y-%m-%d'), df.index[-1].strftime('%Y-%m-%d')
    sigs = [s['date'] for s in e.signals(df, start, end, tol_pct=0.5, min_wick_pct=0)]
    assert day.strftime('%Y-%m-%d') in sigs
    assert all(t['signal_date'] != day.strftime('%Y-%m-%d')
               for t in e.run_symbol(df, start, end, tol_pct=0.5, min_wick_pct=0))
    assert any(t['signal_date'] == day.strftime('%Y-%m-%d')
               for t in e.run_symbol(df, start, end, tol_pct=0.5, min_wick_pct=0, entry='close'))


def test_colour_match_keeps_only_green_buys_and_red_sells(lupin):
    df = lupin.sort_index()
    for s in e.signals(df, '2019-01-01', '2026-11-30', color='match'):
        assert (s['close'] > s['open']) if s['side'] == 'up' else (s['close'] < s['open'])
    got = {s['date'] for s in e.signals(df, '2019-01-01', '2026-11-30', color='match')}
    assert {'2022-12-20', '2025-02-07', '2025-04-24'}.isdisjoint(got)


RELIANCE = os.path.join(os.path.dirname(__file__), 'fixtures', 'reliance_daily_fyers.csv')


@pytest.fixture(scope='module')
def reliance():
    return pd.read_csv(RELIANCE, index_col='date', parse_dates=True)


def test_reliance_a_strong_sell_candle_is_its_own_signal(reliance):
    # 2026-07-20: green, 74 % upper wick into the red line, closed below all three.
    t = {x['signal_date']: x for x in e.run_symbol(reliance, '2026-01-01', '2026-11-30', overlap=True,
                                                   buffer_pct=0)}
    x = t['2026-07-20']
    assert x['direction'] == 'SELL' and x['entry_time'][:10] == '2026-07-21'
    assert x['entry_price'] == pytest.approx(1314.9, abs=0.01)          # under its low


def test_reliance_a_strong_buy_candle_touch_waits_for_the_next_sell_candle(reliance):
    # 2026-03-09: a strong GREEN candle into the red line (9 % wick) is not a sell
    # candle; 03-10 (red, still below all three) is the signal; 03-11 breaks 1,400.6.
    sigs = {s['date']: s for s in e.signals(reliance, '2026-03-01', '2026-03-31')}
    assert '2026-03-09' not in sigs
    assert sigs['2026-03-10']['touch_date'] in ('2026-03-09', '2026-03-10')
    t = {x['signal_date']: x for x in e.run_symbol(reliance, '2026-03-01', '2026-11-30', buffer_pct=0)}
    assert t['2026-03-10']['entry_time'][:10] == '2026-03-11'
    assert t['2026-03-10']['entry_price'] == pytest.approx(1400.6, abs=0.01)
    # Touch candle only: nothing comes of the 03-09 touch.
    only = {s['date'] for s in e.signals(reliance, '2026-03-09', '2026-03-09', confirm_days=0)}
    assert not only


def test_reliance_a_gap_past_the_level_is_not_chased(reliance):
    # 2026-03-06's low 1,390.3; 03-09 OPENED at 1,375 — never traded at the level.
    skip = {x['signal_date'] for x in e.run_symbol(reliance, '2026-03-01', '2026-11-30', buffer_pct=0)}
    at_open = {x['signal_date']: x for x in e.run_symbol(reliance, '2026-03-01', '2026-11-30', gap='open',
                                                         buffer_pct=0)}
    assert '2026-03-06' not in skip
    assert at_open['2026-03-06']['entry_price'] == pytest.approx(1375.0, abs=0.01)


def test_one_at_a_time_skips_a_signal_inside_an_open_trade(reliance):
    every = {x['signal_date'] for x in e.run_symbol(reliance, '2026-06-01', '2026-11-30', overlap=True,
                                                    buffer_pct=0)}
    default = e.run_symbol(reliance, '2026-06-01', '2026-11-30')     # one per stock: the rule
    assert '2026-07-20' in every and '2026-07-20' not in {x['signal_date'] for x in default}
    for a, b in zip(default, default[1:]):
        assert b['entry_time'][:10] > a['exit_time'][:10]


CDSL = os.path.join(os.path.dirname(__file__), 'fixtures', 'cdsl_daily_fyers.csv')


@pytest.fixture(scope='module')
def cdsl():
    return pd.read_csv(CDSL, index_col='date', parse_dates=True)


def test_cdsl_entry_day_closing_through_a_line_exits_that_day(cdsl):
    # 2026-09-11's high 1,360.0; 09-15 traded 1,361.3, closed 1,311 with two lines turned red.
    t = {x['signal_date']: x for x in e.run_symbol(cdsl, '2026-09-01', '2026-11-30', buffer_pct=0)}
    x = t['2026-09-11']
    assert x['entry_time'][:10] == '2026-09-15' and x['entry_price'] == pytest.approx(1360.0, abs=0.01)
    assert x['exit_reason'] == 'Invalid (same day)' and x['exit_time'][:10] == '2026-09-15'
    assert x['exit_price'] == pytest.approx(1311.0, abs=0.01)


def test_cdsl_a_breakout_buffer_skips_the_poke(cdsl):
    # 1,361.3 is 0.1 % over 1,360.0: under any buffer above that, no entry.
    for b in (0.25, 0.5, 1.0):
        assert '2026-09-11' not in {x['signal_date'] for x in
                                    e.run_symbol(cdsl, '2026-09-01', '2026-11-30', buffer_pct=b)}


def test_buffered_entry_fills_at_the_buffered_level(lupin):
    for t in e.run_symbol(lupin, '2019-01-01', '2026-11-30', buffer_pct=0.5):
        if t['entry_time'].endswith('T12:00:00'):             # filled inside the day, not on a gap
            want = t['signal_high'] * 1.005 if t['direction'] == 'BUY' else t['signal_low'] * 0.995
            assert t['entry_price'] == pytest.approx(want, abs=0.01)


def test_hdfcbank_a_candle_that_never_reached_the_line_is_not_a_touch():
    # 2025-11-07: low 974.75, the (10,3) line 970.5 — 0.44 % above it. Read as a
    # touch only under the 0.5 % tolerance the page no longer offers.
    df = pd.read_csv(os.path.join(os.path.dirname(__file__), 'fixtures', 'hdfcbank_daily_fyers.csv'),
                     index_col='date', parse_dates=True)
    for tol in e.OPT_TOL:
        assert tol <= ts.MAX_TOL
        sigs = e.signals(df, '2025-11-01', '2025-11-30', tol_pct=tol, min_wick_pct=0)
        assert '2025-11-07' not in {s['touch_date'] for s in sigs}
    assert '2025-11-07' in {s['touch_date'] for s in
                            e.signals(df, '2025-11-01', '2025-11-30', tol_pct=0.5, min_wick_pct=0)}


def test_array_scoring_matches_summarize_trades():
    from trading_app.Backtest.thirty_min_fakeout_engine import summarize_trades
    rng = np.random.default_rng(7)
    rows = []
    for k in range(400):
        gross = float(rng.normal(50, 400))
        rows.append((f'20{18 + k % 9:02d}-0{1 + k % 9}-1{k % 10}T12:00:00', 'BUY', gross - 37, gross))
    out = e.score_combos({('both', 0.1, 25.0, 'any', 1, 'break', 1, 'skip', 0.5, None, False): rows},
                         '2024-01-01', min_trades=1)[0]
    ref = summarize_trades([{'pnl': r[2], 'result': 'WIN' if r[3] > 0 else 'LOSS'}
                            for r in sorted(rows, key=lambda r: r[0])])
    assert out['total_trades'] == ref['total_trades'] and out['wins'] == ref['wins']
    assert out['net_pnl_rupees'] == pytest.approx(ref['total_pnl'], abs=0.01)
    assert out['profit_factor_rupees'] == ref['profit_factor']
    assert out['max_drawdown_rupees'] == pytest.approx(ref['max_drawdown'], abs=0.01)


def test_trades_for_is_the_backtest_of_each_key(lupin):
    keys = [('buy', 0.1, 25.0, 'any', 1, 'break', 1, 'skip', 0.5, None, False),
            ('both', 0.0, 40.0, 'match', 2, 'break', 2, 'skip', 0.0, 2.0, False),
            ('sell', 0.05, 0.0, 'any', 0, 'break', 1, 'skip', 1.0, 1.5, False)]
    got = e.trades_for(lupin, '2019-01-01', '2026-11-30', keys)
    for key in keys:
        direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr, overlap = key
        direct = e.run_symbol(lupin, '2019-01-01', '2026-11-30', direction, tol, wick, entry, rr,
                              break_days=bdays, color=color, confirm_days=confirm, overlap=overlap,
                              gap=gap, buffer_pct=buf)
        assert [(t['entry_time'], t['pnl']) for t in got[key]] == [(t['entry_time'], t['pnl']) for t in direct]
        assert e.row_key({**dict(zip(('direction', 'tol_pct', 'min_wick_pct', 'color', 'confirm_days',
                                      'entry', 'break_days', 'gap', 'buffer_pct'), key[:9])),
                          'rr': key[9] or 'none', 'overlap': key[10]}) == key



def _t(sym, entry, exit_):
    return {'symbol': sym, 'entry_time': entry + 'T12:00:00', 'exit_time': exit_ + 'T15:30:00'}


def test_cap_skips_entries_while_the_slots_are_full():
    trades = [_t('B', '2025-01-01', '2025-01-10'), _t('A', '2025-01-01', '2025-01-05'),
              _t('C', '2025-01-03', '2025-01-04'),          # 2 open: skipped at cap 2
              _t('D', '2025-01-05', '2025-01-06'),          # A exits 01-05 at the CLOSE: still held, skipped
              _t('E', '2025-01-06', '2025-01-08')]          # A gone: taken
    taken, skipped = e.apply_cap(trades, 2)
    assert [t['symbol'] for t in taken] == ['B', 'A', 'E'] and skipped == 2
    assert e.apply_cap(trades, 0) == (trades, 0)
    # Same-day ties go by symbol name: with one slot, A beats B.
    assert [t['symbol'] for t in e.apply_cap(trades[:2], 1)[0]] == ['A']


def test_capped_scoring_equals_scoring_the_capped_trades():
    rng = np.random.default_rng(3)
    trades = []
    for k in range(300):
        d0 = 1 + int(rng.integers(0, 200))
        start = (pd.Timestamp('2024-01-01') + pd.Timedelta(days=d0)).strftime('%Y-%m-%d')
        end = (pd.Timestamp(start) + pd.Timedelta(days=int(rng.integers(0, 30)))).strftime('%Y-%m-%d')
        g = float(rng.normal(30, 300))
        trades.append({**_t(f'S{k % 40:02d}', start, end), 'net': g - 37, 'gross': g})
    syms = sorted({t['symbol'] for t in trades})
    rows = e.ComboRows()
    for s in syms:
        mine = [t for t in trades if t['symbol'] == s]
        rows.add([e.time_key(t['entry_time']) for t in mine], [t['net'] for t in mine],
                 [t['gross'] for t in mine], [e.time_key(t['exit_time']) for t in mine], syms.index(s))
    key = ('both', 0.1, 25.0, 'any', 1, 'break', 1, 'skip', 0.5, None, False)
    got = e.score_arrays({key: rows}, '2024-06-01', min_trades=1, max_open=5)[0]
    taken, skipped = e.apply_cap(trades, 5)
    assert skipped > 0 and got['total_trades'] == len(taken)
    assert got['net_pnl_rupees'] == pytest.approx(sum(t['net'] for t in taken), abs=0.01)



def test_compounding_slots_follow_the_booked_equity():
    # Start 2 × ₹10,000. A's +₹10,000 is booked at its exit (01-05): from 01-06 there are 3 slots.
    tr = [dict(_t('A', '2025-01-01', '2025-01-05'), pnl_rupees=10000.0),
          dict(_t('B', '2025-01-01', '2025-01-20'), pnl_rupees=0.0),
          dict(_t('C', '2025-01-03', '2025-01-20'), pnl_rupees=0.0),     # 2 open, 2 slots: skipped
          dict(_t('D', '2025-01-06', '2025-01-20'), pnl_rupees=0.0),     # A booked: 3 slots, 1 open → taken
          dict(_t('E', '2025-01-07', '2025-01-20'), pnl_rupees=0.0)]     # 2 open of 3 → taken
    info = {}
    taken, skipped = e.apply_cap(tr, 2, unit=10000, info=info)
    assert [t['symbol'] for t in taken] == ['A', 'B', 'D', 'E'] and skipped == 1
    assert info['start_equity'] == 20000 and info['end_equity'] == 30000 and info['max_slots'] == 3
    # Fixed: the same trades at a flat 2.
    assert [t['symbol'] for t in e.apply_cap(tr, 2)[0]] == ['A', 'B', 'D']


def test_a_loss_shrinks_the_slots():
    tr = [dict(_t('A', '2025-01-01', '2025-01-02'), pnl_rupees=-15000.0),
          dict(_t('B', '2025-01-03', '2025-01-20'), pnl_rupees=0.0),
          dict(_t('C', '2025-01-04', '2025-01-20'), pnl_rupees=0.0)]      # 3 - 1.5 = 1.5 → 1 slot
    info = {}
    taken, _ = e.apply_cap(tr, 3, unit=10000, info=info)
    assert [t['symbol'] for t in taken] == ['A', 'B'] and info['min_slots'] == 1


def _synthetic_minutes(days=60, seed=11):
    rng = np.random.default_rng(seed)
    idx, price, rows = [], 20000.0, []
    for d in pd.bdate_range('2026-01-01', periods=days):
        drift = rng.normal(0, 0.4)
        for m in range(375):                                  # 09:15 .. 15:29
            ts = d + pd.Timedelta(hours=9, minutes=15 + m)
            o = price
            price = max(1000.0, price + drift + rng.normal(0, 6))
            hi, lo = max(o, price) + abs(rng.normal(0, 3)), min(o, price) - abs(rng.normal(0, 3))
            idx.append(ts)
            rows.append((o, hi, lo, price))
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx), columns=['open', 'high', 'low', 'close'])


def _bars(minutes, n):
    anchor = pd.Timedelta(hours=9, minutes=15)
    key = (minutes.index - anchor).floor(f'{n}min') + anchor
    return minutes.groupby(key).agg(open=('open', 'first'), high=('high', 'max'),
                                    low=('low', 'min'), close=('close', 'last'))


@pytest.mark.parametrize('n', [3, 5, 15])
def test_intraday_trades_respect_the_session(n):
    mins = _synthetic_minutes()
    bars = _bars(mins, n)
    trades = e.run_intraday(bars, mins, '2026-01-15', '2026-03-31', n, direction='both', buffer_pct=0.05)
    assert trades
    prev_exit = None
    for t in trades:
        ent, ex = pd.Timestamp(t['entry_time']), pd.Timestamp(t['exit_time'])
        assert ent.date() == ex.date()                              # squared off the same day
        assert ent.strftime('%H:%M') < '15:00' and ex.strftime('%H:%M') <= '15:15'
        assert prev_exit is None or ent > prev_exit                 # one trade at a time
        prev_exit = ex
        level = t['signal_high'] * 1.0005 if t['direction'] == 'BUY' else t['signal_low'] * 0.9995
        assert t['entry_price'] == pytest.approx(level, abs=0.01)    # gaps skipped: always at the level
        if t['intrabar_entry']:                                     # the minute that crossed it
            row = mins.loc[ent]
            assert (row['high'] > level) if t['direction'] == 'BUY' else (row['low'] < level)
        assert t['exit_reason'] in ('ST stop', 'Invalid (same day)', 'Square-off 15:15', 'Target')


def test_intraday_sweep_equals_run_intraday_for_its_keys():
    mins = _synthetic_minutes(days=40)
    bars = _bars(mins, 5)
    table, combos = e.sweep_intraday(bars, mins, '2026-01-10', '2026-02-28', 5)
    assert len(combos) == e.IOPT_COMBOS
    for n, (key, ids) in enumerate(sorted(combos.items(), key=repr)):
        if n % 97:
            continue
        direction, tol, wick, color, confirm, _entry, bdays, gap, buf, rr, _ov = key
        direct = e.run_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, direction, tol, wick, color,
                                confirm, bdays, buf, gap, rr)
        assert [(t['entry_time'], t['pnl']) for t in direct] == [(table[i]['entry_time'], table[i]['pnl'])
                                                                  for i in ids], key


def test_trend_filter_keeps_only_vwap_side_and_trending_signals():
    mins = _synthetic_minutes()
    bars = _bars(mins, 3).sort_index()
    sigs = e.signals(bars, '2026-01-15', '2026-03-31', 'both', 0.1, 0, 'any', 1)
    assert e.trend_filter(bars, sigs) == sigs                       # off by default
    vw = e.session_vwap(bars)
    ax = e.adx(bars['high'], bars['low'], bars['close'])
    kept = e.trend_filter(bars, sigs, vwap_side=True, min_adx=20)
    assert 0 < len(kept) < len(sigs)
    for s in kept:
        assert (s['close'] > vw[s['i']]) == (s['side'] == 'up') and ax[s['i']] > 20
    dropped = [s for s in sigs if s not in kept]
    assert all((s['close'] > vw[s['i']]) != (s['side'] == 'up') or ax[s['i']] <= 20 for s in dropped)


def test_session_vwap_restarts_each_session_and_ignores_volume():
    idx = pd.DatetimeIndex(['2026-01-05 09:15', '2026-01-05 09:18', '2026-01-06 09:15'])
    bars = pd.DataFrame({'open': [1, 1, 1], 'high': [12, 30, 60], 'low': [6, 18, 30], 'close': [9, 24, 45],
                         'volume': [0, 500, 0]}, index=idx, dtype=float)
    assert list(e.session_vwap(bars)) == [9.0, 16.5, 45.0]


def test_adx_reads_high_in_a_trend_and_low_in_chop():
    n = 200
    up = np.arange(n, dtype=float)
    trend = e.adx(up + 1, up - 1, up + 0.5)
    chop_c = 100 + np.where(np.arange(n) % 2, 1.0, -1.0)
    chop = e.adx(chop_c + 1, chop_c - 1, chop_c)
    assert trend[-1] > 50 and chop[-1] < 20


def test_intraday_filters_run_and_sweep_agree():
    mins = _synthetic_minutes(days=40)
    bars = _bars(mins, 5)
    f = dict(vwap_side=True, min_adx=20.0)
    table, combos = e.sweep_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, **f)
    plain = e.run_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, 'both', 0.1, 0, 'any', 0, 2, 0.05, 'skip')
    for n, (key, ids) in enumerate(sorted(combos.items(), key=repr)):
        if n % 97:
            continue
        direction, tol, wick, color, confirm, _entry, bdays, gap, buf, rr, _ov = key
        direct = e.run_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, direction, tol, wick, color,
                                confirm, bdays, buf, gap, rr, **f)
        assert [(t['entry_time'], t['pnl']) for t in direct] == [(table[i]['entry_time'], table[i]['pnl'])
                                                                  for i in ids], key
    filtered = e.run_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, 'both', 0.1, 0, 'any', 0, 2, 0.05,
                              'skip', **f)
    assert len(filtered) < len(plain)


def test_intraday_square_off_closes_trades_and_stops_entries():
    mins = _synthetic_minutes(days=40)
    bars = _bars(mins, 5)
    args = (bars, mins, '2026-01-10', '2026-02-28', 5, 'both', 0.1, 0, 'any', 0, 2, 0.05, 'skip')
    late = e.run_intraday(*args)
    early = e.run_intraday(*args, square_off='14:15')
    assert early and early != late
    for t in early:
        assert t['entry_time'][11:16] < '14:15' and t['exit_time'][11:16] <= '14:15'
        assert t['exit_reason'] in ('ST stop', 'Invalid (same day)', 'Square-off 14:15', 'Target')
    assert any(t['exit_reason'] == 'Square-off 14:15' for t in early)
    table, combos = e.sweep_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, square_off='14:15')
    for n, (key, ids) in enumerate(sorted(combos.items(), key=repr)):
        if n % 97:
            continue
        direction, tol, wick, color, confirm, _entry, bdays, gap, buf, rr, _ov = key
        direct = e.run_intraday(bars, mins, '2026-01-10', '2026-02-28', 5, direction, tol, wick, color,
                                confirm, bdays, buf, gap, rr, square_off='14:15')
        assert [(t['entry_time'], t['pnl']) for t in direct] == [(table[i]['entry_time'], table[i]['pnl'])
                                                                  for i in ids], key


def _brow(net, dd):
    return {'net_pnl_rupees': net, 'max_drawdown_rupees': dd, 'net_dd': (net / dd) if dd else None}


def test_balance_score_needs_both_low_dd_and_high_net():
    big_net_big_dd = _brow(300_000, 90_000)
    tiny_both = _brow(5_000, 1_000)
    balanced = _brow(250_000, 20_000)
    middling = _brow(150_000, 40_000)
    loser = _brow(-10_000, 15_000)
    rows = [big_net_big_dd, tiny_both, balanced, middling, loser]
    e.rank_balance(rows)
    assert max(rows, key=lambda r: r['bal_score']) is balanced
    assert loser['bal_score'] == 0 and not loser['frontier']
    # Frontier: best net for its DD. `middling` has less net AND more DD than `balanced`.
    assert [r['frontier'] for r in (big_net_big_dd, tiny_both, balanced, middling)] == [True, True, True, False]


def test_board_keeps_low_dd_rows_the_net_cut_drops(monkeypatch):
    monkeypatch.setattr(e, 'OPT_BOARD_NET', 2)
    monkeypatch.setattr(e, 'OPT_BOARD_NET_DD', 0)
    monkeypatch.setattr(e, 'OPT_BOARD_BAL', 1)
    rows = [_brow(300_000, 90_000), _brow(290_000, 95_000), _brow(250_000, 20_000), _brow(100_000, 60_000)]
    e.rank_balance(rows)
    kept = e.board(rows)
    nets = [r['net_pnl_rupees'] for r in kept]
    # Top 2 by net, plus the low-DD row (best bal_score and on the frontier), listed by net.
    assert nets == [300_000, 290_000, 250_000]


@pytest.mark.parametrize('n', [3, 5])
def test_a_break_in_the_candles_first_minute_is_still_an_intrabar_fill(n):
    """Filled at the level is inside a minute, whichever minute of the candle it is. Until 2026-12-14 a break in the
    candle's FIRST minute read as a close entry, so its option was priced on the minute before, ahead of the break
    (BANKNIFTY #29 that morning: the backtest bought 63600 PE at 514.5, live 63500 at 500)."""
    mins = _synthetic_minutes()
    trades = e.run_intraday(_bars(mins, n), mins, '2026-01-15', '2026-03-31', n, direction='both', buffer_pct=0.05)
    first = [t for t in trades if pd.Timestamp(t['entry_time']).minute % n == 0]        # 09:15-anchored candles
    assert first and all(t['intrabar_entry'] for t in first)
    assert all(t['intrabar_entry'] for t in trades)                 # gaps are skipped: every fill is at the level
