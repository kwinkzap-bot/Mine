"""🎓 Simple Trader's Find Best Params made fast (2026-12-31): each shortcut must give the long way's answer, to the last digit."""
import random

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import simple_trader_optimise as sto, st_bb_rsi_engine as sb
from trading_app.Backtest.simple_trader_full_engine import SimpleTraderFullEngine
from trading_app.Backtest.st_bb_rsi_engine import StBbRsiEngine
from trading_app.Backtest.st_ema_rsi_cci_engine import price_with_reentries
from trading_app.Backtest.st_touch_break_optimise import book_entry
from trading_app.Backtest.st_rsi_pp_bb_engine import StRsiPpBbEngine
from trading_app.service import cpr_option_service as cos, simple_trader_search as sts


def candles(days, minutes=3, seed=5, start='2031-01-01'):
    rng, rows, px = np.random.default_rng(seed), [], 25000.0
    for day in pd.bdate_range(start, periods=days):
        px += rng.normal(0, 60)
        for t in pd.date_range(day + pd.Timedelta(hours=9, minutes=15), day + pd.Timedelta(hours=15, minutes=29), freq=f'{minutes}min'):
            o = px
            px += rng.normal(0, 9) + 6 * np.sin(len(rows) / 40)
            rows.append((t, o, max(o, px) + abs(rng.normal(0, 4)), min(o, px) - abs(rng.normal(0, 4)), px, 0))
    return pd.DataFrame(rows, columns=['date', 'open', 'high', 'low', 'close', 'volume'])


BARS = candles(60)
MINUTES = BARS.set_index('date')


def the_parents_signals(e, **over):
    """The rule written out, as it stood before the gates were kept one by one."""
    sg, b = StBbRsiEngine.signals(e, **over), e._base()
    cci_v, ema_v, c = e._cci_line(), e._ema_line(), b['c']
    cap = e.rsi_cap if e.use_rsi and e.rsi_cap < 100 else np.inf
    up, dn = sg['rsi'] < cap, sg['rsi'] > 100.0 - cap
    if e.use_cpr_narrow:
        up, dn = up & (b['cpr_width'] < e.cpr_narrow), dn & (b['cpr_width'] < e.cpr_narrow)
    if e.use_cci:
        up, dn = up & (cci_v > e.cci_level), dn & (cci_v < -e.cci_level)
    if e.use_ema:
        up, dn = up & (c > ema_v), dn & (c < ema_v)
    if e.avg5 != 'off':
        dn = dn & (c < e._avg5_line())
        up = up & (c > e._avg5_line()) if e.avg5 == 'both' else up
    if e.min_ema_atr:
        up, dn = up & (e._from_ema() > e.min_ema_atr), dn & (e._from_ema() < -e.min_ema_atr)
    if e.max_prev_range:
        calm = ~(e._prev_range() > e.max_prev_range)
        up, dn = up & calm, dn & calm
    return np.where((sg['signal'] == 1) & up, 1, np.where((sg['signal'] == -1) & dn, -1, 0))


def settings(rng):
    pick = rng.choice
    return dict(st_period=pick((7, 14)), st_mult=pick((1.5, 3.0)), rsi_level=pick((50, 55, 60)), rsi_cap=pick((80, 100)), bb_period=pick((15, 20)),
                bb_mult=pick((0.5, 1.0, 2.0)), wr_level=pick((-20, -45)), cci_level=pick((0, 80)), cpr_narrow=pick((0.2, 2.0)),
                direction=pick(('long', 'short', 'both')), avg5=pick(('off', 'pe', 'both')), min_ema_atr=pick((0, 0.3)), max_prev_range=pick((0, 1.2)),
                pivots=pick(('traditional', 'demark')), require_green=pick((True, False)), htf=pick(('off', 'off', '15min')), exit_on=pick(('st', 'rsi')),
                stop_mode=pick(('close', 'touch')), **{'use_' + g: rng.random() < 0.6 for g in ('st', 'rsi', 'bb', 'wr', 'cci', 'ema', 'pivot', 'cpr_narrow')})


@pytest.mark.filterwarnings('ignore')
def test_signals_and_the_next_trade_are_the_parents_own():
    rng, fired = random.Random(3), 0
    for _ in range(60):
        kw = settings(rng)
        if not any(kw['use_' + g] for g in ('st', 'rsi', 'bb', 'wr', 'pivot')):
            continue
        e = SimpleTraderFullEngine(BARS, **kw)
        for over in ({}, dict(rsi_level=57.0, bb_mult=1.5, st_period=10)):
            got = e.signals(**over)['signal']
            assert (got == the_parents_signals(e, **over)).all(), kw
            fired += int((got != 0).sum())
        for t in e.simulate()[:6]:
            day, at = t['entry_time'][:10], t['entry_time']
            assert e.trade_after(day, at, 1) == StRsiPpBbEngine.trade_after(e, day, at, 1), kw
    assert fired > 500


def test_all_exits_of_a_leg_from_one_reading(monkeypatch):
    rng = np.random.default_rng(1)

    def bars(con, day):
        px = 250 + np.cumsum(rng_of(con, day).normal(0, 4, 375))
        return [dict(time=f'{9 + (15 + i) // 60:02d}:{(15 + i) % 60:02d}', open=float(p), high=float(p + 3), low=float(p - 3), close=float(p + 1)) for i, p in enumerate(px)]
    rng_of = lambda con, day: np.random.default_rng([con['strike'], day.toordinal(), con['option_type'] == 'CE'])
    monkeypatch.setattr(cos, '_option_minutes_fetcher', lambda s: bars)
    monkeypatch.setattr(cos, '_live_expiry', lambda *a: None)
    monkeypatch.setattr(sb, '_listed_expiries', lambda *a: [])
    e = SimpleTraderFullEngine(BARS, direction='both', use_cci=False, use_ema=False, use_cpr_narrow=False, rsi_level=55, wr_level=-45, bb_mult=1, stop_mode='touch', minutes=None)
    trades, days = e.simulate()[:25], sorted(set(MINUTES.index.date))
    stops = ((12.0, 10.0, 5.0, 0.0, 0.0), (8.0, 10.0, 5.0, 8.0, 1.0), (0.0, 0.0, 0.0, 0.0, 0.0), (15.0, 25.0, 15.0, 0.0, 0.0))
    each, info = sb.attach_option_legs('NIFTY', trades, 250.0, 3, calendar=days, index_minutes=MINUTES, each_stop=stops)
    assert len(trades) == 25 and info['not_cached'] == []
    for got, (sl, tx, ty, be, at) in zip(each, stops):
        alone, _ = sb.attach_option_legs('NIFTY', trades, 250.0, 3, calendar=days, index_minutes=MINUTES, sl_pct=sl, tsl_x=tx, tsl_y=ty, be_pct=be, lock_pct=at)
        assert [t for t in got if t] == alone and alone
    assert len({repr(x) for x in each}) == len(stops)


PAGE = dict(full=True, interval='3minute', symbol='NIFTY', lots=1, lot_value=65, premium=250, direction='both', cpr_narrow=2.0, rsi_level=55, slippage=300)


def fake_prices(symbol, trades, premium, mpb, prog=None, each_stop=None, **kw):
    fake_prices.asked += len(trades)
    out = [[None if hash(t['entry_time'][8:10]) % 9 == 0 else dict(t, index_pnl=t['pnl'], pnl=round(t['pnl'] / 2 - stop[0] / 5 - stop[3], 2), entry_premium=250.0, exit_premium=250.0,
                                                                  strike=25000, option_type='CE', expiry='2031-01-30') for t in trades] for stop in each_stop]
    return out, {'lot': 65, 'not_cached': []}


@pytest.mark.parametrize('priced, later', ((True, None), (False, None), (True, '2031-03-03')))
def test_a_search_in_its_own_process_is_the_one_done_here(monkeypatch, priced, later):
    monkeypatch.setattr(sto, 'FULL_GRID', [('st_period', (7,)), ('st_mult', (2.0,)), ('bb_period', (20,)), ('bb_mult', (1.0, 2.0)), ('rsi_level', (55,)), ('wr_level', (-40,)), ('cci_level', (0,))])
    monkeypatch.setattr(sto, 'attach_option_legs', fake_prices)
    monkeypatch.setattr(sts, 'logger', type('L', (), {'warning': staticmethod(lambda *a: pytest.fail(str(a)))}))
    # The process reads the real grid: this one is written into the request's own copy of the script's module instead.
    small = 'import sys; sys.argv = sys.argv[1:]\n' + open(sts.SCRIPT).read().replace('def main(', f'sto.FULL_GRID = {sto.FULL_GRID!r}\n\n\ndef main(').replace(
        "os.path.dirname(os.path.abspath(__file__))", repr(sts.os.path.dirname(sts.SCRIPT)))
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        path = sts.os.path.join(d, 's.py')
        with open(path, 'w') as f:
            f.write(small.replace('import sys; sys.argv = sys.argv[1:]\n', ''))
        monkeypatch.setattr(sts, 'SCRIPT', path)
        frames = {'3minute': BARS, '5minute': candles(60, 5)}
        days, data, said = sorted(set(MINUTES.index.date)), dict(PAGE, price_options=priced, **({'later_from': later} if later else {})), []
        fake_prices.asked = 0
        apart = sts.boards('st_all_indicators', 'NIFTY', data, MINUTES, days, '2031-01-01', frames.get, False, lambda d, t, **k: said.append((d, t, k)))
        asked = fake_prices.asked
    seen = {tf: df[df['date'] < later].reset_index(drop=True) if later else df for tf, df in frames.items()}
    here = sto.optimise_timeframes('st_all_indicators', seen.get, data, from_date='2031-01-01')
    if priced:
        sto.verify_timeframes('st_all_indicators', here, seen.get, data, 'NIFTY', days, '2031-01-01', minutes=MINUTES)
    if later:
        made = 0
        for tf, board in here.items():
            assert board['results'] and max(e[0] for r in board['results'] for e in r['book']) < later
            for r in board['results']:          # its later trades are its BACKTEST on every candle, from that day on
                row = {k: v for k, v in r.items() if k in board['swept'] or k.startswith('use_')}
                eng = sto._all_ind(frames[tf], dict(data, interval=tf, positional=False, _minutes=MINUTES, **row))
                stops = (tuple(r[k] for k in sto._STOP_KEYS),)
                priced_, info = price_with_reentries(eng, [t for t in eng.simulate() if t['entry_time'][:10] >= later],
                                                     lambda b, prog: (lambda got: ([dict(t) for t in got[0][0] if t], dict(got[1], unpriced=sum(t is None for t in got[0][0]))))(
                                                         fake_prices('NIFTY', b, 250.0, int(tf[0]), each_stop=stops)))
                sto.rupee_card(priced_, data, 65)
                r['later'], r['later_unpriced'] = [book_entry(t) for t in priced_], info['unpriced']
                made += len(priced_)
        assert made
    assert list(apart) == list(here) == ['3minute', '5minute']
    assert apart == here and here['3minute']['results']
    assert bool(asked) == priced                    # none of these prices is saved, so the process had to ask for them
    assert said[-1][2] == ({'stage': 'pricing'} if priced else {}) and all(d <= t for d, t, _ in said)


def test_a_process_that_fails_is_replaced_by_the_search_here(monkeypatch, tmp_path):
    bad = tmp_path / 'bad.py'
    bad.write_text('raise SystemExit("broken")')
    monkeypatch.setattr(sts, 'SCRIPT', str(bad))
    monkeypatch.setattr(sto, 'optimise_timeframes', lambda *a, only, **k: {only[0]: {'results': [only[0]]}})
    got = sts.boards('st_all_indicators', 'NIFTY', dict(PAGE, price_options=False), MINUTES, sorted(set(MINUTES.index.date)), '2031-01-01', lambda tf: BARS, False, lambda *a, **k: None)
    assert got == {'3minute': {'results': ['3minute']}, '5minute': {'results': ['5minute']}}
