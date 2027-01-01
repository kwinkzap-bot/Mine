"""Simple Trader's eight rows (specs 168-175, 2026-12-31): the ticked Find Best Params rows, run live as one book that
holds at most 3 trades. No broker, no network."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from trading_app.algo.simple_trader import simple_trader_algo as algo
from trading_app.Backtest.simple_trader_full_engine import SimpleTraderFullEngine
from trading_app.service import live_vs_backtest as lvb
from trading_app.service import simple_trader_live_engine as sim
from trading_app.service import strategy_brokers as sbk

EIGHT = list(range(168, 176))
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 30, 10, 0, 2, tzinfo=IST)
DAY = '2026-12-30'


# ── the rows ────────────────────────────────────────────────────────────────

def test_the_rows_are_the_ticked_ones():
    s = {n: sim.SPECS[n] for n in EIGHT}
    assert [n for n, _k, _p in sim.PF_TABS['simple']] == EIGHT and list(sim.PORTFOLIOS)[0] == 'simple'
    assert all(sp.cls is SimpleTraderFullEngine and sp.side == 'both' and sp.portfolio == 'simple' and sp.max_trades == 5 for sp in s.values())
    assert [(sp.symbol, sp.bar, sp.tab.split('#')[1]) for sp in s.values()] == [
        ('BANKNIFTY', 3, '7'), ('BANKNIFTY', 5, '7'), ('BANKNIFTY', 5, '9'), ('NIFTY', 3, '1'), ('NIFTY', 3, '11'), ('NIFTY', 3, '5'),
        ('NIFTY', 3, '7'), ('SENSEX', 3, '5')]
    assert [(sp.sl_pct, sp.tsl_x, sp.tsl_y) for sp in s.values()] == [
        (12, 10, 5), (15, 25, 15), (15, 25, 15), (12, 10, 5), (12, 10, 5), (15, 25, 15), (12, 10, 5), (15, 25, 15)]
    assert [sim.touch_stop(sp) for sp in s.values()] == [n == 169 for n in EIGHT]
    assert (s[175].fixed['entry_end'], s[175].fixed['exit_cutoff']) == ('14:30', '15:00')
    assert all((sp.fixed['avg5'], sp.fixed['stop_after_win'], sp.fixed['max_prev_range'], sp.fixed['min_ema_atr']) == ('pe', True, 1.3, 1.75)
               for sp in s.values())
    assert {sim.broker_key(sp) for sp in s.values()} == {'SIMPLE'}          # the accounts the tab already had


def test_the_board_the_group_and_the_tab_carry_one_set():
    from trading_app.app.routes.pages import _pf_own_rows
    own = _pf_own_rows()['simple']
    assert own['max_open'] == 3 and [r['t']['n'] for r in own['rows']] == EIGHT and {r['kind'] for r in own['rows']} == {'stf'}
    assert all(r['t']['full'] and r['t']['direction'] == 'both' and r['t']['prem_be_pct'] == 0 for r in own['rows'])


# ── the decisions ───────────────────────────────────────────────────────────

def _bars(bar, days=40, seed=11):
    rng = np.random.default_rng(seed)
    rows, k = [], 0
    for d in pd.bdate_range('2025-03-03', periods=days):
        t0 = pd.Timestamp(d) + pd.Timedelta(hours=9, minutes=15)
        for j in range(int(375 / bar)):
            base = 22000 + 220 * np.sin(k / 23.0) + 90 * np.sin(k / 7.0) + 160 * np.sin(k / 400.0)
            o, c = base + rng.normal(0, 6), base + rng.normal(0, 6)
            rows.append((t0 + pd.Timedelta(minutes=bar * j), o, max(o, c) + abs(rng.normal(0, 4)), min(o, c) - abs(rng.normal(0, 4)), c, 1000))
            k += 1
    return pd.DataFrame(rows, columns=['date', 'open', 'high', 'low', 'close', 'volume']).set_index('date')


@pytest.mark.parametrize('n', (169, 171, 175))        # touch stop on 5 minutes · RSI + %R + CCI · early square-off
def test_live_takes_the_backtests_entries_both_ways(n):
    sp, bars = sim.SPECS[n], _bars(sim.SPECS[n].bar, days=20)
    s = dict(sp.params, rsi_level=52, rsi_cap=100, bb_mult=0.3, wr_level=-70, cci_level=-100, cpr_narrow=100, ema_period=20, spec=n,
             max_trades=5, entry_start='09:15', entry_end=sp.fixed['entry_end'], exit_cutoff=sp.fixed['exit_cutoff'], stop_touch=int(sim.touch_stop(sp)))
    trades, _ = sp.cls(bars.copy(), **sim.engine_kwargs(sp, s)).run()
    dates = sorted({str(t.date()) for t in bars.index})[-2:]
    want = [(t['type'], t['entry_time'][:16]) for t in trades if t['entry_time'][:10] in dates]
    got = []
    for d in dates:
        day = sim.new_day(d)
        for i in [i for i, t in enumerate(bars.index) if str(t.date()) == d]:
            end = bars.index[i] + pd.Timedelta(minutes=sp.bar)
            events = sim.on_bar(day, bars.iloc[:i + 1], s)
            events += [dict(e, event='exit', reason='Time Exit') for e in sim.time_exits(day, end.strftime('%H:%M'), s['exit_cutoff'])]
            for e in events:
                if e['event'] == 'entry':
                    got.append((e['trade']['type'], end.strftime('%Y-%m-%d %H:%M')))
                elif e['trade']['status'] == 'open':
                    e['trade'].update(status='closed', result=e['reason'], exit_time=end.strftime('%H:%M'))
    assert want and got == want


def test_a_touch_stop_found_after_the_candle_closed_does_not_cost_the_next_candle():
    sp, bars = sim.SPECS[169], _bars(5, days=20)
    s = dict(sp.params, bb_mult=0.3, cpr_narrow=100, ema_period=20, spec=169, max_trades=5, entry_start='09:15', entry_end='15:14',
             exit_cutoff='15:14', stop_touch=1)
    sig = sp.cls(bars.copy(), **sim.engine_kwargs(sp, s)).signals()['signal']
    i = next(i for i in range(len(bars) - 1, 0, -1) if sig[i] and 10 <= bars.index[i].hour < 15)
    start = bars.index[i].hour * 60 + bars.index[i].minute
    day = sim.new_day(str(bars.index[i].date()))
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'entry_bar_start': start - 60, 'stop_line': 22000.0}
    day['trades'].append(t)
    ts = (bars.index[i] - pd.Timedelta(minutes=1)).strftime('%Y-%m-%d %H:%M:00')         # the last minute of the candle before
    assert algo.tb.on_minute(day, {'ts': ts, 'high': 22010.0, 'low': 21990.0, 'close': 21995.0}, s, 5)
    t.update(status='closed', result='SuperTrend stop', exit_time=bars.index[i].strftime('%H:%M:02'))      # sold as this one opens
    assert [e['event'] for e in sim.on_bar(day, bars.iloc[:i + 1], s)] == ['entry']


def test_a_winning_trade_ends_the_day():
    sp = sim.SPECS[171]
    bars = _bars(3, days=30)
    s = dict(sp.params, rsi_level=52, rsi_cap=100, bb_mult=0.3, wr_level=-70, cci_level=-100, cpr_narrow=100, spec=171, max_trades=5,
             entry_start='09:15', entry_end='15:14', exit_cutoff='15:14')
    sig = sp.cls(bars.copy(), **sim.engine_kwargs(sp, s)).signals()['signal']
    i = next(i for i in range(len(bars) - 1, 0, -1) if sig[i] and 10 <= bars.index[i].hour < 15)

    def after(exit_price):
        day = sim.new_day(str(bars.index[i].date()))
        day['trades'].append({'n': 1, 'type': 'Long', 'status': 'closed', 'result': 'SuperTrend', 'exit_time': '09:40', 'entry_bar_start': 0,
                              'legs': {'paper': {'entry': 250.0, 'exit': exit_price, 'lots': 1, 'open': False}}})
        return [e['event'] for e in sim.on_bar(day, bars.iloc[:i + 1], s)]
    assert after(250.05) == [] and after(249.9) == ['entry'] and after(250.0) == ['entry']


def test_two_accounts_win_or_lose_together():
    leg = lambda a, b, q: {'entry': a, 'exit': b, 'qty': q, 'open': False}
    assert sim.won({'status': 'closed', 'legs': {'1': leg(250, 260, 65), '2': leg(251, 249, 65)}})
    assert not sim.won({'status': 'closed', 'legs': {'1': leg(250, 251, 65), '2': leg(251, 240, 65)}})
    assert not sim.won({'status': 'open', 'legs': {'1': leg(250, 260, 65)}})


# ── at most 3 open ──────────────────────────────────────────────────────────

class _Inst:
    def __init__(self, trades):
        self.state = {'day': {'date': DAY, 'trades': trades}}


@pytest.fixture
def tab(monkeypatch, tmp_path):
    """The tab's threads by spec, their state files in a scratch folder, no env file."""
    env, insts = {}, {}
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo, '_num', lambda u, name, default: type(default)(env.get(name, default)))
    monkeypatch.setattr(algo, 'get_instance', lambda u, p: insts.get(p.spec.n))
    monkeypatch.setattr(algo.SimpleProfile, 'state_file', lambda self: str(tmp_path / f'{self.spec.n}.json'))
    return env, insts


def _t(n=1, **k):
    return dict({'n': n, 'type': 'Long', 'status': 'open'}, **k)


def test_the_fourth_trade_finds_no_place_until_one_closes(tab):
    _env, insts = tab
    held = {n: _t() for n in (168, 171, 175)}
    for n, t in held.items():
        insts[n] = _Inst([t])
        assert algo.take_slot('u', sim.SPECS[n], t, DAY) and t['slot']
    late = _t()
    insts[172] = _Inst([late])
    assert not algo.take_slot('u', sim.SPECS[172], late, DAY) and 'slot' not in late
    assert algo.take_slot('u', sim.SPECS[168], held[168], DAY)                      # a retry keeps its own place
    held[171]['status'] = 'closed'
    assert algo.take_slot('u', sim.SPECS[172], late, DAY)


def test_a_leg_the_broker_would_not_sell_keeps_its_place(tab):
    _env, insts = tab
    for n in (168, 171, 175):
        insts[n] = _Inst([_t(slot=True, status='closed', legs={'1': {'open': True}})])
    assert not algo.take_slot('u', sim.SPECS[172], _t(), DAY)


def test_the_limit_is_a_setting_and_is_this_tabs_alone(tab):
    env, insts = tab
    insts[168] = _Inst([_t(slot=True)])
    env['ALGO_SIMPLE_MAX_OPEN'] = '1'
    assert not algo.take_slot('u', sim.SPECS[169], _t(), DAY)
    env['ALGO_SIMPLE_MAX_OPEN'] = '0'
    assert algo.take_slot('u', sim.SPECS[169], _t(), DAY)
    assert algo.max_open('u', sim.SPECS[78]) == 5 and algo.take_slot('u', sim.SPECS[78], _t(), DAY)


# ── the eight on 🏆 / ⭐ / 📈, and those tabs' limits (2027-01-01) ─────────────────────────────────────────────────────

@pytest.mark.parametrize('pf,limit,size', (('ar1', 5, 41), ('bs1', 6, 33), ('hr1', 4, 23)))
def test_the_other_tabs_open_with_the_eight_and_hold_their_own_limit_whatever_the_family(tab, pf, limit, size):
    _env, insts = tab
    ns = [n for n, _k, _p in sim.PF_TABS[pf]]
    assert len(ns) == size and [sim.SPECS[n].source for n in ns[:8]] == EIGHT
    for n in ns[:8]:
        c, o = sim.SPECS[n], sim.SPECS[sim.SPECS[n].source]
        assert sim.engine_kwargs(c, {}) == sim.engine_kwargs(o, {}) and c.params is not o.params
        assert (c.symbol, c.bar, c.premium, c.sl_pct, c.tsl_x, c.tsl_y, c.max_trades, c.entry_start, c.cls) == \
            (o.symbol, o.bar, o.premium, o.sl_pct, o.tsl_x, o.tsl_y, o.max_trades, o.entry_start, o.cls)
        assert (sim.family(c), c.tab) == ('Simple Trader', f'{o.symbol} - {o.tab}')
    kinds = {sim.SPECS[n].kind: n for n in ns}                     # one of every family it holds
    held = [*kinds.values(), *(n for n in ns if n not in kinds.values())]
    for n in held[:limit]:
        insts[n] = _Inst([_t()])
        assert algo.take_slot('u', sim.SPECS[n], insts[n].state['day']['trades'][0], DAY)
    late = held[limit]
    assert algo.settings('u', algo.PROFILES[late])['max_open'] == limit
    assert not algo.take_slot('u', sim.SPECS[late], _t(), DAY)
    assert algo.take_slot('u', sim.SPECS[168], _t(), DAY)          # another tab's trades do not count


@pytest.mark.parametrize('n', (78, 92, 95, 163))                   # Touch Break, 3 SuperTrend, ALL Indicators, Hull Suite
def test_over_the_limit_every_family_is_followed_on_paper_only(monkeypatch, tab, n):
    _env, insts = tab
    ns = [m for m, _k, _p in sim.PF_TABS[sim.set_of(sim.SPECS[n])] if m != n]
    for m in ns[:algo.max_open('u', sim.SPECS[n])]:
        insts[m] = _Inst([_t(slot=True)])
    monkeypatch.setattr(algo.base, 'mode', lambda u, p: 'live')
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[n])
    a.state = {'day': dict(sim.new_day(DAY), trades=[]), 'log': []}
    sent = []
    monkeypatch.setattr(a, '_enter_live', lambda t, s: sent.append(t) or {})
    monkeypatch.setattr(a, '_spot', lambda *x, **k: 25000.0)
    monkeypatch.setattr(a, '_entry_prices', lambda t: None)
    monkeypatch.setattr(a, '_pick_strike', lambda *x, **k: {'strike': 25000, 'premium': 250.0})
    monkeypatch.setattr(algo.StBbRsiAlgo, '_alert', lambda self, *x, **k: sent.append(x))
    t = _t(signal={}, signal_bar=f'{DAY} 09:57:00', entry_bar_start=600, level=25000.0, stop=24950.0, stop_line=24950.0)
    a.state['day']['trades'].append(t)
    a._enter(t, NOW, algo.settings('u', a.p))
    assert not sent and t['skipped'].startswith('not taken: ') and t['mode'] == 'paper' and 'slot' not in t


def test_copies_share_one_reading_and_it_is_their_own_answer():
    bars = _bars(3, days=20)
    sim._reads.clear()
    s = lambda n, **k: dict(sim.SPECS[n].params, spec=n, **k)
    one = sim._read(sim.SPECS[171], bars, s(171))
    assert all(sim._read(sim.SPECS[n], bars.copy(), s(n)) is one for n in (179, 187, 195))
    alone = sim._Read(sim.SPECS[179], bars, s(179))
    assert (one.ts, one.side, one.close, one.signal_info(True)) == (alone.ts, alone.side, alone.close, alone.signal_info(True))
    edited, other = bars.copy(), sim._read(sim.SPECS[179], bars, s(179) | {'rsi_level': 40})
    edited.iloc[-1, 3] += 0.05
    assert other is not one and sim._read(sim.SPECS[179], edited, s(179)) is not one       # another setting, another candle
    assert sim._read(sim.SPECS[179], bars.iloc[:-1], s(179)).ts < one.ts
    for i in range(40):
        sim._read(sim.SPECS[179], bars.iloc[:-1 - i], s(179))
    assert len(sim._reads) <= 32


def test_after_a_restart_the_state_files_are_counted_and_an_unreadable_one_buys_nothing(tab, tmp_path):
    import json
    for n in (168, 169, 170):
        (tmp_path / f'{n}.json').write_text(json.dumps({'day': {'date': DAY, 'trades': [_t(slot=True)]}}))
    assert not algo.take_slot('u', sim.SPECS[171], _t(), DAY)
    assert algo.take_slot('u', sim.SPECS[171], _t(), '2026-12-31')                  # yesterday's do not count
    (tmp_path / '168.json').write_text('{"day": {')
    assert not algo.take_slot('u', sim.SPECS[171], _t(), '2026-12-31')


def _live_algo(monkeypatch, tab, full):
    """Spec 172's thread with a live account assigned; `full` = the tab already holds 3."""
    env, insts = tab
    for n in (168, 169, 170) if full else ():
        insts[n] = _Inst([_t(slot=True)])
    monkeypatch.setattr(algo.base, 'mode', lambda u, p: 'live')
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[172])
    a.state = {'day': dict(sim.new_day(DAY), trades=[]), 'log': []}
    sent = {'live': [], 'alerts': [], 'history': []}
    monkeypatch.setattr(a, '_enter_live', lambda t, s: sent['live'].append(t) or {})
    monkeypatch.setattr(a, '_spot', lambda *x, **k: 25000.0)
    monkeypatch.setattr(a, '_pick_strike', lambda *x, **k: {'strike': 25000, 'premium': 250.0})
    monkeypatch.setattr(algo.StBbRsiAlgo, '_alert', lambda self, *x, **k: sent['alerts'].append(x))
    monkeypatch.setattr(a, '_save', lambda *x, **k: None, raising=False)
    return a, sent


def test_a_trade_over_the_limit_never_reaches_a_broker_and_leaves_no_trace_in_the_book(monkeypatch, tab):
    a, sent = _live_algo(monkeypatch, tab, full=True)
    t = _t(signal={'rsi': 74}, signal_bar=f'{DAY} 09:57:00', entry_bar_start=600)
    a.state['day']['trades'].append(t)
    a._enter(t, NOW, algo.settings('u', a.p))
    assert t['skipped'] == 'not taken: 3 trades of this tab are already open' and t['mode'] == 'paper' and 'slot' not in t
    assert not sent['live'] and not sent['alerts'] and set(t.get('legs') or {}) <= {'paper'}
    # it ends as the backtest's would, and is booked nowhere
    t.update(status='closed', legs={'paper': {'entry': 250.0, 'exit': 260.0, 'lots': 1, 'open': False}})
    monkeypatch.setattr(algo.StBbRsiAlgo, '_book_if_settled', lambda self, t: pytest.fail('booked'))
    a._book_if_settled(t)
    assert sim.won(t)                                                       # but the strategy is done for the day, as in the backtest
    seen = algo.view(a.state)['day']['trades'][0]
    assert (seen['status'], seen['legs'], seen['error']) == ('missed', {}, t['skipped']) and t['status'] == 'closed'


def test_with_a_place_free_the_order_goes_to_the_account(monkeypatch, tab):
    a, sent = _live_algo(monkeypatch, tab, full=False)
    t = _t(signal={'rsi': 74}, signal_bar=f'{DAY} 09:57:00', entry_bar_start=600)
    a.state['day']['trades'].append(t)
    a._enter(t, NOW, algo.settings('u', a.p))
    assert sent['live'] == [t] and t['mode'] == 'live' and t['slot'] and 'skipped' not in t


def test_todays_figures_leave_a_skipped_trade_out(monkeypatch, tmp_path):
    import json
    leg = {'paper': {'entry': 250.0, 'exit': 260.0, 'lots': 1, 'pnl': 650.0, 'open': False}}
    monkeypatch.setattr(algo.SimpleProfile, 'state_file', lambda self: str(tmp_path / 's.json'))
    today = datetime.now(IST).strftime('%Y-%m-%d')
    (tmp_path / 's.json').write_text(json.dumps({'day': {'date': today, 'trades': [_t(legs=leg, skipped='x'), _t(2, legs=leg)]}}))
    assert sbk._today(168)['paper']['trades'] == 1 and sbk._today(168)['paper']['pnl'] == 650.0


def test_compare_counts_it_as_not_taken_never_as_a_difference():
    a, b = {'live': {'n': 1}, 'backtest': {'n': 1}}, {'live': {'n': 2, 'skipped': True}, 'backtest': {'n': 2}}
    rows, note = lvb.over_limit([a, b])
    assert rows == [a] and note.startswith('1 trade not taken')
    assert lvb.over_limit([a]) == ([a], None)


# ── the history it reads ────────────────────────────────────────────────────

def test_it_reads_the_backtests_run_in(monkeypatch):
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[172])
    asked = []
    algo._SharedRunIn._prior.clear()
    algo.SharedHistory._cache.clear()

    class Feed:
        def historical_data(self, sym, start, end, *x, **k):
            asked.append((start, end))
            return [{'date': f'{end} 09:15:00', 'open': 1.0, 'high': 1.0, 'low': 1.0, 'close': 1.0, 'volume': 1}]
    a._history_rows(Feed(), NOW.date())
    a._history_rows(Feed(), NOW.date())
    first = min(x[0] for x in asked)
    assert first == (NOW.date() - timedelta(days=45)).isoformat()
    assert sum(x[0] == first for x in asked) == 1                           # the earlier days are fetched once a day
    algo.SimpleTraderAlgo('u', algo.PROFILES[180])._history_rows(Feed(), NOW.date())
    assert sum(x[0] == first for x in asked) == 1                           # ...for all four tabs
    algo._SharedRunIn._prior.clear()
    algo.SharedHistory._cache.clear()
