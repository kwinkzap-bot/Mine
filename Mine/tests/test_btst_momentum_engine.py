"""🌙 Overnight Option Momentum (Backtest/btst_momentum_engine.py, service/btst_momentum_data.py): the video's rule step by
step, which contract a day trades, and the route. No test reaches a broker."""
import math
import time
from datetime import date

import numpy as np
import pytest

from trading_app.Backtest import btst_momentum_engine as bme
from trading_app.service import btst_momentum_data as bmd

P = {**bme.DEFAULTS, 'slippage_pct': 0.0}
MON, TUE, WED = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)      # Tue is the weekly expiry


def bars(*rows):
    """('09:15', open, high, low, close) … → one session."""
    return np.array([[bme.mins(t), *px] for t, *px in rows], dtype=float)


def flat(px, start='09:15', n=75):
    return np.array([[bme.mins(start) + 5 * i, px, px, px, px] for i in range(n)], dtype=float)


MARK = ('09:15', 58, 62, 55, 60)
CALM = ('09:15', 100, 102, 98, 101)


def trade(today, tomorrow=None, **p):
    return bme.walk(bme.Marked(26000, 60.0, today, bars(CALM, ('09:20', 101, 111, 100, 110)) if tomorrow is None else tomorrow), {**P, **p})


def test_the_videos_example_60_bought_at_90_and_sold_at_0925():
    t = trade(bars(MARK, ('09:20', 60, 70, 58, 69), ('13:00', 80, 95, 79, 92), ('15:25', 92, 100, 91, 99)))
    assert (t['trigger'], t['fill'], t['stop']) == (90.0, 90.0, 45.0)
    assert t['entry_min'] == bme.mins('13:00') and t['next']
    # 09:25 is the close of the bar that ends then
    assert (t['exit'], t['exit_min'], t['reason']) == (110.0, bme.mins('09:25'), 'Sold 09:25')


def test_no_buy_without_the_rise_or_before_the_mark():
    assert trade(bars(MARK, ('09:20', 60, 89.9, 58, 69))) is None
    assert trade(bars(('09:15', 95, 99, 55, 60), ('09:20', 60, 70, 58, 69))) is None        # the 99 was before 09:20
    assert trade(bars(MARK, ('15:25', 80, 95, 79, 92))) is None                              # Buy until 15:25


def test_a_bar_opening_past_the_buy_price_fills_at_its_open():
    t = trade(bars(MARK, ('10:00', 97, 99, 96, 98)))
    assert t['fill'] == 97.0 and t['stop'] == 48.5


@pytest.mark.parametrize('today, tomorrow, want', [
    ([('10:00', 80, 95, 79, 92), ('11:00', 60, 61, 44, 50)], None, (45.0, False, 'Stop loss')),
    ([('10:00', 80, 95, 79, 92), ('11:00', 40, 61, 39, 50)], None, (40.0, False, 'Stop loss (gap)')),
    ([('10:00', 80, 95, 79, 92)], [('09:15', 30, 60, 29, 55)], (30.0, True, 'Stop loss (gap)')),
    ([('10:00', 80, 95, 79, 92)], [('09:15', 70, 71, 60, 62), ('09:20', 62, 62, 40, 50)], (45.0, True, 'Stop loss')),
    ([('10:00', 80, 95, 79, 92)], [('09:15', 70, 71, 60, 62), ('09:25', 62, 62, 10, 50)], (62.0, True, 'Sold 09:25')),
    ([('10:00', 80, 95, 79, 92)], [('10:40', 33, 34, 30, 31)], (33.0, True, 'Sold 09:25')),     # first print after the time
])
def test_the_stop_that_day_and_next_morning(today, tomorrow, want):
    t = trade(bars(MARK, *today), bars(*tomorrow) if tomorrow else None)
    assert (t['exit'], t['next'], t['reason']) == want


def test_the_bar_it_was_bought_in_stops_it_only_when_it_closes_there():
    wick = trade(bars(MARK, ('10:00', 50, 95, 44, 92)))
    assert wick['reason'] == 'Sold 09:25' and wick['unclear']
    through = trade(bars(MARK, ('10:00', 80, 95, 40, 41)))
    assert through['reason'] == 'Stop loss' and through['exit'] == 45.0 and not through['unclear']


def test_no_stop_when_it_is_off_and_an_expiring_option_ends_at_its_last_price():
    assert trade(bars(MARK, ('10:00', 80, 95, 79, 92), ('11:00', 5, 5, 1, 2)), sl_pct=0)['reason'] == 'Sold 09:25'
    m = bme.Marked(26000, 60.0, bars(MARK, ('10:00', 80, 95, 79, 92), ('15:25', 70, 75, 65, 72)), None)
    t = bme.walk(m, P)
    assert (t['exit'], t['reason'], t['next']) == (72.0, 'Expiry', False)


def test_slippage_is_paid_twice_and_both_sides_can_trade_one_day():
    up = bars(MARK, ('10:00', 80, 95, 79, 92))
    d = bme.DayData(MON, TUE, TUE, marked={s: bme.Marked(26000, 60.0, up, bars(CALM, ('09:20', 101, 111, 100, 110))) for s in bme.SIDES},
                    spot={MON: {bme.mins('09:55'): 25900.0}, TUE: {bme.mins('09:20'): 25990.0}})
    trades, why = bme.run_day(d, {**P, 'slippage_pct': 0.5})
    assert [t['option_type'] for t in trades] == ['CE', 'PE'] and why == {'CE': 'traded', 'PE': 'traded'}
    assert (trades[0]['entry_premium'], trades[0]['exit_premium'], trades[0]['pnl']) == (90.45, 109.45, 19.0)
    assert trades[0]['exit_time'] == '2026-12-15 09:25:00' and trades[0]['stock_pnl'] == 90.0
    assert [t['option_type'] for t in bme.run_day(d, {**P, 'side': 'pe'})[0]] == ['PE']


def test_an_option_with_no_price_next_morning_is_left_out():
    d = bme.DayData(MON, TUE, TUE, marked={'CE': bme.Marked(26000, 60.0, bars(MARK, ('10:00', 80, 95, 79, 92)), np.empty((0, 5)))})
    assert bme.run_day(d, P) == ([], {'CE': 'no price next morning'})


@pytest.mark.parametrize('side', bme.SIDES)
@pytest.mark.parametrize('start', [25000, 25900, 26000, 27000])
def test_the_strike_is_the_nearest_on_the_whole_ladder_wherever_the_search_starts(side, start):
    way = 1 if side == 'CE' else -1
    ladder = {k: 300 * math.exp(-way * (k - 26000) / 300) for k in range(24000, 28001, 50)}
    for gap in (None, 100, 150):                     # …with a strike that never traded near the answer
        prices = {k: v for k, v in ladder.items() if gap is None or k % 1000 != gap}
        best = min(prices, key=lambda k: abs(prices[k] - 62.5))
        got = bme.choose_strike(prices.get, start, 62.5, side)
        assert got == (best, prices[best]), gap


def test_an_unread_price_gives_up_on_the_day_instead_of_taking_another_strike():
    def price(k):
        raise bmd.NotRead('budget')
    with pytest.raises(bmd.NotRead):
        bme.choose_strike(price, 26000, 62.5, 'CE')


def test_the_contract_of_each_day():
    sessions = [date(2026, 12, d) for d in (10, 11, 14, 15, 16, 17, 18, 21, 22, 23)]
    of = lambda how: {d: (e, s) for e, v in bmd.plan(sessions, sessions[0], sessions[-1], how)[0].items() for d, s in v}
    nxt = of('next')
    assert nxt[MON] == (TUE, TUE)                                # bought Monday, sold on expiry morning
    assert nxt[TUE] == (date(2026, 12, 22), WED)                 # expiry day: next week's option
    assert nxt[date(2026, 12, 11)] == (TUE, MON)                 # over a weekend
    assert date(2026, 12, 23) not in nxt                         # no next session yet
    assert TUE not in of('skip') and of('same')[TUE] == (TUE, None)


def _fake_store(monkeypatch, sessions):
    """Every option trades 60 at 09:20 on the strike 400 out, reaches 95 at 10:00 and is 110 next morning."""
    spot = {d: {m: 26000.0 for m in range(555, 930, 5)} for d in sessions}
    monkeypatch.setattr(bmd, '_index_closes', lambda a, b, s='NIFTY': {d: c for d, c in spot.items() if a <= d <= b})
    monkeypatch.setattr(bmd, '_listed', lambda s='NIFTY': ())
    monkeypatch.setattr(bmd, '_index_days', lambda s='NIFTY': {})
    monkeypatch.setattr(bmd, '_vix_days', lambda a, b: {})
    monkeypatch.setattr(bmd.omd, '_top_up', lambda *a: None)
    kept = {}                                                    # never the real strike file
    monkeypatch.setattr(bmd, '_marks_read', lambda: dict(kept))
    monkeypatch.setattr(bmd, '_marks_add', kept.update)

    class Reader:
        failed = 0

        class fetch:
            budget, spent, adapter = 10, 0, object()

        def __init__(self, *a):
            pass

        def whole(self, expiry, strike, side):
            out = (strike - 26000) * (1 if side == 'CE' else -1)
            px = 60.0 * math.exp(-(out - 400) / 300)
            if expiry == date(2026, 12, 8):
                raise bmd.NotRead('budget')
            return {d: np.array([[555, 110, 110, 110, px], [560, 110, 110, 110, 110], [600, 80, 95, 79, 92]]) for d in sessions}
        day = None
    monkeypatch.setattr(bmd, '_Reader', Reader)
    monkeypatch.setattr(bmd, '_SETTLED_DAYS', -400)              # these weeks read as settled whatever today is


def test_load_marks_both_sides_and_leaves_out_a_day_it_could_not_read(monkeypatch):
    sessions = [date(2026, 12, d) for d in (4, 7, 8, 9, 10, 11, 14, 15, 16)]
    _fake_store(monkeypatch, sessions)
    days, info = bmd.load(sessions[0], sessions[-1], P)
    assert info['missing_days'] == ['2026-12-04', '2026-12-07'] and info['waiting'] == 1
    assert [d.day for d in days] == sessions[2:-1]
    assert {s: m.strike for s, m in days[0].marked.items()} == {'CE': 26400, 'PE': 25600}


def test_a_listed_option_not_asked_for_is_not_read_rather_than_priceless():
    from datetime import timedelta
    r = bmd._Reader(0, cache_only=True)
    with pytest.raises(bmd.NotRead):
        r.day(date.today() + timedelta(days=5), 26000, 'CE', date.today())


@pytest.fixture
def client(monkeypatch):
    from route_app import build_route_app
    from trading_app.app.routes import api
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as s:
            s['user_authenticated'], s['username'] = True, 'test-user'
        yield c


def test_the_route_books_rupees_after_brokerage_and_refuses_bad_input(client, monkeypatch):
    sessions = [date(2026, 12, d) for d in (4, 7, 8, 9, 10, 11, 14, 15, 16)]
    _fake_store(monkeypatch, sessions)
    url = '/api/backtest/btst-momentum'
    start = client.post(url, json={'start_date': '2026-12-01', 'end_date': '2026-12-16', 'lots': 2}).get_json()
    assert start and start['success'], start
    for _ in range(200):
        data = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}").get_json()
        if data.get('status') != 'running':
            break
        time.sleep(0.02)
    s, trades = data['summary'], data['trades']
    assert trades and s['warning'].startswith('2 of 8 sessions are not in this result')
    t = trades[0]
    assert t['pnl_rupees'] == round(t['pnl'] * 2 * t['lot_size'] - 158, 2)
    assert s['total_pnl_rupees'] == round(sum(x['pnl_rupees'] for x in trades), 2)
    for bad in ({'premium_min': 80}, {'mark_at': '09:15'}, {'sell_at': '09:23'}, {'expiry_day': 'x'}, {'rise_pct': 'nan'},
                {'lots': 0.5}, {'start_date': '2026-12-20', 'end_date': '2026-12-01'}, {'sl_pct': 100}):
        assert client.post(url, json=bad).status_code == 400, bad


# ── ⚡ Find Best Params ──
def _random_days(n=140):
    """Options of made-up prices: gaps, missing bars and a next morning that is sometimes empty before the sale."""
    rng, days = np.random.default_rng(7), []
    from datetime import timedelta
    for i in range(n):
        def session(start):
            t = np.arange(555, 930, 5)
            c = start * np.exp(np.cumsum(rng.normal(0, 0.06, len(t))))
            o = np.r_[start, c[:-1]] * np.exp(rng.normal(0, 0.02, len(t)))
            b = np.column_stack([t, o, np.maximum(o, c) * 1.02, np.minimum(o, c) * 0.98, c]).round(2)
            return b[rng.random(len(t)) > 0.1]
        day = date(2024, 1, 1) + timedelta(days=i)
        d = bme.DayData(day, day + timedelta(days=1), day, is_expiry=i % 5 == 1, prev_high=26000 * rng.uniform(0.99, 1.02), prev_low=26000 * rng.uniform(0.98, 1.01),
                        avg5=None if i % 11 == 0 else 26000 * rng.uniform(0.98, 1.02), spot={day: {m: 26000.0 for m in range(555, 930, 5)}},
                        vix={} if i % 13 == 0 else {m: 15 * rng.uniform(0.9, 1.15) for m in range(555, 930, 5)}, vix_avg=15.0)
        for s in bme.SIDES:
            tom = session(60 * rng.uniform(0.4, 2.5))
            d.marked[s] = bme.Marked(26000, round(float(rng.uniform(50, 75)), 2), session(60),
                                     tom[tom[:, 0] >= 620] if i % 17 == 0 else tom[:0] if i % 23 == 0 else tom)
        days.append(d)
    return days


def test_every_board_row_is_the_backtest_of_its_settings():
    from trading_app.Backtest.index_contrib_engine import stats
    days, p = _random_days(), {**bme.DEFAULTS}
    res = bme.sweep(days, p, 65, 103.0, grid={'sell_at': ('09:20', '09:25', '10:15', '15:15'), 'rise_pct': (20.0, 40.0, 50.0, 100.0)}, keep=10 ** 6)
    assert int(np.prod([len(v) for v in bme.SWEEP_GRID.values()])) == 112896 and res['combos'] == 36864 and len(res['rows']) > 1000
    assert any(row['book_pct'] and row['vix_rise_pct'] for row in res['rows'][::131])
    for row in res['rows'][::131]:
        q = bme.combo_params(row, p)
        trades = bme.run_all(bme.days_for(days, q), q)['trades']
        st = stats([round(round(t['pnl'] * 65, 2) - 103.0, 2) for t in trades])
        assert {k: row[k] for k in st} == st, row
        assert row['stops'] == sum(t['exit_reason'].startswith('Stop') for t in trades), row
        peak = bme.peak_premium([t['entry_time'] for t in trades], [t['exit_time'] for t in trades], [round(t['entry_premium'] * 65, 2) for t in trades])
        assert row['premium_open'] == peak and row['capital'] == round(peak + row['dd'], 2)
        assert abs(row['h1'] + row['h2'] - row['net']) < 0.02


def test_the_board_of_an_expiring_option_sells_it_the_same_day():
    days = _random_days(120)
    for d in days:
        if d.is_expiry:
            for m in d.marked.values():
                m.tomorrow = None
    p = {**bme.DEFAULTS, 'expiry_day': 'same'}
    res = bme.sweep(days, p, 65, 103.0, grid={'rise_pct': (50.0,), 'side': ('both',)}, keep=10 ** 6)
    assert {r['expiry_day'] for r in res['rows']} == {'same', 'skip'}
    for row in res['rows'][::7]:
        q = bme.combo_params(row, p)
        assert row['trades'] == len(bme.run_all(bme.days_for(days, q), q)['trades'])


def test_the_strike_a_day_settled_on_is_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(bmd, '_MARKS', tmp_path / 'x' / 'marks.json')
    assert bmd._marks_read() == {}
    bmd._marks_add({'a': 26000})
    bmd._marks_add({'b': 25900})
    assert bmd._marks_read() == {'a': 26000, 'b': 25900}


def test_the_best_params_route(client, monkeypatch):
    days = _random_days()
    monkeypatch.setattr(bmd, 'load', lambda *a, **k: (days, {'sessions': 141, 'loaded': 140, 'missing_data': 1, 'requests': 0, 'budget': 9}))
    url = '/api/backtest/btst-momentum/optimise'
    start = client.post(url, json={'side': 'ce', 'expiry_day': 'skip', 'lots': 2}).get_json()
    assert start['success'], start
    for _ in range(500):
        data = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}").get_json()
        if data.get('status') != 'running':
            break
        time.sleep(0.02)
    star = data['star']
    assert star['side'] == 'ce' and star['expiry_day'] == 'skip' and star['trades']
    twin = [r for r in data['rows'] if all(r[k] == star[k] for k in bme.SWEEP_GRID)]
    for r in twin:
        assert all(r[k] == star[k] for k in ('trades', 'net', 'dd', 'score', 'h1', 'last_year', 'stops', 'years_up', 'capital'))
    assert data['meta']['notes'][0].startswith('1 of 141')
    assert client.post(url, json={'mark_at': '11:00'}).status_code == 400


# ── the entry filters and the capital figure ──
def _filter_day(**kw):
    m = bme.Marked(26000, 60.0, bars(MARK, ('10:00', 80, 95, 79, 92)), bars(CALM, ('09:20', 101, 111, 100, 110)))
    return bme.DayData(MON, TUE, TUE, marked={'CE': m, 'PE': m}, spot={MON: {bme.mins('09:55'): 26000.0, bme.mins('10:00'): 99999.0}}, **kw)


def test_a_buy_far_from_yesterdays_extreme_is_skipped_on_the_last_closed_bar():
    d = _filter_day(prev_high=26261.0, prev_low=25741.0)       # CE 1.004 % short of the high; PE 0.996 % short of the low
    trades, why = bme.run_day(d, {**P, 'near_day_pct': 1.0})
    assert why == {'CE': 'filtered', 'PE': 'traded'} and [t['option_type'] for t in trades] == ['PE']
    assert len(bme.run_day(d, P)[0]) == 2                       # off = the video's rule


def test_a_buy_on_the_wrong_side_of_the_5_day_average_is_skipped():
    d = _filter_day(avg5=26140.0)                               # NIFTY 0.54 % under it
    assert bme.run_day(d, {**P, 'avg5_pct': 0.5})[1] == {'CE': 'filtered', 'PE': 'traded'}
    assert bme.run_day(d, {**P, 'avg5_pct': 0.6})[1]['CE'] == 'traded'


def test_a_day_without_those_prices_is_not_filtered():
    assert len(bme.run_day(_filter_day(), {**P, 'near_day_pct': 1.0, 'avg5_pct': 0.5})[0]) == 2


def test_the_most_premium_open_at_once():
    #          two together            the first sold as the third is bought
    assert bme.peak_premium([1, 2, 5], [5, 3, 9], [100.0, 50.0, 120.0]) == 150.0
    assert bme.peak_premium([], [], []) == 0.0


def test_yesterdays_figures_come_from_the_session_before(monkeypatch):
    import pandas as pd
    from trading_app.Backtest import minute_candle_store as store
    idx = pd.to_datetime(['2026-12-10 09:15', '2026-12-10 15:29', '2026-12-10 15:35', '2026-12-11 09:15', '2026-12-11 15:29', '2026-12-13 18:15', '2026-12-14 09:15'])
    df = pd.DataFrame({'high': [110, 120, 999, 130, 125, 500, 1], 'low': [90, 95, 1, 100, 99, 400, 1], 'close': [100, 110, 5, 120, 116, 450, 1]}, index=idx)
    monkeypatch.setattr(store, '_load_disk', lambda k: {'df': df})
    got = bmd._index_days()
    assert got[date(2026, 12, 11)] == (120.0, 90.0, 110.0)
    high, low, avg = got[MON]                                   # Friday's, not the evening session's
    assert (high, low) == (130.0, 99.0) and round(avg, 3) == round((116 + 110 * 2 / 3) / (1 + 2 / 3), 3)


# ── SENSEX ──
def test_sensex_expiries_follow_bse_weekdays_and_holidays():
    from datetime import timedelta as td
    days = [d for d in (date(2024, 10, 1) + td(days=n) for n in range(420)) if d.weekday() < 5]
    days = [d for d in days if d not in (date(2024, 11, 1), date(2025, 10, 2))]
    of = lambda d: bmd.expiry_from('SENSEX', d, days)
    assert of(date(2024, 10, 28)) == date(2024, 10, 31)                 # Friday the 1st was closed
    assert of(date(2024, 12, 30)) == date(2025, 1, 3)                   # the last Friday one
    assert of(date(2025, 1, 4)) == date(2025, 1, 7)                     # Tuesdays from here
    assert of(date(2025, 8, 27)) == date(2025, 9, 4)                    # nothing on Tue 2 Sep: Thursdays from here
    assert of(date(2025, 9, 26)) == date(2025, 10, 1)
    last = days[-1]                                                      # still to come: the exchange's own date
    nominal = bmd.expiry_from('SENSEX', last + td(days=1), days)
    assert bmd.expiry_from('SENSEX', last + td(days=1), days, (nominal - td(days=1),)) == nominal - td(days=1)


def test_sensex_strikes_are_a_hundred_apart_and_its_trades_say_so():
    seen = []
    price = lambda k: seen.append(k) or {84000: 260.0, 84100: 208.0, 84200: 160.0}.get(k)
    assert bme.choose_strike(price, 84000, 205, 'CE', step=100) == (84100, 208.0) and all(k % 100 == 0 for k in seen)
    assert bme.guess_strike(84020, 3 / 365, 205, 0.12, 'CE', 100) % 100 == 0
    assert bme.run_day(_filter_day(), {**P, 'symbol': 'SENSEX'})[0][0]['symbol'] == 'SENSEX'


def test_the_reader_asks_bse_for_a_sensex_contract(monkeypatch):
    asked = []

    class Ad:
        def historical_option_range(self, root, expiry, strike, side, frm, to, exchange_code='NFO', before_request=None):
            asked.append((root, exchange_code, (to - frm).days))
            return []

        def last_history_error(self):
            return None
    for sym in ('NIFTY', 'SENSEX'):
        r = bmd._Reader(5, True, sym)
        r.fetch.adapter = Ad()
        r.whole(date(2026, 12, 10), 84000, 'CE')
    assert [a[:2] for a in asked] == [('NIFTY', 'NFO'), ('SENSEX', 'BFO')] and asked[1][2] == 12


def test_the_route_params_of_each_index():
    from trading_app.app.routes import api
    assert (api._bm_params({})['symbol'], api._bm_params({})['premium_min']) == ('NIFTY', 50.0)
    p = api._bm_params({'symbol': 'sensex'})
    assert (p['symbol'], p['premium_min'], p['premium_max']) == ('SENSEX', 165.0, 245.0)
    with pytest.raises(ValueError):
        api._bm_params({'symbol': 'BANKNIFTY'})


# ── India VIX and the 15:25 sale ──
def test_a_buy_while_vix_is_well_over_its_average_is_skipped():
    d = _filter_day()
    d.vix, d.vix_avg = {bme.mins('09:50'): 14.0, bme.mins('09:55'): 15.8, bme.mins('10:00'): 10.0}, 15.0     # 5.3 % over at the last closed bar
    assert bme.run_day(d, {**P, 'vix_rise_pct': 5.0})[1]['CE'] == 'filtered'
    assert bme.run_day(d, {**P, 'vix_rise_pct': 6.0})[1]['CE'] == 'traded'
    d.vix_avg = None                                            # not known: bought
    assert bme.run_day(d, {**P, 'vix_rise_pct': 5.0})[1]['CE'] == 'traded'


def test_a_big_winner_is_sold_at_1525_and_a_smaller_one_is_carried():
    today = bars(MARK, ('10:00', 80, 95, 79, 92), ('15:20', 200, 240, 200, 226), ('15:25', 226, 300, 226, 290))
    m = bme.Marked(26000, 60.0, today, bars(CALM))
    got = bme.walk(m, {**P, 'book_pct': 150.0})                 # bought at 90; 226 is 151 % up
    assert (got['exit'], got['exit_min'], got['next'], got['reason']) == (226.0, bme.mins('15:25'), False, 'Booked 15:25')
    assert bme.walk(m, {**P, 'book_pct': 155.0})['next'] and bme.walk(m, P)['next']


def test_the_vix_average_is_the_ten_sessions_before(monkeypatch):
    from datetime import timedelta as td
    days = [MON + td(days=n) for n in range(12)]
    monkeypatch.setattr(bmd, '_index_closes', lambda a, b, s: {d: {555: 1.0, 925: float(i)} for i, d in enumerate(days)})
    got = bmd._vix_days(MON, days[-1])
    assert got[days[9]][1] is None and got[days[10]][1] == 4.5 and got[days[11]] == ({555: 1.0, 925: 11.0}, 5.5)
