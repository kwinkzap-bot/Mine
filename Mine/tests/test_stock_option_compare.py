"""⚖ Compare on the Stock Option sub-tabs: what the thread did today against the backtest on the same candles."""
import os
import sys
from datetime import datetime, timedelta

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import stock_option_replay as R  # noqa: E402
from test_stock_option_algo import plain, row, walk  # noqa: E402,F401
from trading_app.algo.stock_option import stock_option_algo as so  # noqa: E402
from trading_app.service import live_vs_backtest as lvb  # noqa: E402
from trading_app.service import stock_option_compare as soc  # noqa: E402


def compare(algo, m, now, **kw):
    """The route's call, the stored candles standing in for every reader; an option is priced as the fake broker does."""
    day, rows = now.strftime('%Y-%m-%d'), algo.rows()
    live = soc.live_rows(list(algo.state['positions'].values()), so.load_history(), algo.state['day'], rows, '1', day)

    def price(symbol, tf, trades, minutes):
        out = []
        for t in trades:
            k = round(t['entry_price'] / algo.step) * algo.step
            right, sign = ('CE', 0.5) if t['direction'] == 'BUY' else ('PE', -0.5)
            a, b = (round(100 + sign * (t[x] - k), 2) for x in ('entry_price', 'exit_price'))
            out.append(dict(t, strike=k, option_type=right, entry_premium=a, exit_premium=b, pnl=round(b - a, 2)))
        return out, 100

    today = pd.Timestamp(day)
    return soc.compare(rows, live, now, lambda s, since: m[(m.index < today) & (m.index >= pd.Timestamp(since) - pd.Timedelta(days=60))],
                       lambda s: m[(m.index >= today) & (m.index < pd.Timestamp(now))], price=price, **kw)


@pytest.fixture(scope='module')
def candles():
    return walk(1, 90)


def traded_day(m, r, tf_days):
    """The first day on which the thread takes a trade, left just after its first entry."""
    for d in tf_days:
        a = R.Algo({'ABC': m}, [r])
        R.replay(a, [d])
        if a.state['day']['taken']:
            return d
    raise AssertionError('no day with a trade')


def test_a_finished_day_is_the_backtests_and_costs_one_lot(candles):
    r = row('5minute')
    days = sorted(set(candles.index.date))[70:]
    d = traded_day(candles, r, days)
    so._write_json(so.HISTORY_FILE, [])
    a = R.Algo({'ABC': candles}, [r])
    R.replay(a, [d])
    got = compare(a, candles, datetime(d.year, d.month, d.day, 16, 0))
    assert got['rows'] and got['warning'] is None
    assert {x['status'] for x in got['rows']} <= {'match', 'fill'}, got['rows']
    t = got['rows'][0]['live']
    assert (t['symbol'], t['lot'], t['charges']) == ('ABC 5m', 100, 103)
    h = so.load_history()[0]
    assert t['points'] * 100 == pytest.approx(h['pnl'], abs=1.01)


def test_a_trade_still_on_is_open_on_both_sides_not_squared_off(candles):
    r = row('5minute', rr=0)
    d = traded_day(candles, r, sorted(set(candles.index.date))[70:])
    so._write_json(so.HISTORY_FILE, [])
    a = R.Algo({'ABC': candles}, [r])
    seen = []

    def look(algo):
        if algo.state['positions'] and not seen and algo.now.minute % 5 == 2:
            seen.append(compare(algo, candles, algo.now.replace(tzinfo=None)))
    R.replay(a, [d], hook=look)
    (x,) = seen[0]['rows']
    assert x['status'] == 'match', x
    assert x['live']['status'] == x['backtest']['status'] == 'open' and x['backtest']['exit_time'] is None


def side(**kw):
    return {'sid': 's', 'day': '2026-12-17', 'symbol': 'ABC 5m', 'status': 'closed', 'side': 'BUY', 'entry_time': '10:15', 'exit_time': '11:20',
            'exit_day': '2026-12-17', 'index_entry': 1000.0, 'index_exit': 990.0, 'strike': 1000, 'option_type': 'CE', 'entry_premium': 6.0,
            'exit_premium': 5.0, 'reason': 'ST stop', 'px_tol': 1.0, 'prem_tol': 0.06, **kw}


def test_one_side_out_and_the_other_still_in_is_a_difference():
    still = side(exit_time=None, exit_day=None, index_exit=None, exit_premium=None, reason=None, status='open')
    (x,) = soc.pair([side()], [still])
    assert x['status'] == 'differs' and x['diffs'][-1]['backtest'] == 'still open'


def test_tolerances_follow_the_stock():
    assert soc.pair([side(exit_premium=5.5)], [side()])[0]['status'] == 'fill'            # 0.5 of a ₹5 option is not "the same"
    assert soc.pair([side(index_exit=994.0)], [side()])[0]['status'] == 'differs'
    near = side(index_exit=994.0, exit_range=[989.0, 995.0])                                # traded there in that very minute
    assert soc.pair([near], [side()])[0]['status'] == 'fill'


def test_a_signal_turned_down_says_why(candles):
    r = {**row('5minute'), 'set': '1'}
    day = {'date': '2026-12-17', 'notes': {r['id']: '10:15 BUY not taken: bid–offer gap 14.0 % is above 10 %'}}
    live = soc.live_rows([], [], day, [r], '1', '2026-12-17')
    (x,) = soc.pair(live, [side(sid=r['id'], entry_time='10:20')])
    assert x['status'] == 'differs' and 'bid–offer' in x['live']['reason']


def test_a_set_sent_during_the_day_was_not_running_before_it(candles):
    r = row('5minute')
    d = traded_day(candles, r, sorted(set(candles.index.date))[70:])
    a = R.Algo({'ABC': candles}, [r])
    a.state['day'] = {}
    got = soc.compare(a.rows(), [], datetime(d.year, d.month, d.day, 16, 0),
                                      lambda s, since: candles[candles.index < pd.Timestamp(d)], lambda s: candles[candles.index.date == d],
                                      sent_at=f'{d} 15:30')
    assert got['rows'] and lvb.summary(got['rows'])['not_running'] == len(got['rows'])


def test_future_sessions_start_after_the_day():
    from datetime import date
    s = soc.future_sessions(date(2026, 12, 17))
    assert s[0] == date(2026, 12, 18) and s[-1] >= date(2026, 12, 17) + timedelta(days=110)


def test_a_carried_trade_the_backtest_did_not_take_is_not_explained_by_todays_reading(candles):
    """30 Dec 2026, AUBANK: bought 20 minutes into the backtest's own trade and sold the next morning. The page said "not
    touching", which was the 31st's reading."""
    r = {**row('5minute', rr=0), 'set': '1'}
    days = sorted(set(candles.index.date))
    d = traded_day(candles, r, days[70:-1])
    nxt = days[days.index(d) + 1]
    base = lambda s, since: candles[candles.index < pd.Timestamp(nxt)]
    view = soc.eng.View(base('', ''), candles[candles.index.date == nxt], '5minute', datetime(nxt.year, nxt.month, nxt.day, 16, 0))
    bt = soc.replay(r, view, str(d), str(d), datetime(d.year, d.month, d.day, 16, 0))[0]
    late = (datetime.strptime(bt['entry_time'][:16], '%Y-%m-%d %H:%M') + timedelta(minutes=1)).strftime('%H:%M')
    live = side(sid=r['id'], day=str(d), side=bt['direction'], entry_time=late, exit_time='09:15', exit_day=str(nxt), symbol='ABC 5m')
    got = soc.compare([r], [live], datetime(nxt.year, nxt.month, nxt.day, 16, 0), base, lambda s: candles[candles.index.date == nxt],
                      stacked={r['id']: 'not touching'})
    x = next(x for x in got['rows'] if x['live'])
    assert x['note'] == f"No backtest trade: it was still in its {bt['entry_time'][11:16]} {bt['direction']}"
