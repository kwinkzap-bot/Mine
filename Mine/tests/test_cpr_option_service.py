"""Trend page — the option leg behind each CPR Manual vs Chart trade.

Pure functions over bar lists with the fetchers injected, so no broker and
no create_app().
"""

import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from trading_app.service import cpr_option_service as svc
from route_app import build_route_app


def _minutes(start_hm, closes, step=1.0):
    """1-minute bars from `start_hm` with the given closes; each bar's range
    straddles its close by `step` so a level inside it is touched."""
    h, m = map(int, start_hm.split(':'))
    out = []
    for i, c in enumerate(closes):
        mins = h * 60 + m + i
        out.append({'time': f'{mins // 60:02d}:{mins % 60:02d}', 'open': c, 'high': c + step,
                    'low': c - step, 'close': c})
    return out


# ── contract naming ───────────────────────────────────────────────────────

def test_contract_is_atm_to_entry_and_calls_for_buys():
    days = [date(2026, 9, 14) + __import__('datetime').timedelta(days=i) for i in range(10)]
    c = svc.contract('NIFTY', date(2026, 9, 17), 'BUY', 23224.0, days)
    assert c == {'strike': 23200, 'option_type': 'CE', 'expiry': '2026-09-22'}   # Tuesday weekly
    p = svc.contract('NIFTY', date(2026, 9, 17), 'SELL', 23176.0, days)
    assert p['strike'] == 23200 and p['option_type'] == 'PE'
    assert svc.contract('NIFTY', date(2026, 9, 17), None, 23224.0, days) is None


def test_minute_setup_ends_the_five_minute_candle():
    assert svc.minute_setup(None) == '09:19'
    assert svc.minute_setup('10:30') == '10:34'


def test_bar_at_takes_the_last_bar_on_or_before():
    bars = _minutes('09:15', [1, 2, 3])
    assert svc.bar_at(bars, '09:16')['close'] == 2
    assert svc.bar_at(bars, '09:30')['close'] == 3          # a missing minute falls back
    assert svc.bar_at(bars, '09:00') is None
    assert svc.bar_at(bars, None) is None


def test_day_delta_is_the_slope_and_signed():
    spot = _minutes('09:15', [100 + i for i in range(30)])
    ce = _minutes('09:15', [10 + 0.5 * i for i in range(30)])
    pe = _minutes('09:15', [10 - 0.4 * i for i in range(30)])
    assert svc.day_delta(spot, ce) == pytest.approx(0.5)
    assert svc.day_delta(spot, pe) == pytest.approx(-0.4)
    assert svc.day_delta(spot[:5], ce[:5]) is None          # too few minutes


# ── the leg ───────────────────────────────────────────────────────────────

def _buy():
    return {'trade': 'BUY', 'entry': 110.0, 'target': 130.0, 'sl': 100.0, 'setup_time': None}


def _con():
    return {'strike': 23200, 'option_type': 'CE', 'expiry': '2026-09-22'}


def test_leg_prices_entry_and_the_level_that_closed_it_and_estimates_the_other():
    # 09:15..09:19 setup, spot rises 100 -> 140 one point a minute from 09:20.
    spot = _minutes('09:15', [100] * 5 + [100 + i for i in range(41)], step=0.4)
    opt = _minutes('09:15', [50] * 5 + [50 + 0.5 * i for i in range(41)])
    leg = svc.option_leg(_buy(), _con(), spot, opt, lot=65)
    assert leg['result'] == 'Target'
    # entry at spot 110 = 09:30 -> option close 55; target at spot 130 = 09:50 -> 65
    assert leg['entry_time'] == '09:30' and leg['entry'] == 55.0
    assert leg['exit_time'] == '09:50' and leg['exit'] == 65.0 and leg['target'] == 65.0
    assert leg['delta'] == pytest.approx(0.5)
    assert leg['sl'] == pytest.approx(55 + 0.5 * (100 - 110)) and leg['estimated'] == ['sl']
    assert leg['pnl'] == 10.0 and leg['pnl_lot'] == 550.0


def test_leg_books_the_stop_at_its_minute():
    # Rises 105 -> 112 (fills the 110 stop at 09:25), then falls through 100.
    path = [105] * 5 + [105 + i for i in range(8)] + [112 - i for i in range(1, 15)]
    spot = _minutes('09:15', path, step=0.4)
    opt = _minutes('09:15', [50 + 0.5 * (x - 105) for x in path])       # 0.5 delta on the same path
    leg = svc.option_leg(_buy(), _con(), spot, opt, lot=65)
    assert leg['result'] == 'SL' and leg['entry_time'] == '09:25' and leg['entry'] == 52.5   # spot 110 -> 52.5
    assert leg['sl'] == 47.5 and leg['estimated'] == ['target'] and leg['pnl'] == -5.0


def test_leg_squares_off_at_the_1515_open():
    # Fills, then drifts: neither level reached by 15:15.
    n = (15 * 60 + 25) - (9 * 60 + 15) + 1
    spot = _minutes('09:15', [100] * 5 + [110 + (i % 3) for i in range(n - 5)], step=0.5)
    opt = _minutes('09:15', [50] * 5 + [55 + 0.2 * (i % 3) for i in range(n - 5)])
    leg = svc.option_leg(_buy(), _con(), spot, opt, lot=65)
    assert leg['result'] == 'EOD' and leg['exit_time'] == '15:15'
    sq = next(b for b in opt if b['time'] == '15:15')
    assert leg['exit'] == sq['open'] and sorted(leg['estimated']) == ['sl', 'target']


def test_leg_without_fill_or_bars_carries_no_prices():
    spot = _minutes('09:15', [100] * 40)                    # never reaches 110
    opt = _minutes('09:15', [50] * 40)
    leg = svc.option_leg(_buy(), _con(), spot, opt, lot=65)
    assert leg['result'] == 'No fill' and leg['entry'] is None and leg['pnl'] is None
    assert svc.option_leg(_buy(), _con(), spot, [], 65)['error'] == 'no option bars'
    assert svc.option_leg(_buy(), _con(), [], opt, 65)['error'] == 'no 1-minute index bars'


def test_legs_for_keys_by_date_and_tallies(monkeypatch):
    spot_day = _minutes('09:15', [100] * 5 + [100 + i for i in range(41)], step=0.4)
    opt_day = _minutes('09:15', [50] * 5 + [50 + 0.5 * i for i in range(41)])
    rows = [{'date': '2026-09-17', 'trades': [{'manual': _buy()}]},
            {'date': '2026-09-16', 'trades': [{'manual': _buy()}]}]
    days = [date(2026, 9, 14 + i) for i in range(10)]
    seen = []

    def fetch(con, day):
        seen.append((con['strike'], con['option_type'], con['expiry'], day))
        return opt_day if day == date(2026, 9, 17) else []

    out = svc.legs_for('NIFTY', rows, days, {'2026-09-17': spot_day, '2026-09-16': spot_day}, fetch)
    assert seen == [(100, 'CE', '2026-09-22', date(2026, 9, 17)), (100, 'CE', '2026-09-22', date(2026, 9, 16))]
    assert out['legs']['2026-09-17'][0]['pnl'] == 10.0
    assert out['legs']['2026-09-16'][0]['error'] == 'no option bars'
    assert out['summary'] == {'pnl': 10.0, 'pnl_lot': 550.0, 'lot': 65, 'trades': 1, 'wins': 1, 'missing': 1}


# ── picking a strike by premium ───────────────────────────────────────────

def _ladder(prices_by_strike, entry_time='09:30'):
    """A fetcher serving a flat premium per strike at every minute, and the
    list of strikes it was asked for."""
    asked = []

    def fetch(con, day):
        asked.append(con['strike'])
        px = prices_by_strike.get(con['strike'])
        return _minutes('09:15', [px] * 30) if px is not None else []
    return fetch, asked


def test_pick_strike_walks_itm_to_the_nearest_premium():
    # CALL ladder: ATM 23200 = 120, every 50 lower adds ~35.
    ladder = {23200: 120, 23150: 155, 23100: 190, 23050: 226, 23000: 262, 22950: 300, 22900: 340}
    fetch, asked = _ladder(ladder)
    con = {'strike': 23200, 'option_type': 'CE', 'expiry': '2026-09-22'}
    c, bars, looked = svc.pick_strike('NIFTY', con, date(2026, 9, 17), '09:30', 250, fetch)
    assert c['strike'] == 23000 and bars[0]['close'] == 262        # 262 is nearer 250 than 226
    assert looked == len(set(asked)) and looked <= 4                # one jump, then a step or two
    assert asked[0] == 23200                                        # the ATM first


def test_pick_strike_walks_otm_when_the_target_is_below_atm():
    ladder = {23200: 180, 23250: 150, 23300: 122, 23350: 98}
    fetch, asked = _ladder(ladder)
    con = {'strike': 23200, 'option_type': 'CE', 'expiry': '2026-09-22'}
    c, _, _ = svc.pick_strike('NIFTY', con, date(2026, 9, 17), '09:30', 150, fetch)
    assert c['strike'] == 23250


def test_pick_strike_goes_up_the_ladder_for_a_put():
    ladder = {23200: 130, 23250: 165, 23300: 200, 23350: 238}
    fetch, asked = _ladder(ladder)
    con = {'strike': 23200, 'option_type': 'PE', 'expiry': '2026-09-22'}
    c, _, _ = svc.pick_strike('NIFTY', con, date(2026, 9, 17), '09:30', 200, fetch)
    assert c['strike'] == 23300


def test_an_intrabar_entry_picks_its_strike_on_the_minutes_mid_it_is_priced_at():
    """3 Nov 2026, Mine #15 (≈250 PE, break inside 12:19, Kite minutes): on the closes 23850 (226.55)
    edges 23900 (274.8); on the open/close mids the entry is booked at, 23900 (269.5) is nearer than
    23850 (221.2) — and 23900 PE is what live bought at the break."""
    oc = {23650: (40.0, 44.0), 23700: (70.0, 76.0), 23750: (110.0, 118.0), 23800: (169.0, 179.6),
          23850: (215.9, 226.55), 23900: (264.25, 274.8), 23950: (313.65, 322.65), 24000: (362.0, 371.0)}

    def fetch(con, day):
        o, c = oc[con['strike']]
        return [{'time': '12:19', 'open': o, 'high': max(o, c), 'low': min(o, c), 'close': c}]
    con = {'strike': 23650, 'option_type': 'PE', 'expiry': '2026-11-03'}
    on_close, _, _ = svc.pick_strike('NIFTY', con, date(2026, 11, 3), '12:19', 250, fetch)
    on_mid, _, _ = svc.pick_strike('NIFTY', con, date(2026, 11, 3), '12:19', 250, fetch, mid=True)
    assert on_close['strike'] == 23850 and on_mid['strike'] == 23900


def test_a_wick_entry_picks_its_strike_where_the_index_crossed():
    """2 Dec 2026, ST Touch Break 2 (≈250 PE, 14:05): NIFTY 25,596.85 → 25,597.3 → dip to 25,590.8 →
    25,594.55 against a 25,590.85 level, so the PE was bought at its high. On the mids 25750 (262.3)
    edges 25700 (234.25); on the path the leg is priced at, 25700 (236.2) beats 25750 (264.8) — the
    strike live bought."""
    bars = {25650: (206.9, 209.65, 205.7, 208.05), 25700: (234.0, 236.2, 232.15, 234.5),
            25750: (261.55, 264.85, 260.3, 263.05), 25800: (292.45, 295.0, 290.85, 293.0)}

    def fetch(con, day):
        o, h, l, c = bars[con['strike']]
        return [{'time': '14:05', 'open': o, 'high': h, 'low': l, 'close': c}]
    path = {'seg': 1, 'frac': (25590.85 - 25597.3) / (25590.8 - 25597.3), 'first': 'high'}
    con = {'strike': 25650, 'option_type': 'PE', 'expiry': '2026-12-08'}
    on_mid, _, _ = svc.pick_strike('NIFTY', con, date(2026, 12, 2), '14:05', 250, fetch, mid=True)
    on_path, _, _ = svc.pick_strike('NIFTY', con, date(2026, 12, 2), '14:05', 250, fetch, mid=True, path=path)
    assert on_mid['strike'] == 25750 and on_path['strike'] == 25700


def test_pick_strike_keeps_the_atm_when_nothing_priced():
    fetch, _ = _ladder({})
    con = {'strike': 23200, 'option_type': 'CE', 'expiry': '2026-09-22'}
    c, bars, looked = svc.pick_strike('NIFTY', con, date(2026, 9, 17), '09:30', 250, fetch)
    assert c == con and bars == [] and looked == 1


def test_legs_for_with_a_premium_uses_the_picked_strike():
    spot_day = _minutes('09:15', [100] * 5 + [100 + i for i in range(41)], step=0.4)
    rows = [{'date': '2026-09-17', 'trades': [{'manual': _buy()}]}]
    days = [date(2026, 9, 14 + i) for i in range(10)]
    ladder = {100: 50, 50: 85, 0: 120, -50: 155, -100: 190, -150: 226, -200: 262}   # entry 110 -> ATM 100

    def fetch(con, day):
        px = ladder.get(con['strike'])
        return _minutes('09:15', [px] * 50) if px is not None else []

    out = svc.legs_for('NIFTY', rows, days, {'2026-09-17': spot_day}, fetch, premium=250)
    leg = out['legs']['2026-09-17'][0]
    assert leg['atm'] == 100 and leg['strike'] == -200 and leg['entry'] == 262
    assert out['premium'] == 250


# ── the route ─────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def test_options_route_serves_the_legs(client, monkeypatch):
    calls = []
    monkeypatch.setattr(svc, 'options', lambda symbol, premium=None, year=None: (calls.append((premium, year)) or
                        {'success': True, 'symbol': symbol, 'legs': {}, 'premium': premium}))
    body = client.get('/api/trend/cpr-backtest/options?symbol=nifty').get_json()
    assert body['success'] and body['symbol'] == 'NIFTY' and body['premium'] is None
    body = client.get('/api/trend/cpr-backtest/options?symbol=nifty&premium=250').get_json()
    assert body['premium'] == 250.0 and calls == [(None, None), (250.0, None)]
    client.get('/api/trend/cpr-backtest/options?symbol=nifty&year=2025')
    assert calls[-1] == (None, '2025')                                      # the year on screen is the only one priced
    assert client.get('/api/trend/cpr-backtest/options?year=25').status_code == 400
    assert client.get('/api/trend/cpr-backtest/options?premium=175').status_code == 400
    assert client.get('/api/trend/cpr-backtest/options?premium=abc').status_code == 400


def test_options_route_401s_without_breeze(client, monkeypatch):
    def boom(symbol, premium=None, year=None):
        raise svc.OptionDataUnavailable('login')
    monkeypatch.setattr(svc, 'options', boom)
    r = client.get('/api/trend/cpr-backtest/options')
    assert r.status_code == 401 and r.get_json()['icici_required'] is True


# ── crossing_minute: where an option leg is priced ───────────────────────
# A ΔX trade is decided on 5-minute bars but its option is priced on 1-minute
# candles. Pricing at the BAR STAMP buys before the breakout that triggered the
# entry and sells before the hit that ended it — both errors flatter the option,
# and over a few hundred trades they turned a +917 index-point set into +1,818
# premium points. These pin the minute down.

def _mins(*rows):
    return [{'time': t, 'low': lo, 'high': hi} for t, lo, hi in rows]


def test_crossing_minute_is_when_the_price_was_actually_traded():
    minutes = _mins(('12:30', 100, 101), ('12:31', 101, 103), ('12:32', 102, 107),
                    ('12:33', 105, 106), ('12:34', 104, 108))
    # The level 106 is first touched at 12:32, not at the bar's stamp.
    assert svc.crossing_minute(minutes, '12:30', 5, 106) == '12:32'


def test_crossing_minute_falls_back_to_the_bars_last_minute():
    """A close-based exit — the 15:15 cut-off, a session end — never 'touches'
    a level inside the bar, and belongs at the end of it, not the start."""
    minutes = _mins(('15:10', 100, 101), ('15:11', 100, 101), ('15:14', 100, 101))
    assert svc.crossing_minute(minutes, '15:10', 5, 999) == '15:14'


def test_crossing_minute_stays_inside_its_own_bar():
    """The search must not run on into the next bar's minutes."""
    minutes = _mins(('12:30', 100, 101), ('12:34', 100, 101),
                    ('12:35', 100, 200), ('12:36', 100, 200))
    assert svc.crossing_minute(minutes, '12:30', 5, 150) == '12:34'   # not 12:35


def test_crossing_minute_without_minutes_is_the_bar_stamp():
    """No 1-minute path (no provider) must leave the old behaviour, not crash."""
    assert svc.crossing_minute([], '12:30', 5, 106) == '12:30'
    assert svc.crossing_minute([], None, 5, 106) is None


def test_a_locked_leg_prices_its_target_where_it_was_reached_and_its_exit_later():
    """13 Oct 2026: target 22,610 closed through at 14:30, ridden to 15:15 —
    the leg's Target is the 14:30 premium, its exit the 15:15 one."""
    from trading_app.service import cpr_option_service as ops
    tm = {'trade': 'BUY', 'entry': 22522.0, 'target': 22610.0, 'sl': 22463.0, 'setup_time': '09:35'}
    bar = lambda t, c: {'time': t, 'open': c, 'high': c, 'low': c, 'close': c}
    spot = [bar('09:40', 22525.0), bar('14:30', 22634.0), bar('15:15', 22702.0)]
    opt = [bar('09:40', 201.95), bar('14:30', 290.0), dict(bar('15:15', 364.25), close=366.0)]
    sim = {'result': 'Target', 'entry_time': '09:40', 'target_time': '14:30', 'exit_time': '15:15', 'pnl': 180.05}
    leg = ops.option_leg(tm, {'strike': 22350, 'option_type': 'CE'}, spot, opt, 65, sim)
    assert leg['target_time'] == '14:30' and leg['target'] == 290.0
    assert leg['exit'] == 364.25 and leg['pnl'] == round(364.25 - 201.95, 2)


def test_a_derived_expiry_past_the_last_session_is_replaced_by_the_exchanges_listed_one(monkeypatch):
    """2026-10-20 was derived as the weekly expiry; Dussehra shut the exchange and the
    listed one was Mon 19 Oct. Nothing after the last session can be snapped for a holiday."""
    from datetime import date
    from trading_app.service import cpr_option_service as svc
    days = [date(2026, 10, d) for d in (13, 14, 15, 16, 19)]
    monkeypatch.setattr(svc, '_live_expiry', lambda symbol, day: date(2026, 10, 19))
    con = svc.contract('NIFTY', date(2026, 10, 14), 'SELL', 22700.0, days)
    assert con['expiry'] == '2026-10-19'
    monkeypatch.setattr(svc, '_live_expiry', lambda symbol, day: None)      # no list: the derived date stands
    assert svc.contract('NIFTY', date(2026, 10, 14), 'SELL', 22700.0, days)['expiry'] == '2026-10-20'
    settled = svc.contract('NIFTY', date(2026, 10, 12), 'SELL', 22700.0, days)   # before the last session: never asked
    assert settled['expiry'] == '2026-10-13'


def test_premium_stop_sits_on_the_005_tick_rounded_up():
    """Quantman's export: a 13 % stop on 244.85 fills at 213.05 (213.0195 up to the tick),
    251.95 at 219.2, and a trail step lands on the tick too (237.5 -> 0.97 x = 230.4)."""
    from trading_app.service.cpr_option_service import _premium_stop
    bar = lambda lo: [{'time': '09:19', 'open': 250.0, 'high': 250.0, 'low': lo, 'close': lo}]
    assert _premium_stop(bar(200), 244.85, '09:18', '15:14', 13, 15, 10)['price'] == 213.05
    assert _premium_stop(bar(200), 251.95, '09:18', '15:14', 13, 15, 10)['price'] == 219.2
    rise = [{'time': '09:19', 'open': 237.5, 'high': 275.0, 'low': 237.0, 'close': 270.0},
            {'time': '09:20', 'open': 250.0, 'high': 250.0, 'low': 200.0, 'close': 205.0}]
    hit = _premium_stop(rise, 237.5, '09:18', '15:14', 13, 15, 10)
    assert hit['price'] == 230.4 and hit['kind'] == 'Trailing SL'


def test_banknifty_monthly_ran_on_wednesday_through_2024():
    """Mar-Dec 2024 BANKNIFTY's monthly expired on the last Wednesday; NSE's Thursday either side."""
    from datetime import date, timedelta
    from trading_app.service import cpr_option_service as cos
    days = [date(2023, 12, 1) + timedelta(n) for n in range(450)]
    days = [d for d in days if d.weekday() < 5 and d != date(2024, 12, 25)]
    exp = lambda d: cos.contract('BANKNIFTY', date.fromisoformat(d), 'BUY', 48000, days)['expiry']  # noqa: E731
    assert exp('2024-02-20') == '2024-02-29'          # Thursday, before the switch
    assert exp('2024-03-05') == '2024-03-27'          # Wednesday
    assert exp('2024-05-10') == '2024-05-29'
    assert exp('2024-12-10') == '2024-12-24'          # 25 Dec a holiday: snapped to the Tuesday
    assert exp('2024-12-27') == '2025-01-30'          # held into January's Thursday regime
    assert cos.contract('NIFTY', date(2024, 5, 10), 'BUY', 22000, days)['expiry'] == '2024-05-16'


# ── the store's last session may be a part session ─────────────────────────

def _spot_from_store(monkeypatch, last_bar):
    """_spot_minutes for 2026-11-04 on a store ending that day at ``last_bar``."""
    import pandas as pd
    from trading_app.Backtest import minute_candle_store as store
    from trading_app.service import multichart_service as mc
    idx = pd.date_range('2026-11-04 09:15', f'2026-11-04 {last_bar}', freq='min')
    frame = pd.DataFrame({'open': 100.0, 'high': 100.1, 'low': 99.9, 'close': 100.0, 'volume': 0.0}, index=idx)
    whole = pd.date_range('2026-11-04 09:15', '2026-11-04 15:29', freq='min')
    calls = []

    class Chain:
        def historical_data(self, symbol, from_date, to_date, interval, **kw):
            calls.append((from_date, to_date, interval))
            return [{'date': t.to_pydatetime(), 'open': 100.0, 'high': 100.1, 'low': 99.9,
                     'close': 100.0, 'volume': 0.0} for t in whole]

    monkeypatch.setattr(store, '_load_disk', lambda key: {'df': frame})
    monkeypatch.setattr(mc, 'algo_provider', lambda *a, **k: Chain())
    monkeypatch.setattr(mc, 'resolve_symbol', lambda s: s)
    return calls, svc._spot_minutes('TESTSYM', date(2026, 11, 4), date(2026, 11, 4))['2026-11-04']


def test_index_minutes_are_read_through_a_store_that_stops_mid_session(monkeypatch):
    calls, bars = _spot_from_store(monkeypatch, '10:46')
    assert len(calls) == 1 and calls[0][2] == 'minute'
    assert bars[-1]['time'] == '15:29'


def test_index_minutes_cost_no_request_when_the_store_holds_the_close(monkeypatch):
    calls, bars = _spot_from_store(monkeypatch, '15:29')
    assert calls == [] and bars[-1]['time'] == '15:29'


def test_option_priced_from_moves_sensex_to_its_first_priceable_session():
    """SENSEX options have no Breeze candles before mid-2024: a 2020 start would rank a board on
    2020-26 index trades and price only the 2024-26 ones (2026-12-06)."""
    from trading_app.service import cpr_option_service as cos
    assert cos.option_priced_from('SENSEX', '2020-01-01') == '2024-05-27'
    assert cos.option_priced_from('sensex', '2025-03-01') == '2025-03-01'
    assert cos.option_priced_from('NIFTY', '2020-01-01') == '2020-01-01'
