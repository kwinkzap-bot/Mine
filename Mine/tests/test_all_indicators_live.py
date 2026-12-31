"""ALL Indicators live algos (specs 70-73, the /algo ALL Indicators tab): the four intraday rows ticked on the
ALL Indicators Find Best Params board, run on the Simple Trader chassis. The decisions are replayed against
StAllIndicatorsEngine — the backtest — including the SuperTrend touch stop of row 3. No broker, no network."""
import numpy as np
import pandas as pd
import pytest

from trading_app.algo.simple_trader import simple_trader_algo as algo
from trading_app.Backtest.st_all_indicators_engine import StAllIndicatorsEngine
from trading_app.service import simple_trader_live_engine as sim

# Retired from /algo on 2026-12-08 (sim.RETIRED); the engines still run as the 🏆 / ⭐ portfolio copies, so the
# live = backtest checks below keep holding them, on the specs as they were.
SPECS = {**sim.SPECS, **sim.RETIRED}


def _prof(n):
    from trading_app.algo.simple_trader import simple_trader_algo as a
    return a.PROFILES.get(n) or a.SimpleProfile(SPECS[n])


@pytest.fixture(autouse=True)
def _retired_specs_resolve(monkeypatch):
    """The live engine reads its spec back from SPECS by number; these tests run the retired specs as they were."""
    from trading_app.app.routes import api  # noqa: F401  the routes are made from SPECS as it loads: before the old ones are back
    for n, sp in sim.RETIRED.items():
        monkeypatch.setitem(sim.SPECS, n, sp)
from trading_app.service import st_touch_break_live_engine as tb

SAI = (70, 71, 72, 73)


def _bars(bar, days=None, seed=5, start='2025-03-03'):
    days = days or (8 if bar == 1 else 12)
    rng = np.random.default_rng(seed)
    rows, k = [], 0
    for d in pd.bdate_range(start, periods=days):
        t0 = pd.Timestamp(d) + pd.Timedelta(hours=9, minutes=15)
        for j in range(int(375 / bar)):
            base = 22000 + 220 * np.sin(k / 23.0) + 90 * np.sin(k / 7.0)
            o = base + rng.normal(0, 6)
            c = base + 6 + rng.normal(0, 6)
            rows.append((t0 + pd.Timedelta(minutes=bar * j), o, max(o, c) + abs(rng.normal(0, 4)),
                         min(o, c) - abs(rng.normal(0, 4)), c, 1000))
            k += 1
    return pd.DataFrame(rows, columns=['date', 'open', 'high', 'low', 'close', 'volume']).set_index('date')


# Thresholds loosened so the synthetic series trades; which gates are on, the window and the stop are the row's.
LOOSE = dict(rsi_level=52, rsi_cap=100, bb_mult=0.3, wr_level=-70, cci_level=-100, cpr_narrow=100, ema_period=20)


def _s(n):
    sp = SPECS[n]
    return dict(sp.params, **LOOSE, spec=n, max_trades=sp.max_trades, entry_start=sp.entry_start,
                entry_end=sp.fixed['entry_end'], exit_cutoff=sp.fixed['exit_cutoff'],
                stop_touch=1 if sim.touch_stop(sp) else 0)


def _replay(n, bars, date):
    """One session's candles one at a time; an exit event closes the trade as the thread does (exit_time = the
    clock when it is acted on: the next candle's start for a candle-close exit)."""
    sp, s = SPECS[n], _s(n)
    day = sim.new_day(date)
    out = []
    for i in [i for i, t in enumerate(bars.index) if str(t.date()) == date]:
        end = bars.index[i] + pd.Timedelta(minutes=sp.bar)
        for e in sim.on_bar(day, bars.iloc[:i + 1], s):
            if e['event'] == 'entry':
                out.append(('entry', e['trade']['signal_bar']))
            else:
                e['trade'].update(status='closed', result=e['reason'], exit_time=end.strftime('%H:%M'))
                out.append(('exit', e['bar'], e['reason']))
        for e in sim.time_exits(day, end.strftime('%H:%M'), sp.fixed['exit_cutoff']):
            e['trade'].update(status='closed', result='Time Exit', exit_time=end.strftime('%H:%M'))
            out.append(('exit', None, 'Time Exit'))
    return out


def test_the_four_rows_are_the_boards():
    rows = {n: SPECS[n] for n in SAI}
    assert sim.SAI_TABS == []
    assert all(n in sim.RETIRED for n in SAI)   # off /algo since 2026-12-08 (test_simple_trader_live)
    assert all(sp.cls is StAllIndicatorsEngine and sp.kind == 'st' and sp.group == 'sai' for sp in rows.values())
    assert all(sp.symbol == 'NIFTY' and sp.side == 'long' and sp.premium == 250 for sp in rows.values())
    assert all((sp.sl_pct, sp.tsl_x, sp.tsl_y) == (15, 15, 10) for sp in rows.values())
    assert [rows[n].bar for n in SAI] == [1, 1, 3, 3]
    assert rows[70].fixed['entry_end'] == '13:00' and rows[71].fixed['use_ema'] and not rows[70].fixed['use_ema']
    assert [sim.touch_stop(rows[n]) for n in SAI] == [False, False, True, False]
    r3 = rows[72]
    assert not (r3.fixed['use_rsi'] or r3.fixed['use_cci'] or r3.fixed['use_ema'])
    assert r3.fixed['use_st'] and r3.fixed['use_bb'] and r3.fixed['use_wr'] and r3.fixed['use_pivot'] and r3.fixed['use_cpr_narrow']
    assert (r3.params['st_period'], r3.params['st_mult'], r3.params['bb_period'], r3.params['bb_mult'],
            r3.params['wr_level']) == (7, 2.0, 15, 3.0, -40.0)


def test_engine_kwargs_carry_the_rows_window_and_stop():
    kw = sim.engine_kwargs(SPECS[70], {})
    assert kw['entry_end'] == '13:00' and kw['exit_cutoff'] == '15:14' and kw['stop_mode'] == 'close'
    assert sim.engine_kwargs(SPECS[72], {})['stop_mode'] == 'touch'
    # the other kinds keep the 15:14 default
    assert sim.engine_kwargs(SPECS[1], {})['entry_end'] == '15:14'


@pytest.mark.parametrize('n', SAI)
def test_the_live_replay_takes_the_backtests_entries(n):
    sp = SPECS[n]
    bars = _bars(sp.bar)
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, _s(n))).run()
    dates = sorted({str(t.date()) for t in bars.index})[-4 if sp.bar == 1 else -8:]
    want = [t['entry_time'] for t in trades if t['entry_time'][:10] in dates]
    got = []
    for d in dates:
        got += [str(pd.Timestamp(x[1]) + pd.Timedelta(minutes=sp.bar)) for x in _replay(n, bars, d) if x[0] == 'entry']
    assert want, f'spec {n}: the synthetic series fired nothing'
    assert got == want


def test_the_touch_row_exits_on_the_candle_that_traded_through_the_line():
    sp = SPECS[72]
    bars = _bars(sp.bar)
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, _s(72))).run()
    stops = {t['entry_time']: t for t in trades if t['exit_reason'] == 'SuperTrend stop'}
    seen = 0
    for d in sorted({str(t.date()) for t in bars.index})[-8:]:
        rep = _replay(72, bars, d)
        it = iter(rep)
        for x in it:
            if x[0] != 'entry':
                continue
            ex = next(it)
            bt = stops.get(str(pd.Timestamp(x[1]) + pd.Timedelta(minutes=sp.bar)))
            if bt:
                seen += 1
                # caught at the close of the candle whose low went through the line (the backtest books it inside it)
                assert ex[2] == 'SuperTrend stop' and ex[1][:16] <= bt['exit_time'][:16] < str(
                    pd.Timestamp(ex[1]) + pd.Timedelta(minutes=sp.bar))[:16]
    assert seen, 'no touch stop to compare'


def test_the_touch_stop_is_watched_between_candles_from_the_candle_after_the_entry():
    s = _s(72)
    day = sim.new_day('2025-03-03')
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'signal_bar': '2025-03-03 10:00:00', 'entry_bar_start': 603,
         'stop_line': 22000.0}
    day['trades'].append(t)
    assert tb.watching(day, '10:04', s, 3) and tb.minute_watch(day, s)
    assert tb.on_price(day, 21990.0, '10:04', s, 3) == []                     # still the entry candle (10:03-10:05)
    ev = tb.on_price(day, 22000.5, '10:06', s, 3)
    assert ev == []
    ev = tb.on_price(day, 21999.0, '10:06', s, 3)
    assert ev and ev[0]['reason'] == 'SuperTrend stop'
    # a close row has nothing to watch between candles
    assert not tb.watching(day, '10:06', _s(73), 3)


def test_after_a_touch_stop_the_same_candle_does_not_re_enter():
    sp = SPECS[72]
    full = _bars(sp.bar)
    s = dict(_s(72), max_trades=5)
    sig = sp.cls(full.copy(), **sim.engine_kwargs(sp, s)).signals()['signal']
    i = next(i for i in range(len(full) - 1, 0, -1) if sig[i] == 1 and full.index[i].hour < 15)
    bars, ts = full.iloc[:i + 1], full.index[i]

    def day_with(exit_hhmm):
        day = sim.new_day(str(ts.date()))
        day['trades'].append({'n': 1, 'type': 'Long', 'status': 'closed', 'result': 'SuperTrend stop',
                              'exit_time': exit_hhmm, 'entry_bar_start': 0})
        return day
    # stopped inside this very candle: the backtest's next trade starts from a later signal
    assert sim.on_bar(day_with((ts + pd.Timedelta(minutes=1)).strftime('%H:%M')), bars, s) == []
    # stopped in an earlier candle: this candle's signal is taken
    ev = sim.on_bar(day_with((ts - pd.Timedelta(minutes=3)).strftime('%H:%M')), bars, s)
    assert ev and ev[0]['event'] == 'entry'


def test_each_row_is_its_own_algo_flags_files_and_paper_by_default(monkeypatch):
    from trading_app.app.routes import api
    env = {}
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': env.get(name, default))
    for n in SAI:
        p = _prof(n)
        assert p.pfx == f'ST{n}'
        assert p.state_file().endswith(f'simple_trader_{n}_state.json')
        assert algo._label(p.spec).startswith('ALL Indicators · NIFTY - Buy - ')
        s = algo.settings('u', p)
        assert s['mode'] == 'paper' and s['sl_pct'] == 15 and s['tsl_x'] == 15 and s['tsl_y'] == 10
        assert s['entry_end'] == SPECS[n].fixed['entry_end'] and s['stop_touch'] == (1 if n == 72 else 0)


def test_the_event_blackout_group_is_its_own():
    from trading_app.app.utils import event_blackout as eb
    # off /algo since 2026-12-08: the groups are the /algo tabs now, so an own-tab spec reads as Simple Trader's
    assert eb.group_of('ST70') == 'st' and eb.group_of('ST73') == 'st' and eb.group_of('ST1') == 'st'
    assert 'sai' not in dict(eb.GROUPS) and 'st' in dict(eb.GROUPS)
