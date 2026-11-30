"""Triple SuperTrend scanner (filters/triple_supertrend_scanner.py) — pure, no broker."""
from datetime import datetime

import numpy as np
import pandas as pd

from trading_app.filters import triple_supertrend_scanner as ts


def _frame(closes, spread=1.0, start='2026-01-01'):
    idx = pd.bdate_range(start, periods=len(closes))
    c = np.asarray(closes, float)
    o = np.concatenate(([c[0]], c[:-1]))
    return pd.DataFrame({'open': o, 'high': np.maximum(o, c) + spread,
                         'low': np.minimum(o, c) - spread, 'close': c}, index=idx)


def _row(df, day=None):
    day = day or df.index[-1]
    r = ts.evaluate(df, day)
    return {'symbol': 'X', 'is_index': False, **r} if r else None


def test_downtrend_then_rally_breaks_all_three_and_reports_when():
    closes = list(np.linspace(200, 120, 60)) + list(np.linspace(121, 200, 25))
    df = _frame(closes)
    # The first day all three are green: the break is dated by the FIRST turn.
    first = next(d for d in df.index[40:] if ts.evaluate(df, d)['all_dir'] == 1)
    r = _row(df, first)
    ages = [r[k + '_age'] for k in ts.ST_KEYS]
    assert min(ages) == 0 and r['streak'] == max(ages)
    assert r['all3_date'] == first.strftime('%Y-%m-%d')
    assert r['break_date'] == df.index[df.index.get_loc(first) - max(ages)].strftime('%Y-%m-%d')
    assert ts.broke(r, 'up', max(ages) + 1) and not ts.broke(r, 'up', max(ages))
    assert not ts.broke(r, 'down', 5)
    # Two sessions later every age has grown by two.
    later = _row(df, df.index[df.index.get_loc(first) + 2])
    assert later['streak'] == r['streak'] + 2 and later['break_date'] == r['break_date']


def test_a_set_completed_today_by_one_late_line_is_not_a_fresh_break():
    # ENRIN on 2026-11-30: 10,3 turned 11 sessions back, 10,3.5 10, 10,4 today.
    row = {'all_dir': 1, 'streak': 11, 'st_3_age': 11, 'st_3_5_age': 10, 'st_4_age': 0}
    assert not ts.broke(row, 'up', 3) and not ts.broke(row, 'up', 5)
    assert ts.broke({**row, 'streak': 2}, 'up', 3)


def test_touch_of_green_line_closing_above_all_three():
    closes = list(np.linspace(100, 200, 80))
    df = _frame(closes)
    r = _row(df)
    assert r['all_dir'] == 1
    nearest = max(r[k] for k in ts.ST_KEYS)          # 10,3 sits highest in an uptrend
    # Today dips to the nearest green line and closes back above all three.
    # (The line is the bar's own value, as the chart plots it, so a deeper
    # low pulls today's band down a little — dip 2 points past it.)
    last = df.index[-1]
    df.loc[last, 'low'] = nearest - 2
    df.loc[last, 'close'] = df.loc[last, 'high'] - 0.1
    r = _row(df)
    hit = ts.touch(r, 'up')
    assert hit and '10,3' in hit
    assert ts.touch(r, 'down') is None
    m = ts.select_matches([r], 'touch', 'both')
    assert [x['signal'] for x in m] == ['UP'] and m[0]['gap_pct'] < 0


def test_no_touch_when_low_stays_clear_unless_tolerance_allows():
    df = _frame(list(np.linspace(100, 200, 80)))
    r = _row(df)
    line = max(r[k] for k in ts.ST_KEYS)
    r = {**r, 'low': line * 1.003, 'close': line * 1.02}
    assert ts.touch(r, 'up', 0) is None
    assert ts.touch(r, 'up', 0.5)


def test_close_below_a_line_is_not_a_touch():
    df = _frame(list(np.linspace(100, 200, 80)))
    r = _row(df)
    line = max(r[k] for k in ts.ST_KEYS)
    r = {**r, 'low': line * 0.99, 'close': line * 0.999}
    assert ts.touch(r, 'up') is None


def test_down_side_mirrors():
    df = _frame(list(np.linspace(200, 100, 80)))
    r = _row(df)
    assert r['all_dir'] == -1
    line = min(r[k] for k in ts.ST_KEYS)
    r = {**r, 'high': line + 0.1, 'close': line - 3}
    assert ts.touch(r, 'down') and ts.touch(r, 'up') is None
    assert [x['signal'] for x in ts.select_matches([r], 'touch', 'down')] == ['DOWN']
    assert ts.select_matches([r], 'touch', 'up') == []


def test_missing_session_or_short_history_is_unreadable():
    df = _frame(list(np.linspace(100, 200, 80)))
    assert ts.evaluate(df, df.index[-1] + pd.Timedelta(days=1)) is None
    assert ts.evaluate(df.iloc[:20], df.index[19]) is None


def test_get_row_builds_todays_bar_from_30_minute_bars():
    df = _frame(list(np.linspace(100, 200, 80)))
    today = df.index[-1]
    daily = [{'date': d, 'open': r.open, 'high': r.high, 'low': r.low, 'close': r.close}
             for d, r in df.iloc[:-1].iterrows()]
    t = df.iloc[-1]
    halfhours = [{'date': today + pd.Timedelta(hours=9, minutes=15), 'open': t.open,
                  'high': t.high, 'low': t.low, 'close': t.open},
                 {'date': today + pd.Timedelta(hours=9, minutes=45), 'open': t.open,
                  'high': t.high, 'low': t.low, 'close': t.close}]
    calls = []

    class Kite:
        def historical_data(self, token, frm, to, interval):
            calls.append(interval)
            return daily if interval == 'day' else halfhours

    class Svc:
        kite = Kite()

    row = ts.get_row(Svc(), 'X', datetime.combine(today.date(), datetime.min.time()), token=1)
    assert calls == ['day', '30minute']
    assert row['date'] == today.strftime('%Y-%m-%d') and row['close'] == round(t.close, 2)
    assert row == {'symbol': 'X', 'is_index': False, **ts.evaluate(df, today)}
