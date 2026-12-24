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
    monkeypatch.setattr(bmd, '_index_closes', lambda a, b: {d: c for d, c in spot.items() if a <= d <= b})
    monkeypatch.setattr(bmd, '_listed', lambda: ())
    monkeypatch.setattr(bmd.omd, '_top_up', lambda *a: None)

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
