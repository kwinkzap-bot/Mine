"""Simple Trader 1-7 live algos: the decisions (service/simple_trader_live_engine.py) replayed
against the Backtest engines they wrap, and the paper-mode thread (algo/simple_trader/), with
no broker and no network."""
import os
from datetime import timedelta, timezone

import functools

import numpy as np
import pandas as pd
import pytest

from trading_app.algo.simple_trader import simple_trader_algo as algo
from trading_app.service import simple_trader_live_engine as sim

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IST = timezone(timedelta(hours=5, minutes=30))

pytestmark = pytest.mark.usefixtures('retired_specs')         # 1-7 left /algo on 2026-12-31; the chassis is tested on them


@functools.lru_cache(maxsize=None)
def _bars(bar, days=10, seed=3, start='2025-03-03'):
    """A wavy synthetic index with enough swing for every rule to fire once its thresholds are loosened."""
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


# Thresholds loosened so the synthetic series produces trades; the RULE is untouched.
LOOSE = {
    1: dict(rsi_level=52, bb_mult=0.3, wr_level=-70),
    2: dict(ema_period=20, rsi_entry=48, rsi_exit=52, cci_level=-20, wr_level=-40, bb_mult=0.3, cpr_narrow=100),
    3: dict(rsi_level=52, bb_mult=0.3),
    4: dict(rsi_level=52, bb_mult=0.3),
    5: dict(rsi_level=52, bb_mult=0.3, cci_level=20, wr_level=-70),
    6: dict(rsi_level=52, bb_mult=0.3, cpr_wide=100),
    7: dict(rsi_level=52, rsi_cap=100, bb_mult=0.3, wr_level=-70, cpr_narrow=100),
}


def _s(n):
    sp = sim.SPECS[n]
    return dict(sp.params, **LOOSE[n], spec=n, max_trades=sp.max_trades, entry_start=sp.entry_start)


def _replay(n, bars, date):
    """Feed one session's candles one at a time, closing a trade on its exit event, as the thread does."""
    sp, s = sim.SPECS[n], _s(n)
    day = sim.new_day(date)
    out = []
    for i in [i for i, t in enumerate(bars.index) if str(t.date()) == date]:
        for e in sim.on_bar(day, bars.iloc[:i + 1], s):
            if e['event'] == 'entry':
                out.append(('entry', e['trade']['signal_bar'], e['trade']))
            else:
                e['trade']['status'] = 'closed'
                out.append(('exit', e['bar'], e['reason']))
        end = bars.index[i] + pd.Timedelta(minutes=sp.bar)
        for e in sim.time_exits(day, end.strftime('%H:%M'), '15:14'):
            e['trade']['status'] = 'closed'
            out.append(('exit', None, 'Time Exit'))
    return out


@pytest.mark.parametrize('n', range(1, 8))
def test_the_live_replay_takes_the_backtests_trades(n):
    sp = sim.SPECS[n]
    bars = _bars(sp.bar).copy()
    kw = sim.engine_kwargs(sp, _s(n))
    trades, _ = sp.cls(bars.copy(), **kw).run()
    dates = sorted({str(t.date()) for t in bars.index})[-5:]
    want = [t for t in trades if t['entry_time'][:10] in dates]
    got = []
    for d in dates:
        got += [x for x in _replay(n, bars, d) if x[0] == 'entry']
    assert want, f'strategy {n}: the synthetic series fired nothing — loosen LOOSE[{n}]'
    # a backtest entry is filled at the OPEN of the candle after the signal candle
    sig_to_fill = lambda ts: str(pd.Timestamp(ts) + pd.Timedelta(minutes=sp.bar))
    assert [sig_to_fill(g[1]) for g in got] == [t['entry_time'] for t in want]


@pytest.mark.parametrize('n', (1, 3, 4, 5, 6, 7))
def test_supertrend_exits_land_on_the_candle_after_the_flip(n):
    sp = sim.SPECS[n]
    bars = _bars(sp.bar).copy()
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, _s(n))).run()
    flips = {t['entry_time']: t for t in trades if t['exit_reason'].startswith('SuperTrend')}
    dates = sorted({str(t.date()) for t in bars.index})[-6:]
    seen = 0
    for d in dates:
        rep = _replay(n, bars, d)
        entries = [x for x in rep if x[0] == 'entry']
        exits = [x for x in rep if x[0] == 'exit' and x[1]]
        for en, ex in zip(entries, exits):
            bt = flips.get(str(pd.Timestamp(en[1]) + pd.Timedelta(minutes=sp.bar)))
            if bt:
                seen += 1
                assert bt['exit_time'] == str(pd.Timestamp(ex[1]) + pd.Timedelta(minutes=sp.bar))
    assert seen, f'strategy {n}: no SuperTrend exit to compare'


def test_strategy_2_exits_when_rsi_comes_back():
    sp = sim.SPECS[2]
    bars = _bars(sp.bar).copy()
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, _s(2))).run()
    rsi_exits = {t['entry_time']: t for t in trades if t['exit_reason'] == 'RSI Exit'}
    assert rsi_exits
    seen = 0
    for d in sorted({str(t.date()) for t in bars.index})[-5:]:
        rep = _replay(2, bars, d)
        for en, ex in zip([x for x in rep if x[0] == 'entry'], [x for x in rep if x[0] == 'exit']):
            bt = rsi_exits.get(str(pd.Timestamp(en[1]) + pd.Timedelta(minutes=sp.bar)))
            if bt and ex[2] == 'RSI Exit':
                seen += 1
                assert bt['exit_time'] == str(pd.Timestamp(ex[1]) + pd.Timedelta(minutes=sp.bar))
    assert seen


def test_strategy_2_buys_a_put_the_others_a_call():
    assert [sim.SPECS[n].option_type for n in range(1, 8)] == ['CE', 'PE', 'CE', 'CE', 'CE', 'CE', 'CE']
    assert sim.option_type({'type': 'Short'}) == 'PE'


def test_the_backtest_forms_numbers_are_the_defaults():
    s = sim.SPECS
    assert (s[1].sl_pct, s[1].tsl_x, s[1].tsl_y, s[1].max_trades, s[1].params['bb_period']) == (13, 15, 10, 1, 15)
    assert (s[2].sl_pct, s[2].tsl_x, s[2].tsl_y) == (15, 5, 5) and s[2].params['wr_level'] == -85
    assert s[3].entry_start == '09:31' and s[3].params['st_mult'] == 2.3
    assert s[4].data == 'fut' and s[4].bar == 5 and s[4].fixed['require_green']
    assert s[5].data == 'fut' and s[5].bar == 3 and (s[5].tsl_x, s[5].tsl_y) == (0, 0)
    assert (s[6].symbol, s[6].premium, s[6].sl_pct) == ('SENSEX', 500, 17)
    assert (s[7].symbol, s[7].params['rsi_cap'], s[7].params['wr_level']) == ('SENSEX', 80, -10)


# ── the premium stop ─────────────────────────────────────────────────────────

def test_stop_is_sl_pct_under_entry_on_the_tick_rounded_up():
    st = sim.stop_level(251.35, 251.35, 13, 15, 10)
    assert st['stop'] == 218.7 and st['kind'] == 'Stop Loss'        # 251.35 × 0.87 = 218.6745 → up to the 0.05 tick


def test_trailing_stop_steps_up_tsl_y_of_entry_for_every_tsl_x_risen():
    assert sim.stop_level(100, 114.9, 13, 15, 10)['stop'] == 87.0          # not yet one 15 % step
    st = sim.stop_level(100, 131, 13, 15, 10)                              # two steps: 87 + 2 × 10
    assert st['stop'] == 107.0 and st['kind'] == 'Trailing SL'
    assert sim.stop_level(100, 300, 15, 0, 0)['stop'] == 85.0              # strategy 5 has no trail


def test_the_peak_only_ever_lifts_the_stop():
    assert sim.stop_level(100, 131, 13, 15, 10)['stop'] >= sim.stop_level(100, 100, 13, 15, 10)['stop']


# ── the thread, in paper mode ────────────────────────────────────────────────

class _FakeAlgo(algo.SimpleTraderAlgo):
    def __init__(self, username, profile, frame):
        super().__init__(username, profile)
        self.frame, self.px, self.alerts, self.minutes = frame, 250.0, [], []

    def _option_minutes(self, t):
        return self.minutes

    def _future_px(self):
        return 23050.0

    def _bars(self, today, now):
        cut = pd.Timestamp(now.replace(tzinfo=None)) - pd.Timedelta(minutes=self.spec.bar, seconds=5)
        return self.frame[self.frame.index <= cut]

    def _spot(self):
        return 23000.0

    def _premium(self, strike, option_type):
        return self.px

    def _chain_step(self):
        return 50

    def _alert(self, *a, **k):
        self.alerts.append(a)

    def _kite_premiums(self, strikes, option_type):
        return {}


@pytest.fixture()
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(algo, '_DIR', str(tmp_path))
    env = {f'ST3_{k.upper()}': str(v) for k, v in LOOSE[3].items()}
    env['ST3_MODE'] = 'paper'
    fake = lambda u, name, default='': env.get(name, default)
    monkeypatch.setattr(algo, '_uvar', fake)
    monkeypatch.setattr(algo.base, '_uvar', fake)
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: [])   # no broker = paper (2026-12-08)
    monkeypatch.setattr(algo.base, '_flag', lambda u, name, default='false': False)
    return env


def _now_for(frame, i, bar):
    ts = frame.index[i] + pd.Timedelta(minutes=bar, seconds=10)
    return ts.to_pydatetime().replace(tzinfo=IST)


def _first_entry(n):
    sp = sim.SPECS[n]
    bars = _bars(sp.bar)
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, _s(n))).run()
    t = next(t for t in trades if t['entry_time'][:10] == str(bars.index[-1].date()) or True)
    sig = pd.Timestamp(t['entry_time']) - pd.Timedelta(minutes=sp.bar)
    return bars, bars.index.get_loc(sig)


def test_paper_entry_then_the_premium_stop_exits_and_books_a_history_row(paper):
    bars, i = _first_entry(3)
    a = _FakeAlgo('u', algo.PROFILES[3], bars)
    a.tick(_now_for(bars, i, 3))
    t = a.state['day']['trades'][0]
    assert t['status'] == 'open' and t['mode'] == 'paper' and t['legs']['paper']['entry'] == 250.0
    a.tick(_now_for(bars, i, 3))                       # marks the leg and sets the stop: 15 % under 250
    assert t['stop'] == 212.5
    a.px = 230.0
    a.tick(_now_for(bars, i, 3))
    assert t['status'] == 'open'                       # above the stop: nothing happens
    a.px = 212.0
    a.tick(_now_for(bars, i, 3))
    assert t['status'] == 'closed' and t['result'] == 'Stop Loss'
    leg = t['legs']['paper']
    assert leg['exit'] == 212.0 and leg['open'] is False
    hist = algo.load_history(algo.PROFILES[3])
    assert len(hist) == 1 and hist[0]['result'] == 'Stop Loss' and hist[0]['pnl'] < 0


def test_the_trail_lifts_the_stop_with_the_peak(paper):
    bars, i = _first_entry(3)
    a = _FakeAlgo('u', algo.PROFILES[3], bars)
    a.tick(_now_for(bars, i, 3))
    t = a.state['day']['trades'][0]
    a.tick(_now_for(bars, i, 3))
    a.px = 300.0                                       # +20 %: one 15 % step → base 212.5 + 10 % of 250
    a.tick(_now_for(bars, i, 3))
    a.tick(_now_for(bars, i, 3))
    assert t['peak'] == 300.0 and t['stop'] == 237.5
    a.px = 237.0
    a.tick(_now_for(bars, i, 3))
    assert t['status'] == 'closed' and t['result'] == 'Trailing SL'


def test_after_a_stop_the_next_signal_re_enters_up_to_max_trades():
    sp = sim.SPECS[3]
    bars = _bars(sp.bar)
    s = _s(3)
    i = _first_entry(3)[1]
    day = sim.new_day(str(bars.index[i].date()))
    sim.on_bar(day, bars.iloc[:i + 1], s)
    day['trades'][0]['status'] = 'closed'              # the option's stop ended it, as the thread does
    later = [k for k in range(i + 1, len(bars)) if str(bars.index[k].date()) == day['date']]
    ev = []
    for k in later:
        ev += sim.on_bar(day, bars.iloc[:k + 1], s)
        for e in ev:
            if e['event'] == 'entry':
                e['trade']['status'] = 'closed'
        if len(day['trades']) > 1:
            break
    assert len(day['trades']) == 2 and day['trades'][1]['n'] == 2
    assert day['trades'][1]['signal_bar'] > day['trades'][0]['signal_bar']


def test_one_trade_a_day_for_strategy_1_and_five_for_the_rest():
    assert [sim.SPECS[n].max_trades for n in range(1, 8)] == [1, 5, 5, 5, 5, 5, 5]


def test_each_algo_has_its_own_flags_files_and_dispatch_route(monkeypatch):
    from trading_app.app.routes import api
    pr = algo.PROFILES
    # 168-175 Simple Trader (1-7 until 2026-12-31), 78-110 🏆 All-round #1, 115-139 ⭐ Best score #1 (copies, 2026-12-08), 153-167 📈 Highest return #1 (2026-12-10), 176-199 Simple Trader's eight on those three (2027-01-01). ST Touch Break 8-15 /
    # 19-40 / 69, Hull Suite 16-18 + 67-68, 3 SuperTrend 54-66 and ALL Indicators 70-73 were retired from /algo on
    # 2026-12-08 (sim.RETIRED): no thread, no routes, no page.
    nums = [*range(78, 111), *range(115, 140), *range(153, 200)]
    assert sorted(set(pr) - set(sim.RETIRED)) == nums and all(pr[n].pfx == f'ST{n}' for n in nums)
    assert len({pr[n].state_file() for n in nums}) == 105 and len({pr[n].history_file() for n in nums}) == 105
    assert pr[6].symbol == 'SENSEX' and pr[6].instrument == 'BFO' and pr[4].instrument == 'NFO'
    # one broker set per tab: BROKER_<i>_SIMPLE|AR1|BS1_ACTIVE / _LOTS, read by the thread and the dispatcher alike
    for n in nums:
        key = ('AR1' if n < 111 or 176 <= n < 184 else 'BS1' if n < 140 or 184 <= n < 192 else 'HR1' if n < 168 or n >= 192 else 'SIMPLE')
        assert pr[n].bpfx == key and api._STBB_FLAGS[f'st{n}'] == key
    assert 'stbb' not in api._STBB_FLAGS                  # the ST + BB + RSI tabs are gone


def test_hull_3_supertrend_and_all_indicators_are_off_algo_but_their_copies_stay():
    """2026-12-08, the user: remove Hull Suite, 3 SuperTrend and ALL Indicators from /algo, not from the backtest — and
    ST Touch Break the same evening."""
    gone = (list(range(1, 8)) + list(range(8, 19)) + list(range(19, 41)) + list(range(54, 70)) + [70, 71, 72, 73])
    assert sim.MINE_TABS and all(n in sim.RETIRED for n, _k, _p in sim.MINE_TABS)   # still listed for /backtest's 🧲
    assert sorted(sim.RETIRED) == sorted(gone)
    # as the app itself holds them (this file's fixture puts them back for the chassis tests)
    import subprocess, sys
    code = ('from trading_app.algo.simple_trader import simple_trader_algo as a\nfrom trading_app.app.routes import api\n'
            f'print([n for n in {gone} if n in a.sim.SPECS or n in a.PROFILES or f"st{{n}}" in api._STBB_FLAGS])')
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True, env={**os.environ, 'PYTHONPATH': 'src'}, cwd=ROOT)
    assert out.stdout.strip().endswith('[]')
    assert sim.HULL_TABS == sim.TST_TABS == sim.SAI_TABS == []
    copies = [sp for sp in sim.SPECS.values() if sp.source in sim.RETIRED]
    assert copies and all(sp.portfolio for sp in copies)          # the 🏆 / ⭐ copies of them still run


def test_settings_default_to_the_backtest_form_and_env_overrides(monkeypatch):
    env = {'ST4_SL_PCT': '9', 'ST4_RSI_LEVEL': '66'}
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': env.get(name, default))
    s = algo.settings('u', algo.PROFILES[4])
    assert s['mode'] == 'paper' and s['sl_pct'] == 9 and s['tsl_x'] == 13 and s['tsl_y'] == 10
    assert s['rsi_level'] == 66 and s['rsi_period'] == 20 and isinstance(s['rsi_period'], int)
    assert s['backstop_pct'] == 9 and s['direction'] == 'long' and s['premium'] == 250


def _m(hhmm, o, h, l, c):
    return {'time': hhmm, 'open': o, 'high': h, 'low': l, 'close': c}


def _plus(hhmm, k):
    return (pd.Timestamp('2000-01-01 ' + hhmm) + pd.Timedelta(minutes=k)).strftime('%H:%M')


def test_the_stop_is_walked_on_the_options_minutes_from_the_minute_before_the_entry(paper):
    """2 Nov 2026, ST4 23050 CE: the backtest's trail is measured from the close of the minute before
    the entry and lifted by 1-minute HIGHS — a 312 high between two polls, from 247.25, is two 13 %
    steps (stop 264.60) where the fill (249.6) and the polled peak (310.45) gave one."""
    bars, i = _first_entry(3)
    a = _FakeAlgo('u', algo.PROFILES[3], bars)
    a.tick(_now_for(bars, i, 3))
    t = a.state['day']['trades'][0]
    e = t['entry_time']
    a.minutes = [_m(_plus(e, -1), 238, 241, 237, 240.0), _m(e, 240, 251, 239, 250),
                 _m(_plus(e, 1), 250, 290, 249, 270)]
    a.tick(_now_for(bars, i, 3))
    # from 240 (not the 250 fill): base 204, the 290 high is +20.8 % → one 15 % step → 204 + 24
    assert t['ref_entry'] == 240.0 and t['peak'] == 290 and t['stop'] == 228.0
    assert t['status'] == 'open'                       # the polled 250 is above it
    a.minutes.append(_m(_plus(e, 2), 270, 271, 227, 240))
    a.tick(_now_for(bars, i, 3))                       # a closed minute's low went through 228
    assert t['status'] == 'closed' and t['result'] == 'Trailing SL'


@pytest.mark.parametrize('confirm, ref, stop', [(False, 478.0, 382.4), (True, 436.0, 348.8)])
def test_a_touch_break_bought_at_its_level_has_its_stop_off_the_fill(confirm, ref, stop):
    """31 Dec 2026, spec 160: bought at 478, its 20 % stop rested at 348.80 (off the 436 close of the minute before); the
    backtest measures it from the entry. One confirmed at the candle's close keeps the close before, as the backtest."""
    a = _FakeAlgo('u', algo.PROFILES[160], None)
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'confirm': confirm, 'entry_time': '10:45', 'signal_bar': '2026-12-31 10:30:00',
         'legs': {'paper': {'entry': 478.0, 'open': True}}, 'option': {'symbol': 'SENSEX', 'strike': 81200, 'type': 'CE'}}
    a.state = {'day': {'date': '2026-12-31', 'trades': [t]}, 'log': []}
    a._settings = lambda: {'sl_pct': 20, 'tsl_x': 0, 'tsl_y': 0}
    a.minutes = [_m('10:44', 440, 445, 430, 436.0), _m('10:45', 436, 505, 380, 480), _m('10:46', 480, 490, 470, 475)]
    a._after_mark(t, 475.0)
    assert t['status'] == 'open'                       # the entry minute's own low (380) is before the buy
    assert (t['ref_entry'], t['stop']) == (ref, stop)


def test_without_option_minutes_the_poll_only_trail_still_runs_from_the_fill(paper):
    bars, i = _first_entry(3)
    a = _FakeAlgo('u', algo.PROFILES[3], bars)
    a.tick(_now_for(bars, i, 3))
    t = a.state['day']['trades'][0]
    a.tick(_now_for(bars, i, 3))
    assert 'ref_entry' not in t and t['stop'] == 212.5


def test_premium_stop_reproduces_2_nov_2026_on_kite_minutes():
    from trading_app.service.cpr_option_service import _premium_stop
    mins = [_m('09:19', 245.8, 248, 238, 247.25), _m('09:20', 246.9, 252.7, 244.45, 247.25),
            _m('10:54', 306.75, 312, 306.15, 309.3), _m('11:42', 271.05, 271.05, 265.4, 270.2),
            _m('11:43', 270.2, 270.25, 263.2, 264)]
    hit = _premium_stop(mins, 247.25, '09:19', '23:59', 13, 13, 10)
    assert hit == {'price': 264.6, 'time': '11:43', 'kind': 'Trailing SL'}
    assert _premium_stop(mins, 249.6, '09:19', '23:59', 13, 13, 10) is None    # from the fill: one step, 242.2


def _at(hms):
    return pd.Timestamp('2026-11-02 ' + hms).to_pydatetime().replace(tzinfo=IST)


def test_a_candle_is_read_a_second_after_it_closes_and_retried_every_second():
    """2 Nov 2026, ST6: a 5 s read lag on a 5 s poll put the orders 7-12 s after the close —
    14.65 premium points against the backtest's close-of-the-minute-before."""
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[6])                    # 5-minute candles
    a.state = {'day': {'last_bar': None}}
    assert a._poll_wait(_at('09:19:58')) == pytest.approx(3.05)       # woken at 09:20:01, not on the 5 s grid
    assert a._poll_wait(_at('09:20:02')) == 1                          # 09:15 not read yet: every second
    assert a._poll_wait(_at('09:20:30')) == 5                          # a feed that never delivers is not hammered
    a.state = {'day': {'last_bar': '2026-11-02 09:15:00'}}
    assert a._poll_wait(_at('09:20:02')) == 5                          # read: back to the ordinary poll


@pytest.mark.parametrize('n', [6, 105, 154])
def test_the_option_is_read_every_second_near_its_premium_stop(monkeypatch, n):
    """15 Dec 2026, spec 154: the premium went through a 185.6 stop between two 5 s polls and was sold at 178.95."""
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[n])
    cfg = {'sl_pct': 20.0}
    monkeypatch.setattr(a, '_settings', lambda: cfg)
    monkeypatch.setattr(algo.base.StBbRsiAlgo, '_poll_wait', lambda self, now: 5)
    leg = {'open': True, 'entry': 234.3, 'ltp': 197.4}
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'legs': {'1': leg}, 'ref_entry': 231.95, 'stop': 185.6}
    a.state = {'day': {'trades': [t]}}
    assert a._poll_wait(_at('12:41:00')) == 5            # 11.8 away
    leg['ltp'] = 191.0
    assert a._poll_wait(_at('12:41:00')) == 1            # 5.4 away: inside 3 %
    t['stop'], leg['ltp'] = 330.0, 335.0                 # a trailed stop, the same
    assert a._poll_wait(_at('12:41:00')) == 1
    cfg['sl_pct'] = 0                                    # no premium stop: `stop` is not a premium
    assert a._poll_wait(_at('12:41:00')) == 5
    cfg['sl_pct'], t['status'] = 20.0, 'closed'
    assert a._poll_wait(_at('12:41:00')) == 5


def test_a_candle_without_its_last_minute_is_not_closed(monkeypatch):
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[6])
    mins = pd.date_range('2026-11-02 09:15', '2026-11-02 09:18', freq='1min')
    rows = [{'date': t, 'open': 1.0, 'high': 2.0, 'low': 0.5, 'close': 1.5, 'volume': 1} for t in mins]
    monkeypatch.setattr(a, '_history_rows', lambda adapter, today: rows)
    now = _at('09:20:01')
    assert a._bars(now.date(), now).empty                              # the 09:19 minute is not in yet
    rows.append(dict(rows[-1], date=pd.Timestamp('2026-11-02 09:19')))
    assert list(a._bars(now.date(), now).index.strftime('%H:%M')) == ['09:15']


def test_the_futures_closing_session_is_not_part_of_the_day(monkeypatch):
    """17 Nov 2026, ST4/ST5: the NIFTY future's 15:30-15:39 closing-session minutes made the
    16th close 25,321 instead of the 15:29 bar's 25,300, R1 14 pts higher than the backtest's,
    and the 09:15 BUY the backtest took was never signalled live."""
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[4])                    # 5-minute candles on the future
    mins = pd.date_range('2026-11-16 15:20', '2026-11-16 15:39', freq='1min')
    rows = [{'date': t, 'open': 25300.0, 'high': 25305.0, 'low': 25295.0,
             'close': 25321.0 if t.hour * 60 + t.minute >= 930 else 25300.0, 'volume': 1} for t in mins]
    rows.insert(0, {'date': pd.Timestamp('2026-11-16 09:10'), 'open': 25200.0, 'high': 25200.0,
                    'low': 25200.0, 'close': 25200.0, 'volume': 1})   # a pre-open print
    monkeypatch.setattr(a, '_history_rows', lambda adapter, today: rows)
    now = pd.Timestamp('2026-11-17 09:00:00').to_pydatetime().replace(tzinfo=IST)
    bars = a._bars(now.date(), now)
    assert list(bars.index.strftime('%H:%M')) == ['15:20', '15:25']
    assert bars['close'].iloc[-1] == 25300.0                          # the 15:29 close, as the backtest's
    assert bars['open'].iloc[0] == 25300.0                            # nothing from before 09:15


def _picker(monkeypatch, ladder, closes):
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[6])
    a.state = {'day': {'trades': []}, 'log': []}
    monkeypatch.setattr(a, '_kite_premiums', lambda strikes, ot: {k: v for k, v in ladder.items() if k in strikes})
    monkeypatch.setattr(a, '_chain_step', lambda: 100)
    monkeypatch.setattr(a, '_premium', lambda k, ot: ladder.get(k))
    asked = []
    monkeypatch.setattr(a, '_minute_closes', lambda ks, ot, hhmm: asked.append((sorted(ks), hhmm))
                        or {k: closes[k] for k in ks if k in closes})
    return a, asked


def test_a_near_tie_is_settled_on_the_minute_before_closes_as_the_backtest_picks(monkeypatch):
    """3 Nov 2026, ST6 ≈500: at 09:20:01 76100 CE quoted 473.65 (26.35 off) and live bought it; on the
    09:19 closes the backtest prices on, 76000 CE at 526.60 (26.6 off) beat 76100 at 470.15 (29.85)."""
    ladder = {75900: 585.0, 76000: 529.0, 76100: 473.65, 76200: 420.0}
    a, asked = _picker(monkeypatch, ladder, {76000: 526.60, 76100: 470.15})
    t = {'n': 1, 'type': 'Long', 'index_entry': 76240.16, 'entry_time': '09:20'}
    pick = a._pick_strike(t, 'CE', {'premium': 500.0})
    assert asked == [([76000, 76100], '09:19')]
    assert pick == {'strike': 76000, 'premium': 529.0}


def test_without_the_minute_closes_the_live_pick_stands(monkeypatch):
    ladder = {76000: 529.0, 76100: 473.65, 76200: 420.0}
    a, _ = _picker(monkeypatch, ladder, {76100: 470.15})              # 76000's 09:19 candle not in yet
    t = {'n': 1, 'type': 'Long', 'index_entry': 76240.16, 'entry_time': '09:20'}
    assert a._pick_strike(t, 'CE', {'premium': 500.0})['strike'] == 76100


# ── the broker's SL-M sits at the backtest's stop, not one measured from the fill ───────────────

def _live_leg(backstop=235.3):
    return {'name': 'Z1', 'instance': 1, 'lots': 1, 'qty': 65, 'entry': 270.25, 'open': True,
            'entry_record': 'e1', 'sl_record': 's1', 'backstop': backstop}


def test_backstop_is_measured_from_the_minute_before_close_not_the_fill():
    """5 Nov 2026, ST4 24150 CE: fill 270.25 on a 265.70 close. 13 % under the fill is 235.3, which
    the 09:32 low of 232.05 went through; 13 % under the close is the backtest's 231.2, which it did not."""
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[4])
    assert a._backstop_trigger({'ref_quote': 265.7}, 270.25, {'backstop_pct': 13}) == 231.2
    assert a._backstop_trigger({}, 270.25, {'backstop_pct': 13}) == 235.15     # no close yet: from the fill
    assert a._backstop_trigger({'ref_quote': 265.7}, 270.25, {'backstop_pct': 0}) is None


def test_the_pick_records_the_close_of_the_strike_it_chose(monkeypatch):
    ladder = {75900: 585.0, 76000: 529.0, 76100: 473.65, 76200: 420.0}
    a, _ = _picker(monkeypatch, ladder, {76000: 526.60, 76100: 470.15})
    t = {'n': 1, 'type': 'Long', 'index_entry': 76240.16, 'entry_time': '09:20'}
    a._pick_strike(t, 'CE', {'premium': 500.0})
    assert t['ref_quote'] == 526.60


def _live_trade(a, leg, entry_time='09:20'):
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'entry_time': entry_time, 'legs': {'1': leg},
         'option': {'symbol': 'NIFTY', 'strike': 24150, 'type': 'CE'}, 'signal_bar': '2026-11-05 09:15:00'}
    a.state = {'day': {'date': '2026-11-05', 'trades': [t]}, 'log': []}
    return t


def _kept_alert(a):
    return [x for x in a.alerts if x[0] == 'stbb_order_failed']


def test_the_resting_backstop_moves_onto_the_backtests_stop_once_the_close_is_known(monkeypatch):
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    leg = _live_leg()
    t = _live_trade(a, leg)
    moved = []
    monkeypatch.setattr(a, '_modify_backstop', lambda rid, trig: moved.append((rid, trig)) or {'success': True})
    a.minutes = [_m('09:19', 269.45, 271.85, 263, 265.7), _m('09:20', 265.7, 273.3, 262.8, 264.15)]
    assert a._after_mark(t, 264.0) is True
    assert t['ref_entry'] == 265.7 and t['stop'] == 231.2
    assert moved == [('s1', 231.2)] and leg['backstop'] == 231.2
    a._after_mark(t, 264.0)
    assert moved == [('s1', 231.2)]                    # settled: never sent twice
    assert t['status'] == 'open'


def test_5_nov_2026_the_low_that_filled_the_old_backstop_does_not_stop_the_trade(monkeypatch):
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    leg = _live_leg(backstop=231.2)
    t = _live_trade(a, leg)
    a.minutes = [_m('09:19', 269.45, 271.85, 263, 265.7), _m('09:32', 240.55, 246, 232.05, 236.35)]
    a._after_mark(t, 236.35)
    assert t['status'] == 'open' and t['stop'] == 231.2


def test_a_refused_backstop_move_is_retried_then_alerted_once(monkeypatch):
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    leg = _live_leg()
    t = _live_trade(a, leg)
    calls = []
    monkeypatch.setattr(a, '_modify_backstop', lambda rid, trig: calls.append(trig) or {'success': False, 'error': 'no'})
    a.minutes = [_m('09:19', 269.45, 271.85, 263, 265.7)]
    for _ in range(algo._BACKSTOP_TRIES + 2):
        a._after_mark(t, 264.0)
    assert len(calls) == algo._BACKSTOP_TRIES and leg['backstop'] == 235.3 and len(_kept_alert(a)) == 1


def test_a_backstop_filled_at_the_broker_books_the_future_on_a_future_strategy(monkeypatch):
    monkeypatch.setattr(algo.base, '_append_history', lambda *x, **k: None)
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    leg = dict(_live_leg(), open=False, exit=235.25, pnl=-2275.0, entry_confirmed=True, exit_confirmed=True)
    t = _live_trade(a, leg)
    a._book_if_settled(t)
    assert t['status'] == 'closed' and t['index_exit'] == 23050.0 and t['spot_exit'] == 23000.0   # _FakeAlgo's future, spot


def test_an_account_the_broker_refused_is_not_booked_or_charged(monkeypatch):
    """2026-12-03 ST4 / ST6: Devanai's entry was refused on margin (qty 0, the quote kept as
    `entry`). Its history leg showed as a trade with no exit and cost ₹103 of brokerage."""
    rows = []
    monkeypatch.setattr(algo.base, '_append_history', lambda row, *x, **k: rows.append(row))
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    leg = dict(_live_leg(), open=False, exit=235.25, pnl=-2275.0, entry_confirmed=True, exit_confirmed=True)
    refused = {'name': 'Z2', 'instance': 2, 'lots': 0, 'qty': 0, 'entry': 270.1, 'open': False,
               'entry_record': 'e2', 'error': 'Insufficient funds'}
    t = _live_trade(a, leg)
    t['legs']['2'] = refused
    a._book_if_settled(t)
    (row,) = rows
    assert list(row['legs']) == ['1']
    assert row['charges'] == row['legs']['1']['charges']
    assert row['net'] == round(row['pnl'] - row['charges'], 2)


def test_a_trade_every_account_refused_books_nothing(monkeypatch):
    rows = []
    monkeypatch.setattr(algo.base, '_append_history', lambda row, *x, **k: rows.append(row))
    a = _FakeAlgo('u', algo.PROFILES[4], None)
    t = _live_trade(a, {'name': 'Z2', 'instance': 2, 'lots': 0, 'qty': 0, 'entry': 270.1,
                        'open': False, 'entry_record': 'e2'})
    t['status'] = 'closed'
    a._book_if_settled(t)
    assert rows == [] and t['booked']


def test_backtest_page_reads_the_touch_break_rows_after_they_left_algo():
    """/backtest's 🧲 group lists ST Touch Break's rows from MINE_TABS; those specs are in RETIRED since 2026-12-08,
    and reading them from SPECS made /backtest answer 500 (KeyError: 8)."""
    from trading_app.app.routes.pages import _mine_live_tabs
    rows = _mine_live_tabs()
    assert [r['n'] for r in rows] == [n for n, _k, _p in sim.MINE_TABS]
    assert rows and all(r['n'] in sim.RETIRED for r in rows)
