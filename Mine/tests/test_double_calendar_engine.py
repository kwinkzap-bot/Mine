"""The monthly double calendar (Backtest/double_calendar_engine.py). The fixture is the video's own October 2026 trade,
ICICI 5-minute closes; its figures are read off the simulator's screen in youtube FHXnbL04CJc."""
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest import double_calendar_engine as dce

NEAR, FAR, ENTRY = date(2026, 10, 27), date(2026, 11, 23), date(2026, 10, 1)


@pytest.fixture(scope='module')
def october():
    df = pd.read_csv(Path(__file__).parent / 'fixtures' / 'double_calendar_oct2026.csv', index_col='time', parse_dates=True)
    spot = df['spot'].dropna()

    def frame_for(expiry, strike, right):
        name = f"{'near' if expiry == NEAR else 'far'}_{strike}_{right}"
        return df[[name]].dropna().rename(columns={name: 'close'}) if name in df else None
    return spot, frame_for


def _run(october, **params):
    spot, frame_for = october
    # 23 Nov is the listed November expiry: the 24th is a holiday the October sessions cannot know
    return dce.run_trade(ENTRY, sorted(set(spot.index.date)), spot, frame_for, 5, 65, 500000,
                         {'listed_expiries': (NEAR, FAR), **params})


def test_the_videos_entry_and_breakevens(october):
    r = _run(october)
    assert (r['expiry'], r['far_expiry']) == (NEAR, FAR)
    assert r['strikes'] == {'sc': 22900, 'sp': 22200, 'bc': 23000, 'bp': 22200}
    screen = {'sc': 193.85, 'sp': 152.45, 'bc': 319.35, 'bp': 234.95}
    assert all(abs(r['entry_px'][k] - v) < 1.5 for k, v in screen.items())
    assert r['be_low'] == pytest.approx(21983.8, abs=5) and r['be_high'] == pytest.approx(23243.8, abs=5)
    assert r['max_profit'] == pytest.approx(57984, rel=0.01)


def test_the_videos_trade_read_once_a_day(october):
    r = _run(october)
    part, out = r['events']
    assert part['time'] == '2026-10-12T09:30:00' and part['what'] == 'Part booked: 2 of 5 lots'
    assert (out['time'], r['reason']) == ('2026-10-19T09:30:00', 'Target')
    assert r['gross'] == pytest.approx(30371, abs=100)          # his screen that morning
    assert r['gross'] == pytest.approx(sum(f['pnl'] for f in r['fills']), abs=0.1)
    assert r['orders'] == 4 + 4 + 4


def test_every_five_minutes_makes_the_videos_roll(october):
    """16 October: the sold 22200 PE is down to ₹20, and he sells the 22400 at about 31."""
    r = _run(october, check='5m')
    roll = next(e for e in r['events'] if 'rolled' in e['what'])
    assert roll['time'].startswith('2026-10-16') and 'rolled to 22400' in roll['what']
    # The second time there is no roll left, so the side goes, bought put included
    closed = [f for f in r['fills'] if f['why'] == 'Side closed']
    assert [(f['leg'], f['strike']) for f in closed] == [('Sell PE', 22400), ('Buy PE', 22200)]


def test_slippage_is_paid_on_every_fill(october):
    # 5 lots in and 5 out on each of the 4 legs, to the same exit (a target would be reached on another day)
    hold = {'target_pct': 0, 'partial_pct': 0, 'decay_action': 'none', 'on_breach': 'hold'}
    assert _run(october, **hold)['gross'] - _run(october, slippage=0.5, **hold)['gross'] == pytest.approx(0.5 * 65 * 10 * 4, abs=0.5)


def test_a_month_still_running_is_open(october):
    spot, frame_for = october
    r = dce.run_trade(ENTRY, sorted(set(spot.index.date)), spot[:'2026-10-07'], frame_for, 5, 65, 500000,
                      {'listed_expiries': (NEAR, FAR)})
    assert r['status'] == 'open'


# ── made-up months ───────────────────────────────────────────────────────────

DAYS = [d.date() for d in pd.bdate_range('2026-06-29', '2026-07-31')]
SOLD, BOUGHT = date(2026, 7, 28), date(2026, 8, 25)


def _market(path):
    """(NIFTY, frame_for) of a month priced by Black-Scholes at 13 %, NIFTY at `path(day number)` all day."""
    idx = pd.DatetimeIndex([t for d in DAYS for t in pd.date_range(f'{d} 09:15', f'{d} 15:25', freq='5min')])
    spot = pd.Series([float(path(max(0, DAYS.index(t.date()) - 2))) for t in idx], index=idx)
    made = {}

    def frame_for(expiry, strike, right):
        if (expiry, strike, right) not in made:
            made[expiry, strike, right] = pd.DataFrame({'close': [
                max(0.05, dce._bs_price(right[0].lower(), s, strike, dce._years(t + dce.BAR, expiry), dce.RATE, 0.13))
                for t, s in zip(idx[::1], spot)]}, index=idx)
        return made[expiry, strike, right]
    return spot, frame_for


def _month(path, **params):
    spot, frame_for = _market(path)
    return dce.run_trade(date(2026, 7, 1), DAYS, spot, frame_for, 5, 65, 500000, {'listed_expiries': (SOLD, BOUGHT), **params})


def test_a_rise_exits_above_the_breakeven():
    r = _month(lambda n: 25000 + 54 * n, partial_pct=0, target_pct=0, decay_action='none')
    assert r['reason'] == 'Breakeven crossed (up)' and r['exit_spot'] > r['be_high'] and r['orders'] == 8


def test_a_fall_exits_and_hold_does_not():
    r = _month(lambda n: 25000 - 110 * n, partial_pct=0, target_pct=0, decay_action='none')
    assert r['reason'] == 'Breakeven crossed (down)' and r['exit_spot'] < r['be_low']
    held = _month(lambda n: 25000 - 110 * n, partial_pct=0, target_pct=0, decay_action='none', on_breach='hold')
    assert held['reason'] == 'Time exit' and held['exit_ts'] == pd.Timestamp('2026-07-27 15:15')


def test_a_quiet_month_earns_and_a_stop_is_read():
    quiet = _month(lambda n: 25000, partial_pct=0, target_pct=0, decay_action='none')
    assert quiet['gross'] > 0 and quiet['reason'] == 'Time exit'
    stopped = _month(lambda n: 25000 - 110 * n, stop_pct=1, on_breach='hold', partial_pct=0, target_pct=0, decay_action='none')
    assert stopped['reason'] == 'Stop loss' and stopped['gross'] <= -5000


def test_strikes_follow_the_delta():
    near = _month(lambda n: 25000)
    far = _month(lambda n: 25000, call_delta=0.2, put_delta=0.2, call_shift=0)
    assert far['strikes']['sc'] > near['strikes']['sc'] and far['strikes']['sp'] < near['strikes']['sp']
    assert abs(far['call_delta'] - 0.2) < 0.04 and far['strikes']['bc'] == far['strikes']['sc']


def test_entry_days():
    days = [d.date() for d in pd.bdate_range('2026-09-01', '2026-12-31') if d.date() != date(2026, 10, 1)]
    assert dce.entry_days(days, date(2026, 9, 1), date(2026, 11, 30)) == [date(2026, 9, 1), date(2026, 10, 2), date(2026, 11, 2)]
    # the sessions after the monthly expiries of 29 Sep, 27 Oct and 24 Nov
    assert dce.entry_days(days, date(2026, 9, 10), date(2026, 11, 30), 'after_expiry') == [
        date(2026, 9, 30), date(2026, 10, 28), date(2026, 11, 25)]
    evening = pd.Series(1.0, index=pd.DatetimeIndex(['2024-11-01 18:00', '2024-11-04 09:25']))
    assert dce.full_sessions(evening) == [date(2024, 11, 4)]


# ── capital ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('legs, zerodha', [         # its margin calculator for one lot, 2026-12-24, NIFTY 25,319.5
    ((288.7, 497.2, 160.55, 274.2), 98504), ((382.05, 594.2, 216.1, 334.3), 100201), ((25.6, 247.45, 11.6, 160.55), 105889),
    ((692.35, 914, 52.4, 133), 101761), ((84, 239.4, 420, 533.05), 93523)])
def test_the_margin_is_zerodhas_or_a_little_more(legs, zerodha):
    pos = dce._Position(NEAR, FAR, None, pd.DatetimeIndex(['2026-10-01']), 65, 0.0)
    for role, px in zip(('sc', 'bc', 'sp', 'bp'), legs):
        pos.open(role, 25000, 1, px, 0)
    usual, expiry = dce.locked(pos.held(), np.array([25319.5]), 0, 0, 1)
    assert zerodha <= usual <= zerodha * 1.12 and expiry == 0
    usual, expiry = dce.locked(pos.held(), np.array([25319.5]), 0, 0, 0)
    assert usual == 0 and 2.7 < expiry / zerodha < 3.6         # SENSEX on its own expiry that day: 2.9 to 3.5 lakh a lot


def test_the_expiry_day_is_what_needs_the_money(october):
    quiet = {'partial_pct': 0, 'target_pct': 0, 'decay_action': 'none', 'on_breach': 'hold'}
    held, early = _month(lambda n: 25000, exit_sessions_before_expiry=0, **quiet), _month(lambda n: 25000, **quiet)     # 1 = the default
    assert held['margin'] == early['margin'] and early['margin_expiry'] == 0 and held['margin_expiry'] > 2.5 * held['margin']
    video = _run(october)
    assert video['margin'] == pytest.approx(420000, rel=0.1) and video['margin_expiry'] == 0       # his simulator: 4.2 lakh


def test_a_holiday_before_the_expiry_is_not_the_exit_day():
    spot, _ = _market(lambda n: 25000)
    spot = spot[spot.index.date != date(2026, 7, 27)]
    assert dce._last_day(SOLD, sorted(set(spot.index.date)), 1, spot, (15, 15)) == date(2026, 7, 24)
    assert dce._last_day(SOLD, DAYS, 0, spot, (15, 15)) == SOLD


# ── Find Best Params ─────────────────────────────────────────────────────────

@pytest.mark.parametrize('path, slippage', [(lambda n: 25000 + 120 * np.sin(n / 3), 0), (lambda n: 25000 + 45 * n, 0.5),
                                            (lambda n: 25000 - 70 * n, 0)])
def test_every_row_of_the_sweep_is_the_backtests_trade(path, slippage):
    spot, frame_for = _market(path)
    base = {**dce.DEFAULTS, 'listed_expiries': (SOLD, BOUGHT), 'slippage': slippage}
    nets, needs, ratios = dce.score_entry(date(2026, 7, 1), DAYS, spot, frame_for, 5, 65, 500000, base, 50)
    assert np.isfinite(nets).all() and nets.size * 2 * len(dce.FILTERS) == dce.sweep_size()
    rng = np.random.default_rng(7)
    for s, e in zip(rng.integers(0, len(dce.STRUCTURES), 60), rng.integers(0, len(dce.EXITS), 60)):
        p = {**base, **dict(zip(list(dce.STRUCTURE_GRID)[1:], dce.STRUCTURES[s])), **dict(zip(dce.EXIT_GRID, dce.EXITS[e]))}
        row = dce.trade_row(dce.run_trade(date(2026, 7, 1), DAYS, spot, frame_for, 5, 65, 500000, p), 5, 65, 500000, 50)
        assert row['pnl_rupees'] == pytest.approx(nets[s, e], abs=0.011), p
        assert max(row['margin'], row['margin_expiry']) == pytest.approx(needs[s, e], abs=1), p
        assert row['iv_ratio'] == pytest.approx(ratios[s], abs=0.001)


def test_a_month_still_open_has_no_figure_in_the_sweep():
    spot, frame_for = _market(lambda n: 25000)
    nets, needs, ratios = dce.score_entry(date(2026, 7, 1), DAYS, spot[:'2026-07-03'], frame_for, 5, 65, 500000,
                           {'listed_expiries': (SOLD, BOUGHT)}, 50)
    assert (needs[np.isnan(nets)] > 0).all()                    # it is held, so its margin counts
    assert np.isnan(nets).any() and nets.shape == (len(dce.STRUCTURES), len(dce.EXITS))


def test_the_boards_figures_are_summarises():
    rng = np.random.default_rng(1)
    days = [date(2024 + m // 12, m % 12 + 1, 3) for m in range(20)]
    nets = np.round(rng.normal(500, 9000, (20, 6)), 2)
    nets[rng.random((20, 6)) < 0.2] = np.nan
    stats = dce.column_stats(nets, np.arange(20) < 10, [d.year for d in days])
    for k in range(6):
        rows = [{'status': 'traded', 'pnl_rupees': x, 'exit_reason': '', 'gross_pnl_rupees': x, 'brokerage': 0, 'pnl_pct': 0,
                 'sessions_held': 1, 'part_booked': False, 'rolls': 0, 'margin': 0, 'margin_expiry': 0} for x in nets[:, k] if not np.isnan(x)]
        want = dce.summarise(rows)
        for name, key in (('total_trades', 'total_trades'), ('win_rate', 'win_rate'), ('net_pnl_rupees', 'total_pnl_rupees'),
                          ('max_drawdown_rupees', 'max_drawdown_rupees'), ('profit_factor', 'profit_factor'), ('worst_rupees', 'worst_rupees')):
            assert stats[name][k] == pytest.approx(want[key], abs=0.011), name
    assert stats['net_first'] + stats['net_second'] == pytest.approx(stats['net_pnl_rupees'])


def test_the_board_drops_thin_rows_and_folds_equal_ones():
    shape = (len(dce.STRUCTURES), len(dce.EXITS))
    scored = {}
    for m in range(1, 11):
        nets = np.full(shape, 100.0 * (1 if m % 3 else -1))     # every setting books the same trades …
        nets[0, 0] = 5000.0 if m < 5 else np.nan                # … but this one, on 4 months of 10
        nets[1, 1] = 400.0
        scored[date(2025, m, 3)] = {'first_session': (nets, np.full(shape, 1000.0 * m), np.ones(shape[0]))}
    out = dce.board(scored, dce.DEFAULTS, {d: (-1.0, 70.0) for d in scored})
    assert out['min_trades'] == 8 and out['scored'] == 2 * len(dce.FILTERS)
    best, rest, page = out['rows']
    assert best['net_pnl_rupees'] == 4000 and (best['call_delta'], best['put_delta'], best['call_shift']) == dce.STRUCTURES[1]
    assert best['margin'] == best['capital_needed'] == 10000 and best['return_year'] == 48.0      # ₹4,000 in 10 months
    assert page['capital_needed'] == 80                          # 70 held + 10 of drawdown
    assert rest['same'] == (shape[0] * shape[1] - 2) * len(dce.FILTERS) and rest['min_vix'] == rest['min_iv_ratio'] == 0    # nothing was left out
    assert page['_current'] and page['net_pnl_rupees'] == -10 and page['target_pct'] == dce.DEFAULTS['target_pct']


# ── entry filters ────────────────────────────────────────────────────────────

def test_an_entry_filter_leaves_the_month_out():
    day, (spot, frame_for) = date(2026, 7, 1), _market(lambda n: 25000)

    def run(**p):
        return dce.trade_row(dce.run_trade(day, DAYS, spot, frame_for, 5, 65, 500000, {'listed_expiries': (SOLD, BOUGHT), **p}), 5, 65, 500000, 50)
    plain = run(vix={day: 12.0})
    ratio = plain['iv_ratio']
    assert plain['status'] == 'traded' and plain['vix'] == 12.0 and 0.8 < ratio < 1.2
    for p, why in (({'vix': {day: 12.0}, 'min_vix': 13}, 'India VIX 12.0 is under 13'), ({'min_iv_ratio': ratio + 0.05}, 'sold ÷ bought')):
        row = run(**p)
        assert row['status'] == 'skipped' and row['filtered'] and why in row['exit_reason'] and row['pnl_rupees'] is None
        assert dce.summarise([row, plain])['filtered_months'] == 1
    # On the level, or with no figure to judge by, it trades
    for p in ({'vix': {day: 13.0}, 'min_vix': 13}, {'min_vix': 13}, {'min_iv_ratio': ratio - 0.05}):
        assert run(**p)['pnl_rupees'] == plain['pnl_rupees']


def test_the_board_reads_each_filter_on_the_months_it_lets_through():
    shape, scored, vix = (len(dce.STRUCTURES), len(dce.EXITS)), {}, {}
    for m in range(1, 11):
        d, low = date(2025, m, 3), m % 2 == 0
        vix[d] = 11.0 if low else 15.0                          # the low-VIX months lose
        ratios = np.full(shape[0], 1.05)
        ratios[2] = 0.9 if m in (1, 2, 3, 4, 5, 6, 7) else 1.05       # that structure is left with 3 months: too few
        scored[d] = {'first_session': (np.full(shape, -50.0 if low else 100.0), np.full(shape, 9000.0 if low else 1000.0), ratios)}
    rows = dce.board(scored, {**dce.DEFAULTS, 'vix': vix, 'min_vix': 12.0})['rows']
    best = rows[0]
    assert best['min_vix'] in (12.0, 13.0) and best['net_pnl_rupees'] == 500 and best['total_trades'] == 5 and best['margin'] == 1000
    assert any(r['min_vix'] == 0 and r['net_pnl_rupees'] == 250 and r['margin'] == 9000 for r in rows)
    assert all(r['total_trades'] >= 4 for r in rows)
    assert dce.sweep_size({'min_vix': 12.0}) == dce.sweep_size() * 5 // 4


def test_the_vix_is_the_last_one_known_at_the_entry(monkeypatch):
    from trading_app.app.routes import api as api_mod
    from trading_app.Backtest import minute_candle_store as store
    asked, idx = [], pd.to_datetime(['2026-07-01 09:15', '2026-07-01 09:29', '2026-07-01 09:30', '2026-07-02 10:00'])
    monkeypatch.setattr('trading_app.service.oi_momentum_data._top_up', lambda s, last: asked.append((s, last)))
    monkeypatch.setattr(store, '_load_disk', lambda key: {'df': pd.DataFrame({'close': [12.0, 12.5, 99.0, 14.0]}, index=idx)})
    days = [date(2026, 7, 1), date(2026, 7, 2), date(2019, 7, 1)]
    assert api_mod._dc_vix(days, (9, 30)) == {date(2026, 7, 1): 12.5} and asked == [('INDIAVIX', date(2026, 7, 2))]
    monkeypatch.setattr(store, '_load_disk', lambda key: None)
    assert api_mod._dc_vix(days, (9, 30)) == {}


# ── the route ────────────────────────────────────────────────────────────────

@pytest.fixture
def routes(monkeypatch):
    """post(view, **body) on a stand-in broker, and wait(task id) -> the finished task."""
    from tests.route_app import build_route_app
    from trading_app.app.routes import api as api_mod

    def serve(spot, frame_for, listed, asked):
        class Icici:
            def historical_option_range(self, root, expiry, strike, right, frm, to, *a, before_request=None, **k):
                asked.setdefault(expiry, set()).add((frm, to))
                if before_request:
                    before_request()
                f = frame_for(expiry, strike, right)
                return [] if f is None else [{'date': t.to_pydatetime(), 'open': c, 'high': c, 'low': c, 'close': c}
                                             for t, c in f['close'].items()]

            def last_history_error(self):
                return None
        monkeypatch.setattr(api_mod, 'check_auth', lambda: None)
        monkeypatch.setattr(api_mod, 'get_fyers_adapter', lambda *a, **k: object())
        monkeypatch.setattr(api_mod, 'get_icici_adapter', lambda *a, **k: Icici())
        monkeypatch.setattr(api_mod, '_provider_tag', lambda p: 'fake')
        monkeypatch.setattr(api_mod, '_dc_vix', lambda days, hm: {d: 15.0 for d in days})       # never a real read
        monkeypatch.setattr(api_mod, '_fno_lot_sizes', lambda: {'NIFTY': 65})
        monkeypatch.setattr('trading_app.Backtest.minute_candle_store.get_minute_history', lambda *a, **k: spot.to_frame('close'))
        monkeypatch.setattr('trading_app.service.icici_symbol_master.expiries', lambda *a, **k: [d.isoformat() for d in listed])
        app = build_route_app()

        def post(view, **body):
            with app.test_request_context(json=body):
                return getattr(api_mod, view).__wrapped__()

        def wait(resp):
            task = api_mod._cr_tasks[resp.get_json()['task_id']]
            for _ in range(1500):
                if task['status'] != 'running':
                    break
                time.sleep(0.02)
            assert task['status'] == 'complete', task.get('error')
            return task['payload']
        return post, wait
    yield serve
    api_mod._cr_tasks.clear()


def test_the_route_prices_the_bought_month_over_the_trade(october, routes):
    asked = {}
    post, wait = routes(*october, (NEAR, FAR), asked)
    video = {**{k: dce.DEFAULTS[k] for k in dce.SWEEP_KEYS}}
    body = {'start_date': '2026-10-01', 'end_date': '2026-10-05', **video}
    out = wait(post('run_double_calendar_backtest_api', **body))
    row, = out['trades']
    assert row['exit_reason'] == 'Target' and row['pnl_rupees'] == pytest.approx(30361.5 - 12 * 50, abs=1)
    assert out['summary']['worst_rupees'] == row['pnl_rupees']
    assert asked[FAR] == {(date(2026, 9, 29), NEAR)}            # from the September expiry, not contract_window's 17 October
    for bad in ({'on_breach': 'pray'}, {'call_delta': 2}, {'lots': 99}, {'end_date': '2026-01-01'}):
        for view in ('run_double_calendar_backtest_api', 'run_double_calendar_optimise_api'):
            assert post(view, **{**body, **bad})[1] == 400, bad


def test_the_form_starts_on_the_page_defaults():
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / 'templates' / 'backtest.html').read_text()
    for key, box in {'call_delta': 'CallDelta', 'put_delta': 'PutDelta', 'call_shift': 'CallShift', 'partial_pct': 'Partial', 'target_pct': 'Target',
                     'stop_pct': 'Stop', 'exit_sessions_before_expiry': 'ExitBefore', 'min_iv_ratio': 'IvRatio', 'min_vix': 'MinVix'}.items():
        assert float(re.search(rf'id="dc{box}" value="([^"]+)"', html).group(1)) == dce.PAGE_DEFAULTS[key], key
    for key, box in {'entry_day': 'EntryDay', 'decay_action': 'DecayAction', 'on_breach': 'Breach', 'check': 'Check'}.items():
        assert re.search(rf'<select id="dc{box}">.*?value="(\w+)" selected', html).group(1) == dce.PAGE_DEFAULTS[key], key


def test_a_board_row_sent_to_the_backtest_gives_its_own_figures(routes, monkeypatch):
    from trading_app.app.routes import api as api_mod
    post, wait = routes(*_market(lambda n: 25000 + 40 * n), (SOLD, BOUGHT), {})
    body = {'start_date': '2026-07-01', 'end_date': '2026-07-10', 'lots': 5, 'slippage': 0.5, 'stop_pct': 2}
    out = wait(post('run_double_calendar_optimise_api', **body))
    assert out['months'] == 1 and out['months_left'] == 0 and out['priced_from'] == '2026-07-01' and out['requests'] > 5
    page = out['results'][-1]
    assert page['_current'] and page['stop_pct'] == 2 and out['best'] is out['results'][0]
    rows = [r for r in out['results'] if r['entry_day'] == 'first_session']
    for row in (rows[0], rows[len(rows) // 2], page):
        run = wait(post('run_double_calendar_backtest_api', **{**body, **{k: row[k] for k in dce.SWEEP_KEYS}}))['summary']
        assert run['total_pnl_rupees'] == pytest.approx(row['net_pnl_rupees'], abs=0.011)
        assert all(run[k] == pytest.approx(row[k], abs=1) for k in ('capital_needed', 'return_year'))
        assert (run['total_trades'], run['win_rate']) == (row['total_trades'], row['win_rate'])
    # No requests left: nothing is scored, and the page is told
    monkeypatch.setattr(api_mod, '_dc_sweep_budget', lambda: 0)
    empty = wait(post('run_double_calendar_optimise_api', **body))
    assert empty['results'] == [] and empty['best'] is None and empty['months_left'] == 1
