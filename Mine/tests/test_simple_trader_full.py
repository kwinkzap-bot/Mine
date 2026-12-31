"""🎓 Simple Trader in the ⛏️ Mine group: every option of strategies 1-7 in one engine
(Backtest/simple_trader_full_engine.py), ALL Indicators' request with `full` set."""
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from trading_app.Backtest import simple_trader_optimise as sto
from trading_app.Backtest.simple_trader_full_engine import SimpleTraderFullEngine
from trading_app.Backtest.st_all_indicators_engine import StAllIndicatorsEngine
from trading_app.Backtest.st_bb_rsi_engine import StBbRsiEngine


def _bars(days=60, seed=3, step=3, n=125, start='2025-01-01'):
    """A random walk whose drift changes every few bars, so both sides signal."""
    rng = np.random.default_rng(seed)
    rows, px = [], 20000.0
    for d in pd.bdate_range(start, periods=days):
        t = pd.Timestamp(f'{d.date()} 09:15')
        for k in range(n):
            drift = 0.0006 * np.sin((k + d.dayofyear * 11) / 9.0)
            o, px = px, px * (1 + drift + rng.normal(0, 0.0007))
            hi, lo = max(o, px) * (1 + abs(rng.normal(0, 2e-4))), min(o, px) * (1 - abs(rng.normal(0, 2e-4)))
            rows.append({'date': t + pd.Timedelta(minutes=step * k), 'open': o, 'high': hi, 'low': lo, 'close': px, 'volume': 0})
    return pd.DataFrame(rows)


@pytest.fixture(scope='module')
def bars():
    return _bars()


OFF = lambda *k: {f'use_{x}': False for x in k}
FULL = lambda **k: dict(full=True, **k)
KEY = lambda t: (t['entry_time'], t['exit_time'], t['type'], t['entry_price'], t['exit_price'], t['exit_reason'])


def _same(old, new, least=5):
    a, b = [KEY(t) for t in old.simulate()], [KEY(t) for t in new.simulate()]
    assert len(a) >= least, len(a)
    assert a == b


def test_a_request_without_full_builds_the_engine_the_live_algos_run(bars):
    assert type(sto._all_ind(bars, {})) is StAllIndicatorsEngine
    # the new names mean nothing without `full`
    e = sto._all_ind(bars, {'exit_on': 'rsi', 'pivots': 'demark', 'direction': 'short', 'htf': 'daily'})
    assert type(e) is StAllIndicatorsEngine and e.direction == 'long' and e.htf == 'off'
    assert not sto.uses_future('st_all_indicators', 'NIFTY', {'use_future': True})
    assert sto.warmup_days({'htf': 'monthly'}) == 45


def _each(legs):
    """A fake attach_option_legs that also answers `each_stop`: a call for every exit, in the trades' order."""
    def both(symbol, trades, *a, each_stop=None, **kw):
        if not each_stop:
            return legs(symbol, trades, *a, **kw)
        got = [legs(symbol, trades, *a, **kw, **dict(zip(('sl_pct', 'tsl_x', 'tsl_y', 'be_pct', 'lock_pct'), x))) for x in each_stop]
        at = [{p['entry_time']: p for p in priced} for priced, _ in got]
        return [[one.get(t['entry_time']) for t in trades] for one in at], got[-1][1]
    return both


LOOSE = dict(rsi_level=55, rsi_cap=95, cci_level=20, wr_level=-45, cpr_narrow=5, bb_mult=1)


@pytest.mark.parametrize('kw', [{}, {'stop_mode': 'touch'}, {'use_st': False}, {'use_rsi': False, 'use_wr': False}])
def test_full_with_nothing_set_is_all_indicators(bars, kw):
    _same(sto._all_ind(bars, dict(LOOSE, **kw)), sto._all_ind(bars, FULL(**LOOSE, **kw)))


@pytest.mark.parametrize('name,old,new', [
    ('1', lambda b: StBbRsiEngine(b, rsi_level=60, bb_mult=1.5, direction='both', use_wr=True, max_trades_per_day=5, htf='daily', require_green=True, bb_offset=1),
     dict(rsi_level=60, rsi_cap=100, bb_mult=1.5, direction='both', cpr_narrow=0, htf='daily', require_green=True, bb_offset=1, **OFF('cci', 'ema'))),
    ('1 on 1 hour, carried', lambda b: StBbRsiEngine(b, rsi_level=55, bb_mult=1, direction='both', max_trades_per_day=5, positional=True),
     dict(rsi_level=55, rsi_cap=100, bb_mult=1, direction='both', cpr_narrow=0, positional=True, **OFF('cci', 'ema', 'wr'))),
    ('2', lambda b: sto._ema_cci(b, dict(rsi_entry=42, cci_level=-50, wr_level=-60, cpr_narrow=5, bb_mult=1.5)),
     dict(direction='short', exit_on='rsi', rsi_exit=55, rsi_period=20, rsi_level=58, rsi_cap=100, cci_level=50, wr_level=-40, cpr_narrow=5, bb_mult=1.5)),
    ('3', lambda b: sto._pp_bb(b, dict(rsi_level=60, bb_mult=1.5)),
     dict(st_mult=2.3, rsi_level=60, rsi_cap=100, bb_period=15, bb_mult=1.5, cpr_narrow=0, entry_start='09:31', **OFF('wr', 'cci', 'ema'))),
    ('4', lambda b: sto._pp_bb_fut(b, dict(rsi_level=58, bb_mult=1.5)),
     dict(st_mult=1.8, rsi_period=20, rsi_level=58, rsi_cap=100, bb_mult=1.5, cpr_narrow=0, require_green=True, **OFF('wr', 'cci', 'ema'))),
    ('5', lambda b: sto._cci_wr_fut(b, dict(rsi_level=60, cci_level=80, wr_level=-30, bb_mult=1.5)),
     dict(rsi_level=60, rsi_cap=100, cci_level=80, wr_level=-30, bb_mult=1.5, cpr_narrow=0, **OFF('ema'))),
    ('6', lambda b: sto._cpr_sx(b, dict(rsi_level=60, bb_mult=1.5, cpr_wide=0.35)),
     dict(st_mult=1.5, rsi_level=60, rsi_cap=100, bb_mult=1.5, cpr_narrow=0.35, pivots='demark', **OFF('wr', 'cci', 'ema'))),
    ('7', lambda b: sto._cpr_wr_sx(b, dict(rsi_level=60, rsi_cap=80, wr_level=-30, bb_mult=1.5, cpr_narrow=0.5)),
     dict(st_mult=1.5, rsi_level=60, rsi_cap=80, wr_level=-30, bb_mult=1.5, cpr_narrow=0.5, **OFF('cci', 'ema'))),
])
def test_each_simple_trader_strategy_is_a_setting_of_it(bars, name, old, new):
    _same(old(bars), sto._all_ind(bars, FULL(**new)))


def test_the_short_side_is_the_mirror_of_the_long_one(bars):
    """Candles turned upside down: every long becomes the short of the same minutes."""
    top = 2 * float(bars['close'].mean())
    flip = bars.assign(open=top - bars['open'], high=top - bars['low'], low=top - bars['high'], close=top - bars['close'])
    kw = dict(LOOSE, cpr_narrow=0, exit_on='both', rsi_exit=50)
    a = sto._all_ind(bars, FULL(**kw, direction='long')).simulate()
    b = sto._all_ind(flip, FULL(**kw, direction='short')).simulate()
    assert len(a) > 5 and [(t['entry_time'], t['exit_time']) for t in a] == [(t['entry_time'], t['exit_time']) for t in b]
    assert {t['type'] for t in b} == {'Short'}


def test_exit_on_both_is_whichever_comes_first(bars):
    kw = dict(LOOSE, rsi_level=65, direction='both', max_trades_per_day=1, rsi_exit=60)
    run = lambda how: {t['entry_time']: t for t in sto._all_ind(bars, FULL(**kw, exit_on=how)).simulate()}
    st, rsi, both = run('st'), run('rsi'), run('both')
    assert st.keys() == rsi.keys() == both.keys() and len(st) > 5       # one a day: the exit moves no entry
    for k in both:
        assert both[k]['exit_time'] == min(st[k]['exit_time'], rsi[k]['exit_time'])
    assert 'RSI Exit' in {t['exit_reason'] for t in both.values()}
    assert not any('SuperTrend' in t['exit_reason'] for t in rsi.values())


def test_the_rsi_exit_works_with_supertrend_unticked(bars):
    out = sto._all_ind(bars, FULL(**LOOSE, use_st=False, exit_on='rsi', rsi_exit=52)).simulate()
    assert 'RSI Exit' in {t['exit_reason'] for t in out}


def test_the_rsi_level_set_on_a_built_engine_moves_the_short_side_too(bars):
    """Find Best Params writes a row's numbers on the engine; the PE line has to follow."""
    e = sto._all_ind(bars, FULL(**LOOSE, direction='short'))
    sto._apply_row(e, ['rsi_level'], {'rsi_level': 70}, {})
    _same(sto._all_ind(bars, FULL(**dict(LOOSE, rsi_level=70), direction='short')), e, least=1)


def test_a_day_after_a_muhurat_session_reads_the_last_regular_day():
    """Why strategy 2 alone can differ by a trade a year: its engine keeps the Diwali evening hour, the others drop it."""
    b = _bars(days=30)
    eve = _bars(days=1, n=20, start='2025-02-15').assign(date=lambda d: d['date'] + pd.Timedelta(hours=9))
    kw = dict(LOOSE, direction='both')
    with_eve = pd.concat([b, eve]).sort_values('date').reset_index(drop=True)
    _same(sto._all_ind(b, FULL(**kw)), sto._all_ind(with_eve, FULL(**kw)))


def test_each_board_row_is_the_backtest_of_its_settings(bars, monkeypatch):
    monkeypatch.setattr(sto, 'MIN_TRADES', 3)
    monkeypatch.setattr(sto, 'TF_SHORTLIST', 1)
    monkeypatch.setitem(sto.SPECS, 'st_all_indicators', (sto._all_ind, lambda d: [
        ('rsi_level', (55, 60)), ('st_period', (10,)), ('st_mult', (1.5, 2.0)), ('bb_period', (20,)), ('bb_mult', (1.0,)),
        ('wr_level', (-45,)), ('cci_level', (20,))], False))
    page = FULL(**LOOSE, interval='3minute', direction='both', exit_on='both', rsi_exit=50, pivots='demark')
    frames = {'3minute': bars, '5minute': _bars(step=5, n=75, seed=4)}
    boards = sto.optimise_timeframes('st_all_indicators', frames.get, page, from_date='2025-01-01')
    assert list(boards) == ['3minute', '5minute']
    checked = 0
    for tf in frames:
        board = boards[tf]
        assert 'rsi_exit' in board['swept'] and board['results']
        sto.stamp_full(board, page)
        for r in board['results'][:12]:
            assert r['full'] and r['direction'] == 'both' and r['pivots'] == 'demark'
            # what USE puts on the page: the swept numbers, the gates, and the fixed boxes
            sent = {**page, **{k: r[k] for k in board['swept'] if k in r}, **{k: r[k] for k in r if k.startswith('use_')}}
            t = [x for x in sto._all_ind(frames[tf], sent).simulate() if x['entry_time'][:10] >= '2025-01-01']
            assert len(t) == r['total_trades'] and sum(x['pnl'] for x in t) == pytest.approx(r['total_pnl'], abs=0.02)
            checked += 1
    assert checked > 5


def test_without_full_the_search_has_the_boards_it_had(bars, monkeypatch):
    monkeypatch.setitem(sto.SPECS, 'st_all_indicators', (sto._all_ind, lambda d: [('rsi_level', (55,))], False))
    boards = sto.optimise_timeframes('st_all_indicators', lambda tf: None, {'exit_on': 'rsi'})
    assert list(boards) == ['minute', '2minute', '3minute', '5minute', '15minute']


# ── The route ─────────────────────────────────────────────────────────────────

@pytest.fixture
def post(monkeypatch):
    """The route's function on a bare Flask app, with stored candles stood in for. No broker, no scheduler."""
    from trading_app.app.routes import api
    from trading_app.service import cpr_option_service as cos
    seen = {}

    def read(f, on_future=False, warmup_days=45):
        seen.update(on_future=on_future, warmup=warmup_days)
        df = _bars(days=40)
        return SimpleNamespace(minutes=df.set_index('date'), df=df, n_junk=0, n_bars=len(df), source='test')
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(api, '_sbr_read', read)
    monkeypatch.setattr(cos, 'is_index', lambda s: s in ('NIFTY', 'SENSEX'))
    fn = api.run_st_all_indicators_backtest_api
    while hasattr(fn, '__wrapped__'):
        fn = fn.__wrapped__
    fn = api._sbr_route('t')(fn)
    app = Flask(__name__)

    def go(**body):
        body = dict(dict(symbol='NIFTY', start_date='2025-01-01', end_date='2025-02-20', interval='3minute',
                         price_options=False, **LOOSE), **body)
        with app.test_request_context(json=body):
            r = fn()
        status = r[1] if isinstance(r, tuple) else 200
        return status, json.loads((r[0] if isinstance(r, tuple) else r).get_data()), seen
    return go


def test_the_route_runs_the_full_engine_only_when_asked(post):
    st, plain, seen = post(direction='short', exit_on='rsi')
    assert st == 200 and {t['type'] for t in plain['trades']} == {'Long'} and seen['warmup'] == 45
    st, out, seen = post(full=True, direction='short', exit_on='rsi', rsi_exit=55, use_future=True, htf='weekly')
    assert st == 200 and seen == dict(on_future=True, warmup=150)
    p = out['ran']['params']
    assert p['full'] and p['direction'] == 'short' and p['exit_on'] == 'rsi' and p['use_future']
    assert {t['type'] for t in out['trades']} <= {'Short'}
    assert not post(full=True, symbol='SENSEX', use_future=True)[2]['on_future']         # NIFTY only


def test_only_3_and_5_minutes(post):
    assert [post(full=True, interval=tf)[0] for tf in ('3minute', '5minute')] == [200, 200]
    assert [post(full=True, interval=tf)[0] for tf in ('minute', '2minute', '15minute', '60minute', 'day')] == [400] * 5
    assert post(interval='15minute')[0] == 200 and post(interval='60minute')[0] == 400        # ALL Indicators, as before


def test_a_pe_is_taken_only_under_the_5_day_average(bars):
    closes = bars.groupby(bars['date'].dt.strftime('%Y-%m-%d'))['close'].last()
    line = closes.rolling(5).mean().shift(1)
    run = lambda **k: sto._all_ind(bars, FULL(direction='both', **LOOSE, **k))
    at = {str(t): c for t, c in zip(bars['date'], bars['close'])}
    sides = {}
    for avg5 in ('off', 'pe', 'both'):
        e = run(avg5=avg5)
        sig, ts, c = e.signals()['signal'], [str(t) for t in e._base()['ts']], e._base()['c']
        sides[avg5] = {(ts[i], sig[i]) for i in np.flatnonzero(sig)}
        assert all(at[ts[i][:19]] == c[i] for i in np.flatnonzero(sig)[:5])
    ok = lambda s, both: (at[s[0][:19]] < line[s[0][:10]]) if s[1] == -1 else (not both or at[s[0][:19]] > line[s[0][:10]])
    assert sides['pe'] == {s for s in sides['off'] if ok(s, False)} and len(sides['pe']) < len(sides['off'])
    assert sides['both'] == {s for s in sides['off'] if ok(s, True)} and len(sides['both']) < len(sides['pe'])


def test_the_profit_lock_is_read_only_with_full():
    d = {'prem_be_pct': 8, 'prem_lock_pct': 1}
    assert sto.lock_of(d) == (0.0, 0.0) and sto.lock_of(dict(d, full=True)) == (8.0, 1.0)
    assert sto.lock_of({'full': True, 'prem_lock_pct': 3}) == (0.0, 0.0)
    assert sto.lock_of({'full': True, 'prem_be_pct': 5, 'prem_lock_pct': 9}) == (5.0, 5.0)     # never over its trigger


def test_the_run_and_the_board_price_with_the_same_lock(bars, monkeypatch):
    """A board row's premium exit is a fitted one, the star row's is the page's, and BACKTEST of either prices the same."""
    from trading_app.app.routes import api
    from trading_app.Backtest import st_bb_rsi_engine as sb
    seen = []

    def legs(symbol, trades, premium=250.0, bar=5, progress=None, **kw):
        ex = tuple(float(kw.get(k) or 0) for k in ('sl_pct', 'tsl_x', 'tsl_y', 'be_pct', 'lock_pct'))
        seen.append(ex)
        up = 1.0 + ex[3] / 10
        return [dict(t, pnl=(p := (5.0 * up if n % 2 else -ex[0] / 4)), result='WIN' if p > 0 else 'LOSS', option_entry=250.0)
                for n, t in enumerate(trades)], {'lot': 65, 'unpriced': 0}
    monkeypatch.setattr(sto, 'attach_option_legs', _each(legs))
    monkeypatch.setattr(sb, 'attach_option_legs', legs)
    d = FULL(direction='both', avg5='pe', sl_pct=15, tsl_x=15, tsl_y=10, prem_be_pct=8, prem_lock_pct=1, lots=1, lot_value=65, **LOOSE)
    e = sto._all_ind(bars, d)
    row = dict(sb.summarise(e.simulate()), st_period=7)
    res = {'results': [row], 'current': dict(row, st_period=10), 'swept': ['st_period'], 'recent_from': ''}
    sto.verify_on_option('st_all_indicators', res, bars, d, 'NIFTY', '3minute', None, False, '2025-01-01')
    top, star = res['results'][0], res['current']
    assert res['rank_by'] == 'score' and res['swept'][-5:] == ['sl_pct', 'tsl_x', 'tsl_y', 'prem_be_pct', 'prem_lock_pct']
    assert tuple(top[k] for k in res['swept'][-5:]) in sto.FULL_STOPS
    assert tuple(star[k] for k in res['swept'][-5:]) == (15, 15, 10, 8, 1)
    assert top['score'] == sb.score_of(top['net_rs'], top['max_dd_rs'], top['win_rate']) and top['worst_rs'] < 0
    seen.clear()
    f = SimpleNamespace(symbol='NIFTY', premium=250, sl_pct=15, tsl_x=15, tsl_y=10)
    api._sbr_price_with_reentries(f, e, SimpleNamespace(minutes=None), 3, lock=sto.lock_of(d))(e.simulate(), None, None)
    assert set(seen) == {(15.0, 15.0, 10.0, 8.0, 1.0)}
    seen.clear()
    api._sbr_price_with_reentries(f, e, SimpleNamespace(minutes=None), 3)(e.simulate(), None, None)
    assert set(seen) == {(15.0, 15.0, 10.0, 0.0, 0.0)}          # every other strategy: no lock


def test_a_full_board_keeps_rows_that_miss_the_win_rate_best_first():
    row = lambda win, net, n=200, recent=10, dd=100: dict(win_rate=win, total_pnl=net, total_trades=n, recent_pnl=recent, max_drawdown=dd)
    good, low, thin, stale = row(55, 300), row(45, 900), row(60, 999, n=40), row(60, 950, recent=-5)
    assert sto._fill_rows([thin, low, stale, good], 150) == [good, low, thin, stale]
    assert sto.FULL_ROWS == 15


def test_rows_share_the_price_of_a_trade_they_both_have():
    asked, every = [], ((12, 0), (10, 0))

    def legs(batch, prog=None):
        asked.append([t['entry_time'] for t in batch])
        return [[dict(t, pnl=x[0]) if t['entry_time'] != 'x' else None for t in batch] for x in every], {'lot': 65, 'unpriced': 1, 'index_trades': 9}
    t = lambda e, **k: dict(entry_time=e, exit_time='z', exit_reason='r', type='Long', entry_price=1.0, exit_price=2.0, **k)
    seen = {}
    price = lambda x: sto._shared_legs(legs, seen, x, every)
    p, info = price((12, 0))([t('a'), t('x')])
    assert [q['entry_time'] for q in p] == ['a'] and info == {'lot': 65, 'unpriced': 1}
    p[0]['pnl'] = 99                                                    # a row booking its trades must not touch another's
    p, info = price((12, 0))([t('a'), t('x'), t('b')])
    assert asked[-1] == ['b'] and [q['pnl'] for q in p] == [12, 12] and info['unpriced'] == 1
    assert price((10, 0))([t('a')])[0][0]['pnl'] == 10 and len(asked) == 2      # another premium exit was read with the first
    price((12, 0))([dict(t('a'), exit_time='y')])                               # another way out was not
    assert asked[-1] == ['a'] and len(asked) == 3


def test_only_the_three_indexes(post):
    assert [post(full=True, symbol=s)[0] for s in ('NIFTY', 'SENSEX', 'FINNIFTY', 'SBIN')] == [200, 200, 400, 400]


def test_a_sensex_search_starts_where_its_options_can_be_priced(monkeypatch):
    import threading
    from trading_app.app.routes import api
    from trading_app.service import cpr_option_service as cos
    asked = []
    monkeypatch.setattr(cos, 'is_index', lambda s: True)
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda: object())
    monkeypatch.setattr(api, '_sp_instrument_token', lambda p, s: 1)
    monkeypatch.setattr(api, '_sbr_load_minutes', lambda p, t, s, start, end, warmup_days=45: (asked.append((s, start)), (None, None))[1])
    monkeypatch.setattr(threading, 'Thread', lambda target, **k: SimpleNamespace(start=target))
    app = Flask(__name__)

    def go(symbol, **body):
        with app.test_request_context(json={}):
            r = api._run_simple_trader_optimise('st_all_indicators', dict(symbol=symbol, start_date='2020-01-01', end_date='2026-12-30', **body))
        return r[1] if isinstance(r, tuple) else 200
    assert go('SENSEX', full=True) == go('NIFTY', full=True) == go('SENSEX', full=True, price_options=False) == go('SENSEX') == 200
    assert asked == [('SENSEX', '2024-05-27'), ('NIFTY', '2020-01-01'), ('SENSEX', '2020-01-01'), ('SENSEX', '2020-01-01')]
    assert go('FINNIFTY', full=True) == go('SBIN', full=True) == 400 and len(asked) == 4


# ── The rules that skip weaker trades (2026-12-31) ────────────────────────────

def _kept_by(engine, trades):
    """Of `trades`, those whose signal candle the engine's two entry rules let through."""
    ts = [str(t) for t in engine._base()['ts']]
    far, prev, out = engine._from_ema(), engine._prev_range(), []
    for t in trades:
        k = ts.index(t['entry_time']) - 1
        side = 1 if t['type'] == 'Long' else -1
        if side * far[k] > 1.5 and not prev[k] > 1.1:
            out.append(t['entry_time'])
    return out


def test_near_the_average_and_after_a_wide_day_nothing_is_taken(bars):
    run = lambda **k: sto._all_ind(bars, FULL(direction='both', **LOOSE, **k))
    all_, few = run(), run(min_ema_atr=1.5, max_prev_range=1.1)
    ts = [str(t) for t in few._base()['ts']]
    got = few.simulate()
    assert 5 < len(got) < len(all_.simulate())
    assert _kept_by(few, got) == [t['entry_time'] for t in got]                  # each one passes both rules
    day = pd.Series([t[:10] for t in ts])
    r = (pd.Series(few._base()['h']).groupby(day).max() - pd.Series(few._base()['l']).groupby(day).min()).tolist()
    at = [i for i, t in enumerate(ts) if t[:10] == sorted(set(day))[20]][0]       # the 21st session, by hand
    assert few._prev_range()[at] == pytest.approx(r[19] / (sum(r[10:20]) / 10))
    assert np.isnan(few._prev_range()[0])


def test_the_day_ends_with_its_first_winner():
    from trading_app.Backtest.st_ema_rsi_cci_engine import price_with_reentries
    t = lambda hm, pnl, **k: dict(entry_time=f'2026-01-02 {hm}:00', exit_time=f'2026-01-02 {hm}:30', pnl=pnl, exit_reason='ST', **k)
    legs = lambda batch, prog=None: ([dict(x) for x in batch], {})
    run = lambda stop, *tt: [x['entry_time'][11:16] for x in price_with_reentries(
        SimpleNamespace(max_trades_per_day=5, stop_after_win=stop), list(tt), legs)[0]]
    day = (t('10:00', -5), t('11:00', 7), t('12:00', 9))
    assert run(False, *day) == ['10:00', '11:00', '12:00'] and run(True, *day) == ['10:00', '11:00']
    # a trade set aside for an RBI day is not a winner, and stays on the list after one
    assert run(True, t('10:00', 5, event_blackout='RBI'), t('11:00', -7)) == ['10:00', '11:00']
    assert run(True, t('11:00', 5), t('10:00', -7, event_blackout='RBI')) == ['10:00', '11:00']


def test_without_options_the_index_trade_ends_the_day(post):
    base = post(full=True, max_trades_per_day=5)[1]['trades']
    got = post(full=True, max_trades_per_day=5, stop_after_win=True)[1]
    want, won = [], set()
    for t in base:
        if t['entry_time'][:10] not in won:
            want.append(t['entry_time'])
            if t['pnl'] > 0:
                won.add(t['entry_time'][:10])
    assert [t['entry_time'] for t in got['trades']] == want and len(want) < len(base)
    assert got['ran']['params']['stop_after_win'] is True and got['ran']['params']['max_prev_range'] == 0


def test_the_search_leaves_the_skip_rules_to_the_pricing(bars, monkeypatch):
    """Priced on options, rows are picked without them; on the index alone the search itself uses them."""
    built = []
    monkeypatch.setitem(sto.SPECS, 'st_all_indicators', (lambda df, d: built.append(d) or sto._all_ind(df, d),
                                                         lambda d: [
        ('st_period', (10,)), ('st_mult', (2.0,)), ('bb_period', (20,)), ('bb_mult', (1.0,)), ('rsi_level', (55,)),
        ('wr_level', (-45,)), ('cci_level', (20,))], False))
    monkeypatch.setattr(sto, '_simulate_one', lambda *a: [])
    page = FULL(**LOOSE, stop_after_win=True, max_prev_range=1.3, min_ema_atr=1.75)
    sto.optimise_timeframes('st_all_indicators', lambda tf: bars, page)
    assert built and not any(k in d for d in built for k in sto.SKIP_RULES)
    built.clear()
    sto.optimise_timeframes('st_all_indicators', lambda tf: bars, dict(page, price_options=False))
    assert built and all(d['stop_after_win'] and d['min_ema_atr'] == 1.75 for d in built)
    board = {'results': [{'st_period': 7}]}
    sto.stamp_full(board, page)                                   # USE brings them back
    assert [board['results'][0][k] for k in sto.SKIP_RULES] == [True, 1.3, 1.75]


def test_a_board_shows_a_book_once(bars, monkeypatch):
    legs = lambda symbol, trades, *a, **k: ([dict(t, pnl=4.0 if n % 2 else -3.0, result='WIN' if n % 2 else 'LOSS',
                                                  option_entry=250.0) for n, t in enumerate(trades)], {'lot': 65, 'unpriced': 0})
    monkeypatch.setattr(sto, 'attach_option_legs', _each(legs))
    d = FULL(direction='both', lots=1, lot_value=65, **LOOSE)
    index = sto._all_ind(bars, d)
    from trading_app.Backtest import st_bb_rsi_engine as sb
    row = sb.summarise(index.simulate())
    res = {'results': [dict(row, st_period=n) for n in (5, 6, 7, 8, 9)], 'swept': ['st_period'], 'recent_from': ''}
    sto.verify_on_option('st_all_indicators', res, bars, d, 'NIFTY', '3minute', None, False, '2025-01-01', shortlist=3)
    books = [repr(r['book']) for r in res['results']]
    assert len(books) == len(set(books)) and 0 < len(books) <= 3


# ── Slippage, and which rows are priced (2026-12-31) ──────────────────────────

def test_score_reads_the_trades_after_slippage():
    from trading_app.Backtest.st_bb_rsi_engine import score_of
    book = [dict(pnl_rupees=v) for v in (1000, 200, -500, None, 900)]
    got = sto.after_slippage(book, 300)
    assert got == dict(slip_net=400, slip_dd=900, slip_win=50.0, score=score_of(400, 900, 50.0))
    assert sto.after_slippage([], 300)['slip_net'] == 0
    assert sto.slippage_of({'slippage': 300}) == 0 and sto.slippage_of({'slippage': 300, 'full': True}) == 300
    # ₹403 on a lot of 65 is 6.2 premium points, about 12.4 of the index
    assert sto._index_cost(FULL(slippage=300, lots=1, lot_value=65)) == pytest.approx(403 / 65 / 0.5)


def test_the_rows_priced_are_not_near_copies():
    row = lambda n, pnl, dd, rsi, bb=3.0: dict(total_trades=n, total_pnl=pnl, max_drawdown=dd, rsi_level=rsi, bb_mult=bb, st_mult=2.0, gates='ST+BB')
    many_small, few_big = row(2000, 9000.0, 300.0, 60), row(200, 4000.0, 400.0, 78)
    copy, same_kind = row(1995, 9010.0, 310.0, 66), row(900, 5000.0, 350.0, 60)
    rare, loser = row(20, 3000.0, 50.0, 72), row(400, -10.0, 900.0, 72)
    got = sto._varied([many_small, few_big, copy, same_kind, rare, loser], 12.0, 7, 10)
    assert many_small in got and few_big in got                       # each leads one of the readings
    assert len(got) == 2 and rare not in got and loser not in got


def test_kept_signals_follow_the_settings(bars):
    e = sto._all_ind(bars, FULL(**LOOSE))
    a = e.signals()
    assert e.signals() is a
    e.rsi_level = 70.0
    fresh = sto._all_ind(bars, FULL(**dict(LOOSE, rsi_level=70)))
    assert (e.signals()['signal'] == fresh.signals()['signal']).all() and (e.signals()['signal'] != a['signal']).any()
