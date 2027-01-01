"""ST Touch Break live algo (Mine → NIFTY): the decisions (service/st_touch_break_live_engine.py)
against the Backtest engine they wrap, and the paper-mode thread on the Simple Trader chassis.
No broker, no network."""
import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest.st_touch_break_engine import StTouchBreakEngine
from trading_app.service import st_touch_break_live_engine as tb
from trading_app.service import simple_trader_live_engine as _sim

# ST Touch Break's own specs left /algo on 2026-12-08 (simple_trader_live_engine.RETIRED); the engine still trades as the
# 🏆 / ⭐ copies, so the live = backtest checks below keep holding it, on the specs as they were.


def _prof(n):
    from trading_app.algo.simple_trader import simple_trader_algo as a
    return a.PROFILES.get(n) or a.SimpleProfile(_sim.SPECS.get(n) or _sim.RETIRED[n])


@pytest.fixture(autouse=True)
def _retired_specs_resolve(monkeypatch):
    """The live engine reads its spec back from SPECS by number; these tests run the retired specs as they were."""
    from trading_app.app.routes import api  # noqa: F401  the routes are made from SPECS as it loads: before the old ones are back
    for n, sp in _sim.RETIRED.items():
        monkeypatch.setitem(_sim.SPECS, n, sp)

DAY = '2026-10-27'


def _bars(rows, start=f'{DAY} 09:15', step=3):
    t = pd.Timestamp(start)
    return pd.DataFrame([{'date': t + pd.Timedelta(minutes=step * k), 'open': o, 'high': h, 'low': l,
                          'close': c, 'volume': 0} for k, (o, h, l, c) in enumerate(rows)]).set_index('date')


def _uptrend(n=40):
    return [(100 + k, 101 + k, 99.5 + k, 100.6 + k) for k in range(n)]


S = dict(st_period=10, st_mult=2.0, direction='long', stop_touch=0, min_wick_pct=0.0, touch_tol_pct=0.0,
         max_trades=5, entry_start='09:15', entry_end='15:14', exit_cutoff='15:14')


def _touch_setup():
    """A steady climb, then a candle whose wick tags the SuperTrend line and closes back above it."""
    rows = _uptrend()
    e = StTouchBreakEngine(_bars(rows))
    line = e.indicators()['line'][len(rows) - 1]
    last = rows[-1]
    rows.append((last[3], last[3] + 1.0, line - 0.2, last[3] + 0.5))          # the touch candle
    return rows, last, line


def _hhmm_of(df, k):
    return df.index[k].strftime('%H:%M')


def test_a_touch_candle_arms_the_next_candle_and_orders_nothing_yet():
    rows, last, _ = _touch_setup()
    df = _bars(rows)
    day = tb.new_day(DAY)
    ev = tb.on_bar(day, df, S)
    assert [e['event'] for e in ev] == ['armed']
    t = day['trades'][0]
    assert t['status'] == 'armed' and t['type'] == 'Long'
    assert t['level'] == round(rows[-1][1], 2)                                  # the touch candle's HIGH
    assert t['break_start'] == df.index[-1].hour * 60 + df.index[-1].minute + 3


def test_the_order_goes_out_when_the_index_crosses_the_level_inside_the_break_candle():
    rows, _, _ = _touch_setup()
    df = _bars(rows)
    day = tb.new_day(DAY)
    tb.on_bar(day, df, S)
    t = day['trades'][0]
    start = t['break_start']
    hh = lambda m: f'{m // 60:02d}:{m % 60:02d}'
    assert tb.on_price(day, t['level'] - 0.5, hh(start + 1), S) == []           # not yet through it
    assert tb.on_price(day, t['level'] + 0.3, hh(start - 1), S) == []           # before its candle began
    ev = tb.on_price(day, t['level'] + 0.3, hh(start + 1), S)
    assert [e['event'] for e in ev] == ['entry'] and t['status'] == 'open'
    assert tb.on_price(day, t['level'] + 9, hh(start + 2), S) == []             # one entry, not two


def test_a_setup_that_never_crosses_expires_when_its_break_candle_closes():
    rows, last, _ = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), S)
    t = day['trades'][0]
    rows.append((rows[-1][3], t['level'] - 0.2, rows[-1][3] - 1, rows[-1][3] - 0.5))   # never trades above the level
    ev = tb.on_bar(day, _bars(rows), S)
    assert [e['event'] for e in ev if e['event'] == 'expired'] and t['status'] == 'expired'
    assert tb.on_price(day, t['level'] + 5, '09:50', S) == []                   # and cannot fill later


def test_a_price_far_past_the_level_is_missed_not_chased():
    rows, _, line = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), S)
    t = day['trades'][0]
    risk = t['level'] - t['line']
    hh = f"{t['break_start'] // 60:02d}:{t['break_start'] % 60:02d}"
    ev = tb.on_price(day, t['level'] + tb.MAX_CHASE_RISK_FRAC * risk + 5, hh, S)
    assert [e['event'] for e in ev] == ['missed'] and t['status'] == 'missed'


def test_direction_long_ignores_a_downtrend_touch():
    rows = [(200 - k, 200.6 - k, 199 - k, 199.4 - k) for k in range(40)]       # a steady fall
    e = StTouchBreakEngine(_bars(rows))
    line = e.indicators()['line'][len(rows) - 1]
    last = rows[-1]
    rows.append((last[3], line + 0.2, last[3] - 1.0, last[3] - 0.5))           # wick up onto the line, closes under it
    day = tb.new_day(DAY)
    assert tb.on_bar(day, _bars(rows), S) == []                                 # BUY only: nothing armed
    day2 = tb.new_day(DAY)
    assert [e['event'] for e in tb.on_bar(day2, _bars(rows), dict(S, direction='both'))] == ['armed']
    assert day2['trades'][0]['type'] == 'Short' and tb.option_type(day2['trades'][0]) == 'PE'


def test_an_open_trade_exits_on_the_close_that_flips_the_supertrend():
    rows, _, line = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), S)
    t = day['trades'][0]
    t['status'] = 'open'                                                        # as the price poll would have
    rows.append((rows[-1][3], t['level'] + 2, rows[-1][3], t['level'] + 1.5))   # the break candle, holds
    assert [e for e in tb.on_bar(day, _bars(rows), S) if e['event'] == 'exit'] == []
    rows.append((rows[-1][3], rows[-1][3], line - 30, line - 28))               # a close far under the line
    ev = tb.on_bar(day, _bars(rows), S)
    assert [e['event'] for e in ev] == ['exit'] and ev[0]['reason'] == 'SuperTrend Down'


def test_the_touch_stop_exits_between_candles_but_not_on_the_entry_candle():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    s = dict(S, stop_touch=1)
    tb.on_bar(day, _bars(rows), s)
    t = day['trades'][0]
    t['status'] = 'open'
    rows.append((rows[-1][3], t['level'] + 2, rows[-1][3], t['level'] + 1.5))
    tb.on_bar(day, _bars(rows), s)
    assert t['stop_line'] is not None
    start = t['entry_bar_start']
    hh = lambda m: f'{m // 60:02d}:{m % 60:02d}'
    assert tb.on_price(day, t['stop_line'] - 1, hh(start + 1), s) == []         # still the entry candle
    ev = tb.on_price(day, t['stop_line'] - 1, hh(start + 3), s)
    assert ev and ev[0]['reason'] == 'SuperTrend stop'
    assert tb.on_price(day, t['stop_line'] - 1, hh(start + 3), dict(s, stop_touch=0)) == []


def test_a_wick_through_the_stop_that_the_poll_missed_exits_at_that_candles_close():
    """A candle whose low pokes through the stop line and closes back above it — no SuperTrend flip — is
    the backtest's touch exit; live, the price poll may never have seen it, so the close is the net."""
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    s = dict(S, stop_touch=1)
    tb.on_bar(day, _bars(rows), s)
    t = day['trades'][0]
    t['status'] = 'open'
    rows.append((rows[-1][3], t['level'] + 2, rows[-1][3], t['level'] + 1.5))     # the entry candle
    assert [e for e in tb.on_bar(day, _bars(rows), s) if e['event'] == 'exit'] == []
    sl = t['stop_line']
    last = rows[-1][3]
    rows.append((last, last + 0.5, sl - 0.5, last + 0.2))                          # wick through, closes back up
    df = _bars(rows)
    eng = StTouchBreakEngine(df, st_period=S['st_period'], st_mult=S['st_mult'])
    assert eng.indicators()['trend'][-1] == 1                                      # the SuperTrend did not flip
    for st, out in ((0, False), (1, True)):
        d = {**day, 'trades': [dict(t)], 'last_bar': day['last_bar']}
        ev = [e for e in tb.on_bar(d, df, dict(s, stop_touch=st)) if e['event'] == 'exit']
        assert bool(ev) is out
        if out:
            assert ev[0]['reason'] == 'SuperTrend stop' and ev[0]['index_close'] == pytest.approx(last + 0.2)
    # and the backtest exits on that same candle
    tr = StTouchBreakEngine(df, st_period=S['st_period'], st_mult=S['st_mult'], stop_mode='touch',
                            modes='bounce', direction='long', outside_bar='first').simulate()
    assert tr[-1]['exit_reason'] == 'SuperTrend stop' and tr[-1]['exit_time'][:16] >= df.index[-1].strftime('%Y-%m-%d %H:%M')


def _open_touch_trade(step=3):
    """An open long under the 'touch' stop, its entry candle closed: (rows, day, trade, settings)."""
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    s = dict(S, stop_touch=1)
    tb.on_bar(day, _bars(rows, step=step), s, bar_minutes=step)
    t = day['trades'][0]
    t['status'] = 'open'
    rows.append((rows[-1][3], t['level'] + 2, rows[-1][3], t['level'] + 1.5))     # the entry candle
    tb.on_bar(day, _bars(rows, step=step), s, bar_minutes=step)
    return rows, day, t, s


def test_a_minute_that_only_wicks_through_the_stop_is_booked_at_its_close_in_the_backtest():
    """16 Nov 2026: minute 11:46 dipped 0.26 pt under the line and closed back above it. Live's poll never
    saw it and sold after the minute; the backtest now books that minute's close, a minute later, priced
    as a close exit. A minute that CLOSES through the line is still the level fill, mid-minute."""
    rows, _, t, _ = _open_touch_trade(step=1)
    sl, last = t['stop_line'], rows[-1][3]
    for close, wick in ((sl + 0.3, True), (sl - 0.1, False)):
        df = _bars(rows + [(last, last + 0.5, sl - 0.26, close)], step=1)
        tr = StTouchBreakEngine(df, st_period=S['st_period'], st_mult=S['st_mult'], stop_mode='touch',
                                modes='bounce', direction='long', outside_bar='first', minutes=df,
                                bar_minutes=1).simulate()[-1]
        assert tr['exit_reason'] == 'SuperTrend stop'
        stamp = df.index[-1] + pd.Timedelta(minutes=1 if wick else 0)
        assert tr['exit_time'] == stamp.strftime('%Y-%m-%d %H:%M:%S')
        assert tr['exit_price'] == pytest.approx(close if wick else sl, abs=0.01)
        assert tr['intrabar_exit'] is (not wick)


def test_live_reads_each_closed_minute_and_exits_at_its_close_on_a_wick_through_the_stop():
    rows, day, t, s = _open_touch_trade()
    sl = t['stop_line']
    start = t['entry_bar_start']                                   # the entry candle (already judged by on_bar)
    stamp = lambda m: f"{DAY} {m // 60:02d}:{m % 60:02d}:00"       # noqa: E731
    bar = lambda m, lo, cl: {'ts': stamp(m), 'high': sl + 3, 'low': lo, 'close': cl}   # noqa: E731
    assert tb.on_minute(day, bar(start + 2, sl - 1, sl + 1), s) == []          # a minute of a closed candle
    assert tb.on_minute(day, bar(start + 3, sl + 0.5, sl + 1), s) == []        # above the line
    assert tb.on_minute(dict(day, last_minute=None), bar(start + 4, sl - 0.3, sl + 0.4),
                        dict(s, stop_touch=0)) == []
    ev = tb.on_minute(day, bar(start + 4, sl - 0.3, sl + 0.4), s)
    assert len(ev) == 1 and ev[0]['reason'] == 'SuperTrend stop' and ev[0]['index_close'] == pytest.approx(sl + 0.4)
    assert tb.on_minute(day, bar(start + 4, sl - 0.3, sl + 0.4), s) == []      # each minute is read once


def test_it_arms_on_the_very_candles_the_backtest_enters_on():
    """The live read is the backtest's own touches(): every touch candle the backtest trades is armed."""
    rng = np.random.default_rng(11)
    rows, price = [], 22000.0
    for k in range(400):
        price += 0.7 + rng.normal(0, 3)
        o = price + rng.normal(0, 2)
        rows.append((o, max(o, price) + abs(rng.normal(0, 5)), min(o, price) - abs(rng.normal(0, 5)), price))
    df = _bars(rows, start='2026-10-26 09:15')
    eng = StTouchBreakEngine(df, modes='bounce', direction='long', outside_bar='first')
    expected = {t['signal_time'] for t in eng.run()[0]}
    armed = set()
    for i in range(len(df)):
        day = tb.new_day(str(df.index[i].date()))
        evs = tb.on_bar(day, df.iloc[:i + 1], S)
        armed |= {e['trade']['signal_bar'][:16] for e in evs if e['event'] == 'armed'}
    # a trade needs its break; an armed candle may not have one, but every traded candle was armed
    assert {x[:16] for x in expected} <= armed


# ── the thread, in paper mode (Simple Trader chassis, profile 8) ─────────────────────────────

from datetime import timedelta, timezone  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as algo  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class _FakeAlgo(algo.SimpleTraderAlgo):
    def __init__(self, username, profile, frame):
        super().__init__(username, profile)
        self.frame, self.px, self.spot, self.alerts = frame, 250.0, 100.0, []      # the index sits below the setup's level
        self.minutes = []                                                            # today's closed 1-minute bars

    def _today_minutes(self, today):
        return list(self.minutes)

    def _bars(self, today, now):
        cut = pd.Timestamp(now.replace(tzinfo=None)) - pd.Timedelta(minutes=self.spec.bar, seconds=5)
        return self.frame[self.frame.index <= cut]

    def _spot(self):
        return self.spot

    def _premium(self, strike, option_type):
        return self.px

    def _chain_step(self):
        return 50

    def _alert(self, *a, **k):
        self.alerts.append(a)

    def _kite_premiums(self, strikes, option_type):
        return {}


@pytest.fixture()
def paper8(tmp_path, monkeypatch):
    monkeypatch.setattr(algo, '_DIR', str(tmp_path))
    env = {'ST8_MODE': 'paper'}
    fake = lambda u, name, default='': env.get(name, default)          # noqa: E731
    monkeypatch.setattr(algo, '_uvar', fake)
    monkeypatch.setattr(algo.base, '_uvar', fake)
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: [])   # no broker = paper (2026-12-08)
    monkeypatch.setattr(algo.base, '_flag', lambda u, name, default='false': False)
    return env


def _at(hh, mm, ss=10):
    return pd.Timestamp(f'{DAY} {hh:02d}:{mm:02d}:{ss:02d}').to_pydatetime().replace(tzinfo=IST)


def test_profile_8_is_the_mine_algo_with_its_own_flags_and_files():
    pr = _prof(8)
    assert pr.pfx == 'ST8' and pr.key == 'st8' and pr.label == 'ST Touch Break · NIFTY - Both - 3m'
    assert pr.state_file().endswith('simple_trader_8_state.json') and pr.history_file().endswith('simple_trader_8_trades_history.json')


def test_settings_default_to_the_backtest_form_both_bounce_touch_stop_body_50_no_premium_stop(paper8, monkeypatch):
    # the Backtest form of 2026-10-28: "NIFTY - Both - 3m"
    s = algo.settings('u', _prof(8))
    assert (s['mode'], s['direction'], s['premium'], s['sl_pct'], s['tsl_x']) == ('paper', 'both', 250, 0, 0)
    assert (s['st_period'], s['st_mult'], s['stop_touch'], s['min_wick_pct']) == (7, 1.5, 1, 40.0)
    assert (s['min_body_pct'], s['outside_bar'], s['max_trades']) == (50.0, 'close', 5)
    assert _prof(8).spec.entry_start == '10:00' and _prof(8).spec.bar == 3
    paper8.update(ST8_DIRECTION='long', ST8_ST_MULT='2.5', ST8_STOP_TOUCH='0', ST8_OUTSIDE_BAR='first')
    s = algo.settings('u', _prof(8))
    assert s['direction'] == 'long' and s['st_mult'] == 2.5 and s['stop_touch'] == 0 and s['outside_bar'] == 'first'
    paper8.update(ST8_DIRECTION='sideways', ST8_OUTSIDE_BAR='middle')       # a bad value falls back to the default
    s = algo.settings('u', _prof(8))
    assert s['direction'] == 'both' and s['outside_bar'] == 'close'


def test_paper_day_arm_then_cross_then_flip_books_a_history_row(paper8):
    paper8.update(ST8_MIN_BODY_PCT='0', ST8_OUTSIDE_BAR='first')           # the intrabar entry
    rows, _, line = _touch_setup()
    df = _bars(rows)
    a = _FakeAlgo('u', _prof(8), df)
    n = len(rows)
    touch_start = df.index[-1]
    close_at = touch_start + pd.Timedelta(minutes=3)                       # the touch candle's close
    a.tick(close_at.to_pydatetime().replace(tzinfo=IST) + pd.Timedelta(seconds=10))
    t = a.state['day']['trades'][0]
    assert t['status'] == 'armed' and not t.get('legs')                    # armed: no order, no leg
    level = t['level']
    a.spot = level - 1
    a.tick(close_at.to_pydatetime().replace(tzinfo=IST) + pd.Timedelta(seconds=40))
    assert t['status'] == 'armed'
    a.spot = level + 0.4                                                   # the break
    a.tick(close_at.to_pydatetime().replace(tzinfo=IST) + pd.Timedelta(seconds=70))
    assert t['status'] == 'open' and t['mode'] == 'paper' and t['legs']['paper']['entry'] == 250.0
    assert t['option']['type'] == 'CE'
    # the break candle holds, then a close far under the line ends it
    rows.append((rows[-1][3], level + 2, rows[-1][3], level + 1.5))
    rows.append((rows[-1][3], rows[-1][3], line - 30, line - 28))
    a.frame = _bars(rows)
    a.px = 262.0
    a.tick(close_at.to_pydatetime().replace(tzinfo=IST) + pd.Timedelta(minutes=6, seconds=10))
    # it traded through the stop line before closing past it: the backtest's touch exit comes first
    assert t['status'] == 'closed' and t['result'] == 'SuperTrend stop'
    assert t['legs']['paper']['exit'] == 262.0
    hist = algo.load_history(_prof(8))
    assert len(hist) == 1 and hist[0]['result'] == 'SuperTrend stop' and hist[0]['pnl'] > 0 and hist[0]['mode'] == 'paper'


def test_a_setup_that_expires_leaves_no_trade_and_no_order(paper8):
    rows, _, _ = _touch_setup()
    df = _bars(rows)
    a = _FakeAlgo('u', _prof(8), df)
    close_at = (df.index[-1] + pd.Timedelta(minutes=3)).to_pydatetime().replace(tzinfo=IST)
    a.tick(close_at + pd.Timedelta(seconds=10))
    t = a.state['day']['trades'][0]
    rows.append((rows[-1][3], t['level'] - 0.3, rows[-1][3] - 1, rows[-1][3] - 0.5))
    a.frame = _bars(rows)
    a.spot = t['level'] - 1
    a.tick(close_at + pd.Timedelta(minutes=3, seconds=10))
    assert t['status'] == 'expired' and not t.get('legs')
    assert algo.load_history(_prof(8)) == []


def test_the_other_seven_never_poll_the_price_for_entries(paper8):
    a = _FakeAlgo('u', _prof(3), _bars(_uptrend()))
    assert a._price_events(tb.new_day(DAY), _at(10, 0), {}) == []


# ── confirmed at the break candle's close (min body % / an outside bar's close side) ──────────────

SC = dict(S, min_body_pct=50.0, outside_bar='close')


def test_with_a_body_filter_nothing_fills_intrabar_and_no_price_is_polled():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), SC)
    t = day['trades'][0]
    assert t['confirm']
    hh = f"{t['break_start'] // 60:02d}:{t['break_start'] % 60:02d}"
    assert not tb.watching(day, hh, SC) and tb.on_price(day, t['level'] + 0.3, hh, SC) == []
    assert t['status'] == 'armed'


def test_a_strong_break_candle_enters_at_its_close():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), SC)
    t = day['trades'][0]
    o = rows[-1][3]
    rows.append((o, t['level'] + 3, o - 0.3, t['level'] + 2.8))              # green, body ≫ 50 %, through the high
    ev = tb.on_bar(day, _bars(rows), SC)
    assert [e['event'] for e in ev] == ['entry'] and t['status'] == 'open'
    assert t['index_cross'] == round(t['level'] + 2.8, 2) and t['stop_line'] is not None


def test_a_weak_break_candle_is_dropped_with_the_reason():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), SC)
    t = day['trades'][0]
    o = rows[-1][3]
    rows.append((o, t['level'] + 3, o - 0.5, o + 0.2))                        # broke the high, closed near its open
    ev = tb.on_bar(day, _bars(rows), SC)
    assert [e['event'] for e in ev] == ['expired'] and 'body' in t['error']


def test_an_outside_bar_closing_down_is_not_a_long():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    tb.on_bar(day, _bars(rows), dict(SC, min_body_pct=0.0))
    t = day['trades'][0]
    o = rows[-1][3]
    rows.append((o, t['level'] + 2, t['signal']['touch_low'] - 2, o - 1.5))   # both sides broken, closed red
    ev = tb.on_bar(day, _bars(rows), dict(SC, min_body_pct=0.0))
    assert 'entry' not in [e['event'] for e in ev] and t['status'] == 'expired' and 'outside bar' in t['error']


def test_the_live_close_entries_are_the_backtests_trades():
    """Every candle the backtest (body 50 %, side it closes on, bounce) enters on is entered live at its close."""
    rng = np.random.default_rng(11)
    rows, price = [], 22000.0
    for k in range(355):                                                       # one session of 1-minute bars
        o = price
        price += 0.3 + rng.normal(0, 4)                                        # bodies big enough for the 50 % filter
        rows.append((o, max(o, price) + abs(rng.normal(0, 1.5)), min(o, price) - abs(rng.normal(0, 1.5)), price))
    df = _bars(rows, start=f'{DAY} 09:15', step=1)
    s = dict(SC, direction='both', st_period=7, st_mult=1.5)
    eng = StTouchBreakEngine(df, st_period=7, st_mult=1.5, modes='bounce', direction='both', min_body_pct=50,
                             outside_bar='close', max_trades_per_day=99, bar_minutes=1)
    want = {(tr['entry_time'][:16], tr['entry_price']) for tr in eng.simulate()}     # the close, at the close
    day = tb.new_day(DAY)
    got = set()
    for k in range(12, len(df)):
        for ev in tb.on_bar(day, df.iloc[:k + 1], dict(s, max_trades=99), bar_minutes=1):
            if ev['event'] == 'entry':
                at = pd.Timestamp(ev['bar']) + pd.Timedelta(minutes=1)
                got.add((at.strftime('%Y-%m-%d %H:%M'), ev['trade']['index_cross']))
                ev['trade']['status'] = 'closed'                               # one at a time: free the slot
    assert want and want <= got


# ── The rest of the Mine group: 9-15, the Backtest page's ★ Saved rows of 2026-10-30 ──

from types import SimpleNamespace                                              # noqa: E402

from trading_app.service import simple_trader_live_engine as sim               # noqa: E402

# n: (tab, bar, st len, st factor, setups, stop touch, wick, tol, body, outside bar, entry from, entry until,
#     square-off, max trades, direction) — the saved rows' own order
MINE_ROWS = {
    9:  ('NIFTY - Sell - 5m - #15', 5, 10, 2.5, 'through', 1, 25, 0, 0,  'first', '09:15', '14:30', '15:00', 5, 'short'),
    10: ('NIFTY - Sell - 5m - #9',  5, 14, 2,   'bounce',  1, 0,  0, 25, 'close', '10:30', '14:30', '15:15', 5, 'short'),
    11: ('NIFTY - Sell - 5m - #8',  5, 14, 2,   'bounce',  1, 25, 0, 25, 'close', '10:30', '14:30', '15:15', 5, 'short'),
    12: ('NIFTY - Sell - 3m - #6',  3, 7,  3,   'both',    1, 0,  0, 50, 'first', '10:00', '13:00', '15:00', 5, 'short'),
    13: ('NIFTY - Sell - 3m - #2',  3, 7,  3,   'both',    1, 0,  0, 50, 'first', '10:30', '13:00', '15:00', 5, 'short'),
    14: ('NIFTY - Buy - 3m - #8',   3, 14, 3,   'through', 0, 25, 0, 0,  'first', '10:30', '15:14', '15:15', 1, 'long'),
    15: ('NIFTY - Buy - 5m - #2',   5, 10, 2,   'bounce',  1, 40, 0, 50, 'first', '09:30', '15:14', '15:15', 1, 'long'),
}
# The SENSEX sub-tab (since the afternoon of 2026-12-06): 14 rows of a path-priced SENSEX sweep, ≈500.
SENSEX_ROWS = {
    19: ('SENSEX - Both - 5m - #3', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'first', '10:30', '13:00', '15:00', 1, 'both'),
    20: ('SENSEX - Both - 5m - #5', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'close', '10:30', '13:00', '15:00', 5, 'both'),
    21: ('SENSEX - Both - 5m - #7', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'close', '10:30', '13:00', '15:00', 1, 'both'),
    22: ('SENSEX - Buy - 3m - #2', 3, 14, 1.5, 'bounce', 0, 40, 0, 50, 'close', '10:30', '15:14', '15:00', 2, 'long'),
    23: ('SENSEX - Buy - 3m - #6', 3, 7, 1.5, 'bounce', 1, 40, 0, 50, 'first', '10:30', '15:14', '15:00', 2, 'long'),
    24: ('SENSEX - Buy - 5m - #7', 5, 14, 1.5, 'bounce', 0, 0, 0.05, 50, 'first', '10:30', '15:14', '15:00', 1, 'long'),
    25: ('SENSEX - Sell - 5m - #1', 5, 14, 2, 'both', 1, 0, 0, 50, 'first', '10:30', '14:30', '15:15', 5, 'short'),
    26: ('SENSEX - Sell - 5m - #2', 5, 14, 2, 'both', 1, 0, 0, 50, 'first', '10:30', '15:14', '15:15', 5, 'short'),
    27: ('SENSEX - Sell - 5m - #3', 5, 14, 2, 'both', 1, 0, 0, 50, 'close', '10:30', '14:30', '15:15', 5, 'short'),
    28: ('SENSEX - Sell - 3m - #4', 3, 10, 3, 'both', 1, 25, 0, 50, 'first', '09:30', '14:30', '15:15', 2, 'short'),
    29: ('SENSEX - Sell - 3m - #6', 3, 14, 2, 'through', 0, 25, 0, 50, 'close', '10:00', '15:14', '15:15', 5, 'short'),
    30: ('SENSEX - Sell - 5m - #13', 5, 14, 2, 'both', 0, 0, 0, 50, 'first', '10:30', '14:30', '15:00', 5, 'short'),
    31: ('SENSEX - Sell - 5m - #14', 5, 14, 2, 'both', 1, 0, 0, 50, 'close', '10:30', '14:30', '15:15', 1, 'short'),
    69: ('SENSEX - Sell - 3m - #16', 3, 14, 2, 'both', 0, 0, 0, 50, 'close', '10:00', '14:30', '15:00', 1, 'short'),
}
# The BANKNIFTY sub-tab (since 2026-12-06): the 9 rows ticked on a BANKNIFTY sweep's Combined popup, ≈500 premium.
BANKNIFTY_ROWS = {
    32: ('BANKNIFTY - Both - 3m - #1',  3,  14, 2,   'through', 1, 0,  0.02, 50, 'close', '10:30', '15:14', '15:15', 1, 'both'),
    33: ('BANKNIFTY - Both - 5m - #7',  5,  14, 3,   'through', 1, 0,  0,    0,  'close', '09:15', '11:30', '15:15', 5, 'both'),
    34: ('BANKNIFTY - Buy - 15m - #1',  15, 14, 3,   'bounce',  1, 0,  0.05, 25, 'close', '09:15', '14:30', '15:15', 3, 'long'),
    35: ('BANKNIFTY - Buy - 15m - #2',  15, 14, 3,   'bounce',  1, 0,  0.05, 25, 'close', '09:15', '14:30', '15:15', 5, 'long'),
    36: ('BANKNIFTY - Buy - 15m - #3',  15, 14, 3,   'bounce',  1, 0,  0.05, 0,  'close', '09:15', '14:30', '15:15', 3, 'long'),
    37: ('BANKNIFTY - Buy - 3m - #10',  3,  7,  3,   'through', 0, 40, 0.1,  0,  'close', '10:30', '15:14', '15:00', 5, 'long'),
    38: ('BANKNIFTY - Buy - 5m - #13',  5,  14, 2,   'through', 1, 40, 0,    0,  'close', '10:30', '15:14', '15:15', 5, 'long'),
    39: ('BANKNIFTY - Sell - 3m - #1',  3,  7,  2.5, 'through', 1, 0,  0,    0,  'close', '09:30', '11:30', '15:15', 5, 'short'),
    40: ('BANKNIFTY - Sell - 3m - #2',  3,  7,  2.5, 'through', 1, 0,  0,    25, 'close', '09:15', '11:30', '15:15', 5, 'short'),
}
# What those rows carry beyond the older ones' numbers: VWAP side, breakeven / lock in R, the premium SL % priced with.
ROW_EXTRAS = {
    32: dict(vwap_side=True), 34: dict(breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25),
    35: dict(breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25), 36: dict(breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25),
    37: dict(vwap_side=True, sl_pct=30), 39: dict(vwap_side=True), 40: dict(vwap_side=True),
    19: dict(sl_pct=30),
    20: dict(vwap_side=True, sl_pct=25),
    21: dict(sl_pct=35),
    22: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=20),
    24: dict(vwap_side=True, breakeven_rr=2, lock_to_rr=1, sl_pct=20),
    25: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    26: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    27: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    28: dict(sl_pct=20),
    29: dict(sl_pct=25),
    30: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    31: dict(breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    69: dict(vwap_side=True, sl_pct=20),
}
ALL_ROWS = {**MINE_ROWS, **SENSEX_ROWS, **BANKNIFTY_ROWS}


@pytest.mark.parametrize('n', sorted(ALL_ROWS))
def test_each_mine_row_is_its_own_paper_algo_with_the_rows_numbers(n, tmp_path, monkeypatch):
    tab, bar, stp, stm, modes, stop, wick, tol, body, outside, start, end, cutoff, mx, direction = ALL_ROWS[n]
    sym, premium, serial = (('SENSEX', 500, sorted(SENSEX_ROWS).index(n) + 1) if n in SENSEX_ROWS else ('BANKNIFTY', 500, n - 31)
                            if n in BANKNIFTY_ROWS else ('NIFTY', 250, n - 7))
    monkeypatch.setattr(algo, '_DIR', str(tmp_path))
    fake = lambda u, name, default='': default                               # noqa: E731 — an empty env file
    monkeypatch.setattr(algo, '_uvar', fake)
    monkeypatch.setattr(algo.base, '_uvar', fake)
    pr = _prof(n)
    assert pr.pfx == f'ST{n}' and pr.label == f'ST Touch Break · {tab}' and pr.spec.tab == tab and pr.spec.kind == 'tb'
    assert pr.symbol == sym and pr.instrument == ('BFO' if sym == 'SENSEX' else 'NFO') and sim.mine_serial(n) == serial
    assert pr.state_file().endswith(f'simple_trader_{n}_state.json')
    s = algo.settings('u', pr)
    assert s['mode'] == 'paper'                                               # nothing live until the tab says so
    assert (s['bar'], s['st_period'], s['st_mult'], s['stop_touch'], s['min_wick_pct']) == (bar, stp, stm, stop, wick)
    assert (s['touch_tol_pct'], s['min_body_pct'], s['outside_bar'], s['max_trades']) == (tol, body, outside, mx)
    ex = ROW_EXTRAS.get(n, {})
    assert (s['direction'], s['modes'], s['premium'], s['sl_pct'], s['tsl_x'], s['tsl_y']) == (
        direction, modes, premium, ex.get('sl_pct', 0), 0, 0)
    assert (s['vwap_side'], s.get('breakeven_rr', 0), s.get('lock_to_rr', 0)) == (
        ex.get('vwap_side', False), ex.get('breakeven_rr', 0), ex.get('lock_to_rr', 0))
    live = tb.engine_for(pd.DataFrame({'open': [1.0], 'high': [1.0], 'low': [1.0], 'close': [1.0]},
                                      index=pd.DatetimeIndex(['2026-12-07 09:15'])), s, bar)
    assert (live.vwap_side, live.breakeven_rr, live.lock_to_rr) == (
        ex.get('vwap_side', False), ex.get('breakeven_rr', 0), ex.get('lock_to_rr', 0))
    assert algo.SimpleTraderAlgo._window(SimpleNamespace(spec=pr.spec)) == {
        'entry_start': start, 'entry_end': end, 'exit_cutoff': cutoff}
    from trading_app.app.routes import api


def test_the_mine_tabs_are_8_and_the_seven_saved_rows_then_banknifty_and_sensex():
    assert [n for n, _, _ in sim.MINE_TABS] == list(range(8, 16)) + list(range(32, 41)) + list(range(19, 32)) + [69]
    assert not any(n in sim.SPECS for n in range(41, 54))         # the 2026-11-29 BANKNIFTY rows 41-53 are gone
    assert sim.MINE_TABS[0] == (8, 'mine-nifty', 'mnn')
    assert sim.MINE_SYMBOLS == ['NIFTY', 'BANKNIFTY', 'SENSEX']
    assert sim.RETIRED[16].kind == 'hs'            # 16-18 were Hull Suite, retired from /algo 2026-12-08
    assert len({sim.SPECS[n].tab for n, _, _ in sim.MINE_TABS}) == 31
    assert sim.SPECS[9].tab == 'NIFTY - Sell - 5m - #15' and sim.SPECS[15].tab == 'NIFTY - Buy - 5m - #2'
    assert len({k for _, k, _ in sim.MINE_TABS}) == 31 and len({p for _, _, p in sim.MINE_TABS}) == 31
    assert [sim.mine_serial(n) for n in (8, 15, 19, 31, 69, 32, 40)] == [1, 8, 1, 13, 14, 1, 9]    # each index numbers its own
    assert all(sim.SPECS[n].symbol == 'BANKNIFTY' and sim.SPECS[n].premium == 500 for n in BANKNIFTY_ROWS)
    assert all(sim.SPECS[n].symbol == 'SENSEX' and sim.SPECS[n].premium == 500 for n in SENSEX_ROWS)


@pytest.mark.parametrize('n', sorted(ALL_ROWS))
def test_each_mine_row_enters_live_on_the_candles_its_backtest_trades(n, monkeypatch):
    """The row's own numbers, setups and window, walked minute by minute over 20 sessions: every trade
    its backtest enters is entered live — a close-confirmed row at that close and price, an intrabar row
    in the same minute on the same side (Through setups included) — and never outside the window."""
    tab, bar, stp, stm, modes, stop, wick, tol, body, outside, start, end, cutoff, mx, direction = ALL_ROWS[n]
    monkeypatch.setattr(tb, 'MAX_CHASE_RISK_FRAC', 1e9)                       # a minute's extreme is not a chase
    anchor = pd.Timedelta(hours=9, minutes=15)
    for seed in range(n, n + 60):                                 # the first data that gives it trades (a Through too)
        rng = np.random.default_rng(seed)
        rows, stamps, price = [], [], 22000.0
        for d in pd.bdate_range('2026-09-01', periods=20):                   # 20 sessions of 1-minute candles
            for k in range(375):
                o = price
                price += rng.normal(0, 4) + (0.6 if (d.day // 3) % 2 else -0.6)
                rows.append((o, max(o, price) + abs(rng.normal(0, 1)), min(o, price) - abs(rng.normal(0, 1)), price))
                stamps.append(pd.Timestamp(f'{d.date()} 09:15') + pd.Timedelta(minutes=k))
        mins = pd.DataFrame(rows, columns=['open', 'high', 'low', 'close'], index=pd.DatetimeIndex(stamps))
        key = (mins.index - anchor).floor(f'{bar}min') + anchor
        df = mins.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'),
                                   close=('close', 'last'))
        eng = StTouchBreakEngine(df.reset_index(names='date'), st_period=stp, st_mult=stm, modes=modes,
                                 direction=direction, min_wick_pct=wick, touch_tol_pct=tol, min_body_pct=body,
                                 outside_bar=outside, stop_mode='touch' if stop else 'close', entry_start=start,
                                 entry_end=end, exit_cutoff=cutoff, max_trades_per_day=99, minutes=mins,
                                 bar_minutes=bar, vwap_side=ROW_EXTRAS.get(n, {}).get('vwap_side', False))
        trades = eng.simulate()
        if trades and (modes == 'bounce' or any(tr['setup'] == 'Through' for tr in trades)):
            break
    s = dict(sim.SPECS[n].fixed, **sim.SPECS[n].params)
    s.update(max_trades=99, entry_start=sim.SPECS[n].entry_start)              # as settings() adds it
    confirm = tb.confirm_at_close(s)
    # live arms nothing until it holds st_period + 3 candles (on_bar); the backtest's frame has no such floor, so a
    # touch inside the first session's run-in (15m, length 7: before 11:45) is not a live trade. Live always has
    # days of history, so only this synthetic first session is affected.
    warm = df.index[min(len(df) - 1, stp + 2)]
    want = {(tr['entry_time'][:16], tr['entry_price'] if confirm else tr['type']) for tr in trades
            if pd.Timestamp(tr['entry_time']) > warm + pd.Timedelta(minutes=bar)}
    got, day, nxt = set(), None, 0
    bar_starts = list(df.index)
    for ts, m in mins.iterrows():
        date_str = str(ts.date())
        if day is None or day['date'] != date_str:
            day = tb.new_day(date_str)
        while nxt < len(bar_starts) and bar_starts[nxt] + pd.Timedelta(minutes=bar) <= ts:
            for ev in tb.on_bar(day, df.iloc[:nxt + 1], s, bar_minutes=bar):          # a candle closed
                if ev['event'] == 'entry':
                    at = pd.Timestamp(ev['bar']) + pd.Timedelta(minutes=bar)
                    got.add((at.strftime('%Y-%m-%d %H:%M'), ev['trade']['index_cross']))
                    ev['trade']['status'] = 'closed'                           # one at a time: free the slot
            nxt += 1
        for px in (m['high'], m['low']):                                       # the minute's two extremes
            for ev in tb.on_price(day, px, ts.strftime('%H:%M'), s, bar_minutes=bar):
                if ev['event'] == 'entry':
                    got.add((ts.strftime('%Y-%m-%d %H:%M'), ev['trade']['type']))
                    ev['trade']['status'] = 'closed'
    assert want, 'the synthetic sessions gave the backtest nothing to compare'
    assert want <= got
    if modes != 'bounce':
        assert any(tr['setup'] == 'Through' for tr in trades)                  # the new path was exercised
    # the break CANDLE must start inside the window (backtest: tmin[e] <= entry_end; live: bar_end <= entry_end),
    # so an intrabar fill may land in the minutes of the candle that starts at entry_end
    def candle_start(t):
        t = pd.Timestamp(t) - pd.Timedelta(minutes=bar if confirm else 0)
        return ((t - t.normalize() - anchor).floor(f'{bar}min') + anchor + t.normalize()).strftime('%H:%M')
    bad = [t for t, _ in got if not start <= candle_start(t) <= end]
    assert not bad, bad[:5]


def test_a_through_setup_arms_the_side_that_breaks_through_the_line():
    """An uptrend touch on a SELL-only Through row arms a short below the touch LOW; on a Bounce row it
    arms nothing (the bounce side is a buy)."""
    rows, _, _ = _touch_setup()
    for modes, armed in (('through', True), ('bounce', False)):
        day = tb.new_day(DAY)
        ev = tb.on_bar(day, _bars(rows), dict(S, direction='short', modes=modes, outside_bar='first'))
        if armed:
            t = [e['trade'] for e in ev if e['event'] == 'armed'][0]
            assert t['type'] == 'Short' and t['setup'] == 'Through' and t['level'] == round(rows[-1][2], 2)
            assert t['risk'] == round(rows[-1][1] - rows[-1][2], 2)            # the touch candle's range
        else:
            assert not [e for e in ev if e['event'] == 'armed']


def test_the_paper_thread_sells_after_a_minute_that_wicked_through_the_stop_unseen_by_the_poll(paper8):
    paper8.update(ST8_MIN_BODY_PCT='0', ST8_OUTSIDE_BAR='first')
    rows, _, _ = _touch_setup()
    a = _FakeAlgo('u', _prof(8), _bars(rows))
    t0 = _bars(rows).index[-1] + pd.Timedelta(minutes=3)                    # the break candle's start
    at = lambda ts, s=10: (ts + pd.Timedelta(seconds=s)).to_pydatetime().replace(tzinfo=IST)   # noqa: E731
    a.tick(at(t0))
    t = a.state['day']['trades'][0]
    a.spot = t['level'] + 0.4
    a.tick(at(t0, 70))
    assert t['status'] == 'open'
    rows.append((rows[-1][3], t['level'] + 2, rows[-1][3], t['level'] + 1.5))
    a.frame = _bars(rows)
    a.spot = t['level'] + 1.5
    a.tick(at(t0 + pd.Timedelta(minutes=3)))                               # the entry candle closes
    sl = t['stop_line']
    assert t['status'] == 'open' and sl
    a.spot = sl + 1                                                        # every poll reads above the line
    wick = t0 + pd.Timedelta(minutes=4)
    a.minutes = [{'date': (wick - pd.Timedelta(minutes=1)).tz_localize(IST), 'open': sl + 1, 'high': sl + 2,
                  'low': sl + 0.5, 'close': sl + 1},
                 {'date': wick.tz_localize(IST), 'open': sl + 1, 'high': sl + 1.2, 'low': sl - 0.26, 'close': sl + 0.6}]
    a.tick(at(wick, 40))                                                   # the minute is still forming
    assert t['status'] == 'open'
    a.tick(at(wick + pd.Timedelta(minutes=1), 2))                          # it has closed: read, and out
    assert t['status'] == 'closed' and t['result'] == 'SuperTrend stop'
    assert t['exit_time'] == (wick + pd.Timedelta(minutes=1)).strftime('%H:%M')   # the backtest's stamp
    assert t['index_exit'] == pytest.approx(a.spot, abs=0.05)                  # booked at the index it sold at


def test_the_touch_stop_is_polled_every_second_near_its_line():
    """2 Nov 2026 #4 Short: the index crossed 23,247.81 by 2 pts late in the 13:57 minute."""
    from datetime import datetime
    from trading_app.algo.simple_trader import simple_trader_algo as st
    a = st.SimpleTraderAlgo('u', _prof(8))
    now = datetime(2026, 11, 2, 13, 57, 30)
    t = {'n': 4, 'status': 'open', 'stop_line': 23247.81}
    a.state = {'day': {'last_bar': '2026-11-02 13:51:00', 'trades': [t]}, 'spot': 23240.0}
    assert a._poll_wait(now) == 1.0                                  # 7.8 pts away: inside 0.1 %
    a.state['spot'] = 23200.0
    assert a._poll_wait(now) > 1.0                                   # 48 pts away: the ordinary poll
    t['status'] = 'closed'
    a.state['spot'] = 23247.0
    assert a._poll_wait(now) > 1.0


def test_a_both_direction_bounce_and_through_row_arms_both_sides_and_the_first_break_wins():
    """Direction Both + Bounce and Through (BANKNIFTY Both #2, #4): an uptrend touch arms the bounce above the touch
    high AND the through below its low, as the backtest watches both. Intrabar, the side crossed first is entered and
    the other dropped."""
    rows, _, _ = _touch_setup()
    s = dict(S, direction='both', modes='both', outside_bar='first', min_body_pct=0.0)
    day = tb.new_day(DAY)
    ev = tb.on_bar(day, _bars(rows), s)
    armed = [e['trade'] for e in ev if e['event'] == 'armed']
    assert [(t['type'], t['setup']) for t in armed] == [('Long', 'Bounce'), ('Short', 'Through')]
    assert armed[0]['level'] == round(rows[-1][1], 2) and armed[1]['level'] == round(rows[-1][2], 2)
    start = armed[0]['break_start']
    hhmm = f'{start // 60:02d}:{start % 60:02d}'
    ev = tb.on_price(day, armed[1]['level'] - 0.05, hhmm, s)                   # the low goes first
    assert [(e['event'], e['trade']['type']) for e in ev] == [('entry', 'Short'), ('expired', 'Long')]
    assert armed[0]['status'] == 'expired' and armed[1]['status'] == 'open'
    assert tb.on_price(day, armed[0]['level'] + 1, hhmm, s) == []             # the dropped side never enters


def _walk_live(mins, df, bar, s):
    """Every candle close (on_bar), each closed minute (on_minute) and the minute's two extremes (on_price),
    one trade at a time as the thread runs it: {entry minute: (exit minute, reason)} and the lock events."""
    out, locks, day, nxt = {}, [], None, 0
    starts = list(df.index)
    for ts, m in mins.iterrows():
        date_str = str(ts.date())
        if day is None or day['date'] != date_str:
            day = tb.new_day(date_str)
        while nxt < len(starts) and starts[nxt] + pd.Timedelta(minutes=bar) <= ts:
            for ev in tb.on_bar(day, df.iloc[:nxt + 1], s, bar_minutes=bar):
                t = ev['trade']
                if ev['event'] == 'entry':
                    t['entered'] = (pd.Timestamp(ev['bar']) + pd.Timedelta(minutes=bar)).strftime('%Y-%m-%d %H:%M')
                elif ev['event'] == 'lock':
                    locks.append(t['entered'])
                elif ev['event'] == 'exit' and t['status'] == 'open':
                    t['status'] = 'closed'
                    out[t['entered']] = (ts.strftime('%Y-%m-%d %H:%M'), ev['reason'])
            nxt += 1
        prev = ts - pd.Timedelta(minutes=1)
        if prev in mins.index and str(prev.date()) == date_str:
            pm = mins.loc[prev]
            for ev in tb.on_minute(day, {'ts': prev.strftime('%Y-%m-%d %H:%M:%S'), 'high': pm['high'],
                                         'low': pm['low'], 'close': pm['close']}, s, bar_minutes=bar):
                if ev['trade']['status'] == 'open':
                    ev['trade']['status'] = 'closed'
                    out[ev['trade']['entered']] = (prev.strftime('%Y-%m-%d %H:%M'), ev['reason'] + ' (minute)')
        for px in ((m['high'], m['low']) if m['close'] >= m['open'] else (m['low'], m['high'])):
            for ev in tb.on_price(day, px, ts.strftime('%H:%M'), s, bar_minutes=bar):
                t = ev['trade']
                if ev['event'] == 'exit' and t['status'] == 'open':
                    t['status'] = 'closed'
                    out[t['entered']] = (ts.strftime('%Y-%m-%d %H:%M'), ev['reason'])
    return out, locks


@pytest.mark.parametrize('n', [34, 35, 36])
def test_a_breakeven_lock_row_moves_its_stop_and_exits_where_its_backtest_does(n):
    """The rows priced with breakeven 1.5 R → stop 0.25 R past the fill: on synthetic sessions every trade the
    backtest closes at 'Profit lock' is closed live by the same lock, in the minute the backtest books it."""
    sp = sim.SPECS[n]
    s = dict(sp.fixed, **sp.params)
    s.update(max_trades=sp.max_trades, entry_start=sp.entry_start)
    anchor = pd.Timedelta(hours=9, minutes=15)
    for seed in range(200):
        rng = np.random.default_rng(seed)
        rows, stamps, price = [], [], 50000.0
        for d in pd.bdate_range('2026-09-01', periods=20):
            for k in range(375):
                o = price
                price += rng.normal(0, 9) + (1.5 if (d.day // 3) % 2 else -1.5)
                rows.append((o, max(o, price) + abs(rng.normal(0, 2)), min(o, price) - abs(rng.normal(0, 2)), price))
                stamps.append(pd.Timestamp(f'{d.date()} 09:15') + pd.Timedelta(minutes=k))
        mins = pd.DataFrame(rows, columns=['open', 'high', 'low', 'close'], index=pd.DatetimeIndex(stamps))
        key = (mins.index - anchor).floor(f'{sp.bar}min') + anchor
        df = mins.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'))
        trades = StTouchBreakEngine(
                        df, st_period=s['st_period'], st_mult=s['st_mult'], touch_tol_pct=s['touch_tol_pct'],
                        min_wick_pct=s['min_wick_pct'], min_body_pct=s['min_body_pct'], modes=s['modes'],
                        direction=s['direction'], stop_mode='touch', entry_start=sp.entry_start, entry_end=s['entry_end'],
                        exit_cutoff=s['exit_cutoff'], max_trades_per_day=sp.max_trades, minutes=mins, bar_minutes=sp.bar,
                        outside_bar=s['outside_bar'], breakeven_rr=s['breakeven_rr'], lock_to_rr=s['lock_to_rr'])
        trades = trades.simulate()
        if any(t['exit_reason'] == 'Profit lock' for t in trades):
            break
    locked = [t for t in trades if t['exit_reason'] == 'Profit lock']
    assert locked, 'the synthetic sessions gave no profit-lock exit'
    live, locks = _walk_live(mins, df, sp.bar, s)
    for t in locked:
        e = t['entry_time'][:16]
        assert e in live and e in locks, (e, live.get(e))
        assert live[e][1].startswith('Profit lock') and live[e][0] == t['exit_time'][:16], (t, live[e])


def test_vwap_side_arms_only_the_side_the_touch_candle_closed_on():
    """A touch candle closing below the session VWAP arms no long (and a long-only row nothing) with VWAP side on."""
    rows, _, _ = _touch_setup()
    bars = _bars(rows)
    s = dict(S, direction='both', modes='both', outside_bar='first')
    day = tb.new_day(DAY)
    base = [e['trade']['type'] for e in tb.on_bar(day, bars, s) if e['event'] == 'armed']
    vw = tb.engine_for(bars, s, 3)._columns()['vwap'][-1]
    above = float(bars['close'].iloc[-1]) > vw
    day = tb.new_day(DAY)
    got = [e['trade']['type'] for e in tb.on_bar(day, bars, dict(s, vwap_side=True)) if e['event'] == 'armed']
    assert got == [x for x in base if (x == 'Long') == above] and len(got) < len(base)


def test_a_restart_past_a_finished_trade_still_arms_the_touch_candle_that_just_closed(paper8):
    """10 Dec 2026, spec 161: started late, its catch-up met a trade already entered and stopped out. That trade stayed
    'open' to the end of the catch-up (one at a time), so no later touch was armed. A fresh start must end where the
    algo that ran all day is: the finished trade is missed, and the touch candle that just closed is waiting."""
    rng = np.random.default_rng(3)
    rows, price = [], 22000.0
    for _ in range(115):                                                       # one session of 3-minute bars
        o = price
        price += rng.normal(0, 9)
        rows.append((o, max(o, price) + abs(rng.normal(0, 4)), min(o, price) - abs(rng.normal(0, 4)), price))
    df = _bars(rows)
    paper8.update(ST8_MIN_BODY_PCT='0', ST8_MIN_WICK_PCT='0')

    def tick_at(a, k):
        a.spot = float(df['close'].iloc[k])
        a.tick((df.index[k] + pd.Timedelta(minutes=3, seconds=10)).to_pydatetime().replace(tzinfo=IST))

    all_day = _FakeAlgo('u', _prof(8), df)
    checked = 0
    for k in range(12, len(df)):
        tick_at(all_day, k)
        trades = all_day.state['day']['trades']
        ts = df.index[k].strftime('%Y-%m-%d %H:%M:%S')
        waiting = [t for t in trades if t['status'] == 'armed' and t['signal_bar'] == ts]
        if not waiting or not any(t['status'] == 'closed' for t in trades):
            continue
        late = _FakeAlgo('late', _prof(8), df)
        late._load_state = lambda today: {'day': tb.new_day(today), 'log': []}
        late._save_state = lambda: None
        tick_at(late, k)
        got = late.state['day']['trades']
        assert [t['signal_bar'] for t in got if t['status'] == 'armed'] == [ts]
        missed = [t for t in got if t['status'] == 'missed']
        assert missed and all('while the algo was not watching' in t['error'] and not t['legs'] for t in missed)
        assert not any(t['status'] in ('open', 'closed') for t in got)         # nothing was bought on the way
        assert late.state['day']['watch_from'] == (df.index[k] + pd.Timedelta(minutes=3)).strftime('%H:%M')
        checked += 1
    assert checked >= 2


def test_a_candle_that_closes_a_trade_can_arm_the_next_setup():
    """The backtest frees the slot from the exit candle itself (the next break candle may start right after it), so a
    touch on the candle that ends a trade trades. Live returned after the exit until 2026-12-14 and armed nothing:
    📈 #7 BANKNIFTY that day, out on the 10:30 close, the backtest sold the 10:15 touch at 10:32 and live did not."""
    rows, _, _ = _touch_setup()
    df = _bars(rows)
    day = tb.new_day(DAY)
    old = {'n': 1, 'type': 'Short', 'status': 'open', 'entry_bar_start': 0}   # the uptrend closes this short
    day['trades'].append(old)
    evs = tb.on_bar(day, df, S)
    assert [e['event'] for e in evs] == ['exit', 'armed']
    assert evs[0]['trade'] is old and evs[1]['trade']['type'] == 'Long'
    assert evs[1]['trade']['signal_bar'][11:16] == _hhmm_of(df, len(df) - 1)


def test_a_trade_still_held_arms_nothing():
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    day['trades'].append({'n': 1, 'type': 'Long', 'status': 'open', 'entry_bar_start': 0})
    assert [e['event'] for e in tb.on_bar(day, _bars(rows), S)] == []


def test_a_catch_up_reads_the_newest_open_trade():
    """A restart's catch-up books its events only at the end, so a trade it saw exit is still 'open' on the next
    candle; the trade entered after it is the one that candle is about."""
    rows, _, _ = _touch_setup()
    day = tb.new_day(DAY)
    day['trades'] += [{'n': 1, 'type': 'Short', 'status': 'open', 'entry_bar_start': 0},
                      {'n': 2, 'type': 'Long', 'status': 'open', 'entry_bar_start': 0}]
    assert tb.on_bar(day, _bars(rows), S) == []                     # the long is held, so no exit and nothing armed


def test_the_order_decided_at_a_close_goes_out_before_the_next_broker_read(paper8):
    """16 Dec 2026, 14:10, 🏆 14 / ⭐ 10: decided 1.6 s after the close, bought at 5.0 s. In between the thread read the
    1-minute bars for the stop it was about to have, and that read lost its connection and waited out a retry."""
    rng = np.random.default_rng(3)
    rows, price = [], 22000.0
    for _ in range(115):
        o = price
        price += rng.normal(0, 9)
        rows.append((o, max(o, price) + abs(rng.normal(0, 4)), min(o, price) - abs(rng.normal(0, 4)), price))
    df = _bars(rows)
    paper8.update(ST8_MIN_BODY_PCT='0', ST8_MIN_WICK_PCT='0')
    a = _FakeAlgo('u', _prof(8), df)
    seen = []

    def today_minutes(today):
        held = [t for t in a.state['day']['trades'] if t['status'] == 'open']
        seen.extend(bool(t.get('legs')) for t in held)
        raise ConnectionError('reset by peer')
    a._today_minutes = today_minutes
    for k in range(12, len(df)):
        a.spot = float(df['close'].iloc[k])
        a.tick((df.index[k] + pd.Timedelta(minutes=3, seconds=10)).to_pydatetime().replace(tzinfo=IST))
    assert len(seen) >= 3 and all(seen)             # every read found the trade already bought


def test_a_restart_on_a_day_without_trades_keeps_when_the_algo_began_watching(paper8):
    """1 Jan 2027: restarted at 13:43, every strategy without a trade read 'watching since 13:43', so a trade it had
    missed in the morning would have shown as 'Not running' on ⚖ Compare."""
    flat = _bars([(22000.0, 22000.0, 22000.0, 22000.0)] * 60)
    _FakeAlgo('u', _prof(8), flat).tick(_at(9, 18))
    again = _FakeAlgo('u', _prof(8), flat)
    again.tick(_at(11, 30))
    assert again.state['day']['trades'] == []
    assert again.state['day']['watch_from'] == '09:18'


def test_a_state_file_that_cannot_be_read_is_not_written_over_for_it(paper8):
    prof = _prof(8)
    with open(prof.state_file(), 'w') as f:
        f.write('{"day": half a file')
    _FakeAlgo('u', prof, _bars([(22000.0, 22000.0, 22000.0, 22000.0)] * 60)).tick(_at(9, 18))
    with open(prof.state_file()) as f:
        assert f.read() == '{"day": half a file'
