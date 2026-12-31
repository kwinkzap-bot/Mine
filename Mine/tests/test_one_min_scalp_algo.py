"""⚡ 1-Min Scalping live: the thread books the backtest's trades, the short's orders on a made-up broker, settings, routes, the tab."""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import one_min_scalp_replay as R  # noqa: E402
import test_stock_option_algo as T  # noqa: E402
from route_app import build_route_app  # noqa: E402
from test_one_min_scalp_engine import WED, bars, day  # noqa: E402
from trading_app.algo.one_min_scalp import one_min_scalp_algo as sc  # noqa: E402
from trading_app.Backtest import one_min_scalp_engine as ose  # noqa: E402
from trading_app.service.one_min_scalp_set import ROWS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
Z1 = {'instance': 1, 'type': 'zerodha', 'lots': 2, 'active': True, 'tradable': True, 'why': None, 'name': 'Z1'}
NOTHING = pd.DataFrame({k: [1.0] for k in ('open', 'high', 'low', 'close')}, index=pd.DatetimeIndex(['2026-11-03 15:29']))


@pytest.fixture(autouse=True)
def plain(monkeypatch, tmp_path):
    monkeypatch.setattr(sc, 'STATE_FILE', str(tmp_path / 'state.json'))
    monkeypatch.setattr(sc, 'HISTORY_FILE', str(tmp_path / 'history.json'))
    monkeypatch.setattr(sc, 'settings', lambda u: dict(sc.DEFAULTS))
    monkeypatch.setattr(sc, 'accounts', lambda u: [])
    monkeypatch.setattr('trading_app.app.utils.event_blackout.blocked', lambda *a: None)


DIP = dict(close=25020.0, rsi_30=39)                               # sold at 09:46


def make(option, cls=R.Algo, row=ROWS[0], **kw):
    d = day(**{**DIP, **kw})
    return cls(NOTHING, {WED: d}, option if callable(option) else lambda c, when: option, [row], seed=False)


def go(option, cls=R.Algo, **kw):
    a = make(option, cls, **kw)
    R.run(a, [WED])
    return a


def at(a, hhmm, sec=2):
    a.now = datetime(WED.year, WED.month, WED.day, int(hhmm[:2]), int(hhmm[3:]), sec, tzinfo=R.IST)
    a.tick(a.now)


@pytest.mark.parametrize('legs, price, why, when', [
    ([(60, 125)], 125, 'Stop', '10:15'),
    ([(60, 70), (90, 97)], 97, 'Trailing stop', '10:45'),          # 15 % made: 20 behind the low of 70
    ([(60, 84), (90, 101)], 101, 'Stop at cost', '10:45'),
    ([], 100, 'Square-off', '15:24')])
def test_the_ways_out(legs, price, why, when):
    a = go(bars(*legs))
    t, = a.booked
    assert (t['result'], t['exit_time'][11:16], t['entry_premium']) == (why, when, 100)
    assert abs(t['exit_premium'] - price) <= 1.5 and t['pnl'] == pytest.approx((100 - t['exit_premium']) * 10) and t['net'] == t['pnl'] - 103
    assert (t['option_type'], t['strike'], t['entry_time'][11:16], t['side']) == ('PE', 25100, '09:46', 'SELL') and not a.state['positions']


def test_sensex_has_a_target_and_waits_after_a_loss():
    df = NOTHING
    d = day(close=80020.0, sma=80000.0, rsi_30=39, rsi_62=39, rsi_80=39)
    d.symbol = 'SENSEX'
    a = R.Algo(df, {WED: d}, lambda c, when: bars((60, 125), (100, 30)), [ROWS[1]], seed=False)
    R.run(a, [WED])
    assert [(t['entry_time'][11:16], t['result']) for t in a.booked] == [('09:46', 'Stop'), ('10:36', 'Target')]        # not the 10:17 signal
    assert a.booked[0]['strike'] == 80300


def test_random_days_trade_as_the_backtest():
    """Entries, options and reasons equal BACKTEST's on noisy prices (a stop is found inside its minute, so minutes are equal too)."""
    for n in range(6):
        g = np.random.default_rng(n)
        d = day(close=25020)
        d.rsi[:] = g.uniform(25, 75, ose.N_MIN)
        d.sma[:] = np.where(np.arange(ose.N_MIN) // 40 % 2, 24990, 25060)
        c = 150 + np.cumsum(g.normal(0, 2.5, ose.N_MIN))
        o = np.concatenate(([150], c[:-1]))
        b = np.maximum(np.array([o, np.maximum(o, c) + 1, np.minimum(o, c) - 1, c]).round(2), 5)
        want = ose.run_day(d, ROWS[0]['params'], lambda con, when: b)[0]
        a = R.Algo(NOTHING, {WED: d}, lambda con, when: b, [ROWS[0]], seed=False)
        R.run(a, [WED], secs=(2, 14, 32, 52))
        assert [(t['entry_time'][11:16], t['option_type'], t['exit_reason'], t['exit_time'][11:16]) for t in want] == \
            [(t['entry_time'][11:16], t['option_type'], t['result'], t['exit_time'][11:16]) for t in a.booked] and want


def test_level_now_is_exit_of_minute_by_minute():
    hit = 0
    for n in range(200):
        g = np.random.default_rng(n)
        c = 100 + np.cumsum(g.normal(0, 2, ose.N_MIN))
        o = np.concatenate(([100], c[:-1]))
        b = np.maximum(np.array([o, np.maximum(o, c) + .5, np.minimum(o, c) - .5, c]), 1)
        p = {**ROWS[n % 2]['params'], 'max_loss_pts': (0, 12)[n // 2 % 2], 'trail_pct': (0, 20)[n // 4 % 2]}
        want = ose.exit_of(b, 15, 100.0, p['sl_pct'], p['target_pct'], p['lock_pct'], 369, p['trail_pct'], p['max_loss_pts'])
        low = None
        for m in range(15, 369):
            stop, why, target = ose.level_now(100.0, p, p['max_loss_pts'], low)
            if b[1, m] >= stop or (target and b[2, m] <= target):
                assert (m, why if b[1, m] >= stop else 'Target') == (want[0], want[2])
                hit += 1
                break
            low = min(b[2, m], low if low is not None else 1e9)
        else:
            assert want[2] == 'Square-off'
    assert hit > 100


def test_a_touch_between_two_polls_is_found_in_the_closed_minute():
    b = bars()
    b[1, 40] = 121                                                 # up and back inside 09:55
    a = make(b)
    for m in ('09:46', '09:47', '09:55', '09:56'):
        at(a, m)
    assert a.booked[0]['result'] == 'Stop' and a.booked[0]['exit_time'][11:16] == '09:56'


def test_late_wide_blocked_and_too_early_signals_sell_nothing(monkeypatch):
    a = make(bars())
    at(a, '09:46', 55)
    assert not a.state['positions'] and any('late' in x[1] for x in a.alerts)
    a = make(bars())
    a._quote = lambda key: {'last_price': 100, 'depth': {'buy': [{'price': 90, 'quantity': 999}], 'sell': [{'price': 110, 'quantity': 999}]}}
    for s in (2, 4, 6):
        at(a, '09:46', s)
    x, = a.state['day']['signals']
    assert not a.state['positions'] and x['status'] == 'missed' and 'gap 20' in x['why']
    del a._quote
    at(a, '09:46', 9)
    assert a.state['positions'] and a.state['day']['signals'][0]['status'] == 'sold'                                       # the book came back in time
    monkeypatch.setattr('trading_app.app.utils.event_blackout.blocked', lambda now, who: 'RBI policy')
    a = go(bars())
    assert not a.booked and a.state['day']['signals'][0]['why'] == 'RBI policy'


def test_no_earlier_candles_no_sale():
    a = make(bars())

    def none(symbol, when):
        raise sc.NotReady('not complete')
    a._before = none
    at(a, '09:46')
    assert not a.state['positions'] and any('no earlier candles' in x[1] for x in a.alerts)


# ── live orders, against a made-up broker ──

class Live(R.Algo):
    fill, extra = (), 0

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fills, self.orders, self.net, self.sent, self.book_ok = list(self.fill), {}, {}, [], True

    _save_state = sc.OneMinScalpAlgo._save_state
    _find_order, _cancel, _order_state, _broker_nets = T.Broker._find_order, T.Broker._cancel, T.Broker._order_state, T.Broker._broker_nets

    def _send_order(self, inst, symbol, tsym, action, qty, price, tag):
        assert sc.load_state()['positions'], 'the order must be on disk before it is sent'
        how = self.fills.pop(0) if self.fills else 1
        oid, done = f'O{len(self.orders) + 1}', 0 if how in ('reject', 'stuck') else 20 if how == 'lost' else int(qty * how)
        self.orders[oid] = {'tag': tag, 'how': how, 'done': done, 'px': price, 'cancelled': False, 'qty': qty}
        self.net[tsym] = self.net.get(tsym, 0) + (done if action == 'BUY' else -done)
        self.sent.append((action, qty, price))
        return {'success': False, 'error': 'timed out'} if how == 'lost' else {'success': True, 'order_id': oid}


def broker(*fill):
    return type('L', (Live,), {'fill': fill})


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(sc, 'settings', lambda u: {**sc.DEFAULTS, 'mode': 'live'})
    monkeypatch.setattr(sc, 'accounts', lambda u: [Z1])
    monkeypatch.setattr(sc.so, '_REFUSED_SECS', 0)


def test_live_round_trip_sells_first_and_buys_back_a_little_over_the_offer(live):
    a = go(bars(), Live)
    t, = a.booked
    assert a.sent == [('SELL', 20, 100), ('BUY', 20, 101)] and not any(a.net.values()) and t['mode'] == 'live' and t['pnl'] == -20
    assert t['legs']['1']['entry'] == 100 and t['legs']['1']['qty'] == 20 and a.PRODUCT == 'MIS'


@pytest.mark.parametrize('fill, orders', [((1, 'reject', 'reject', 1), 'SBBB'), ((.5, .5, 1), None), ((1, .5, 1), 'SBB'), ((1, 0, 1), 'SBB'), (('lost', 1), 'SB')])
def test_whatever_the_broker_does_the_short_ends_flat(live, fill, orders):
    a = go(bars((60, 125)), broker(*fill))
    assert not any(a.net.values()) and not a.state['positions'] and len(a.booked) == 1
    assert orders is None or ''.join(s[0][0] for s in a.sent) == orders


def test_a_rejected_sale_is_said_once_and_not_tried_again_on_that_candle(live):
    a = go(bars(), broker('reject'))
    assert len(a.sent) == 1 and not a.booked and a.state['day']['signals'][0]['status'] == 'missed'


def test_a_buy_back_is_not_held_to_its_first_price(live):
    """The offer runs away while the first tries do not fill: a buy to OPEN would give up at +3 %, this one goes on."""
    b = bars((60, 125), (61, 160))
    a = go(b, broker(1, 0, 0, 0, 0))
    assert not any(a.net.values()) and len(a.booked) == 1


def test_an_order_the_broker_never_answers_for_is_not_doubled(live):
    a = go(bars((60, 125)), broker(1, 'stuck'))
    assert [s[0] for s in a.sent] == ['SELL', 'BUY'] and a.state['positions'] and any('order unknown' in x[1] for x in a.alerts)


def test_closed_by_hand_is_not_bought_into_a_long(live, monkeypatch):
    a = make(bars((60, 125)), Live)
    monkeypatch.setattr(sc.so._time, 'time', lambda: a.now.timestamp())             # the second reading must come seconds later
    for m in range(46, 60):
        at(a, f'09:{m}')
    a.net = {k: 0 for k in a.net}
    R.run(a, [WED])
    assert [s[0] for s in a.sent] == ['SELL'] and a.booked[0]['legs']['1']['unconfirmed']


def test_a_live_short_is_bought_back_after_the_tab_goes_to_paper_or_stops(live, monkeypatch):
    a = make(bars(), Live)
    at(a, '09:46')
    assert a.state['positions']
    monkeypatch.setattr(sc, 'settings', lambda u: {**sc.DEFAULTS, 'enabled': False})
    monkeypatch.setattr(sc, 'accounts', lambda u: [])
    R.run(a, [WED])
    assert a.sent[-1][0] == 'BUY' and not any(a.net.values()) and not a.state['positions']


def test_after_a_restart_the_saved_short_is_managed(live):
    a = make(bars((60, 70), (90, 97)), Live)
    for m in range(46, 60):
        at(a, f'09:{m}')
    b = make(bars((60, 70), (90, 97)), Live)
    b.state, b.net, b.orders, b.cons = sc.load_state(), a.net, a.orders, a.cons
    R.run(b, [WED])
    assert [s[0] for s in b.sent] == ['BUY'] and b.booked[0]['result'] == 'Trailing stop' and not any(b.net.values())


def test_a_short_left_from_another_day_is_closed_at_the_open(live):
    a = make(bars(), Live)
    at(a, '09:46')
    p, = a.state['positions'].values()
    p['entry_time'] = '2026-11-03 09:46:02'
    a.now = datetime(2026, 11, 4, 9, 47, 5, tzinfo=R.IST)
    a.tick(a.now)
    assert a.booked[0]['result'] == 'Not closed that day' and not any(a.net.values())


def test_square_off_button(live):
    a = make(bars(), Live)
    at(a, '09:46')
    assert a.request_square_off(None, '1') == 1
    at(a, '09:47')
    assert a.booked[0]['result'] == 'Manual'


def test_the_expiries_are_the_backtests():
    a = sc.OneMinScalpAlgo('x')
    listed = [{'expiry': date(2026, 12, d)} for d in (1, 8, 15, 22)]
    get = lambda d: tuple(a._expiries('NIFTY', d, listed)[s].day for s in ('PE', 'CE'))
    assert get(date(2026, 12, 2)) == (8, 8) and get(date(2026, 12, 4)) == (15, 8) and get(date(2026, 12, 7)) == (15, 15)
    with pytest.raises(sc.NotReady):
        a._expiries('NIFTY', date(2026, 12, 18), listed)


# ── settings, rows, routes, page ──

def test_live_needs_an_account(monkeypatch):
    monkeypatch.setattr(sc, 'settings', lambda u: {**sc.DEFAULTS, 'mode': 'live'})
    assert sc.mode('x') == 'paper'
    monkeypatch.setattr(sc, 'accounts', lambda u: [Z1])
    assert sc.mode('x') == 'live'


def test_settings_use_their_own_flags():
    assert sc.clean_settings({'broker': 1, 'active': True, 'lots': 2}) == {'BROKER_1_SCP_ACTIVE': 'true', 'BROKER_1_SCP_LOTS': '2'}
    assert sc.clean_settings({'mode': 'live'}) == {'SCP_MODE': 'live'} and sc.clean_settings({'lots': 3}) == {'SCP_LOTS': '3'}
    with pytest.raises(ValueError):
        sc.clean_settings({'lots': 99})


def test_the_rows_are_backtest_settings_the_thread_supports():
    from trading_app.app.utils import event_blackout as eb
    for r in ROWS:
        p = r['params']
        assert set(p) <= set(ose.DEFAULTS) and p['action'] == 'sell' and p['expiry_rule'] == 'video' and not p['vix_mins']         # VIX is not read live
        assert p['square_off'] <= '15:24'                          # Zerodha closes MIS from 15:25
    assert eb.group_of('Scalp') == 'scp' and 'scp' in dict(eb.GROUPS)


def test_an_unreadable_state_file_raises_instead_of_forgetting_a_short():
    Path(sc.STATE_FILE).write_text('{"positions": {')
    with pytest.raises(ValueError):
        sc.load_state()


def test_routes_and_the_tabs_script(monkeypatch):
    monkeypatch.setattr(sc, 'ensure_running', lambda *a, **k: False)
    from trading_app.app.utils.user_env import UserEnvManager
    saved = {}
    monkeypatch.setattr(UserEnvManager, 'save_user_vars', staticmethod(lambda u, d: saved.update(d) or True))
    app = build_route_app()
    app.secret_key = 't'
    c, url = app.test_client(), '/api/algo/one-min-scalp/'
    assert c.get(url + 'status').status_code == 401
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'T'
    a = make(bars((40, 90)))
    for m in ('09:46', '09:56'):
        at(a, m)
    a.state['day'].update(date=date.today().isoformat())
    sc.so._write_json(sc.STATE_FILE, a.state)
    d = c.get(url + 'status').get_json()
    p, = d['positions']
    assert d['success'] and d['mode'] == 'paper' and [r['id'] for r in d['rows']] == ['NIFTY', 'SENSEX'] and p['entry_premium'] == 100 and p['pnl'] == 100 and p['legs'][0]['held'] == -10
    post = lambda path, **b: c.post(url + path, json=b)
    assert post('settings', lots=2).status_code == 200 and saved == {'SCP_LOTS': '2'} and post('settings', mode='x').status_code == 400
    assert '1 open' in post('stop').get_json()['message'] and saved['SCP_ENABLED'] == 'false'
    assert post('start').status_code == 200 and post('square-off', all=True).status_code == 400          # not running
    sc.so._write_json(sc.HISTORY_FILE, go(bars((60, 125))).booked)
    t, = c.get(url + 'history').get_json()['trades']
    defs = c.get('/api/algo/backtest-defs/scp').get_json()
    assert [x['body']['square_off'] for x in defs['rows']] == ['15:24', '15:24']
    from trading_app.app.routes import api
    with app.test_request_context(json={**defs['rows'][1]['body'], 'symbol': 'SENSEX', 'start_date': '2026-01-01'}):
        q, err = api._msc_request()
    assert err is None and {k: q['params'][k] for k in ROWS[1]['params']} == ROWS[1]['params']
    if not shutil.which('node'):
        return
    js = (ROOT / 'static/js/algo_scalp.js').read_text(encoding='utf-8')
    d['signals'] = [{'symbol': 'SENSEX', 'candle': '10:00', 'side': 'CE', 'strike': None, 'status': 'none', 'why': 'RBI'}, {'symbol': 'NIFTY', 'candle': '09:45', 'side': 'PE', 'strike': 1, 'status': 'sold', 'why': 'x'}]
    code = f'''const _soN = v => String(v), _stbbCharges = n => 103 * n, _activeDoneRow = (s, d) => d;
{js}
const d = {json.dumps(d)}, t = {json.dumps(t)}, src = {{ label: 'S' }};
console.log(JSON.stringify([_scpTodayRows(d, [t], '2026-11-04').map(r => [r.symbol, r.side, r.status, r.net]), _scpOpen(src, d).map(r => [r.direction, r.pnl, r.capital]), _scpDone(src, t).map(r => [r.direction, r.gross > 0, r.pts > 0])]))'''
    rows, op, done = json.loads(subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True).stdout)
    assert [r[:3] for r in rows] == [['NIFTY', 'Long', 'open'], ['NIFTY', 'Long', 'closed'], ['SENSEX', 'Short', 'none']] and rows[0][3] == -3
    assert op == [['SELL', 100, 200000]] and done == [['SELL', False, False]]


def test_the_page_has_the_tab_in_the_selling_group():
    html, js = (ROOT / 'templates/algo.html').read_text(encoding='utf-8'), (ROOT / 'static/js/algo.js').read_text(encoding='utf-8')
    assert 'id="algo-tab-scalp" data-grp="selling" data-tb="scp"' in html and "include 'algo_scalp.html'" in html and 'js/algo_scalp.js' in html
    assert "_ALGO_SELLING_TABS = ['straddle', 'scalp']" in js and "group: 'selling', go: 'scalp'" in js


def test_the_backtest_group_holds_the_live_rows():
    """/backtest → ⚡ 1-Min Scalping: the two rows reach the page, and each number has a box on the form that takes it."""
    page, js = (ROOT / 'templates/backtest.html').read_text(encoding='utf-8'), (ROOT / 'static/js/backtest.js').read_text(encoding='utf-8')
    assert 'window.MSC_LIVE = {{ (msc_live' in page and 'js/algo_backtest_popup.js' in page and "PF_GROUP.scalping = 'msc'" in js
    box = dict(re.findall(r"(\w+): '(msc\w+)'", js[js.index('const _MSC_BOX = {'):js.index('window.MscLiveRow = ')]))
    for r in ROWS:
        assert set(r['params']) - set(box) == {'adx_len'}                      # 14, fixed on the form too
        for k, v in r['params'].items():
            if k != 'adx_len':
                tag = re.search(rf'<(?:(select)[^>]*id="{box[k]}".*?</select>|(input)[^>]*id="{box[k]}")', page, re.S)
                assert tag and (tag[2] or f'value="{v}"' in tag[0]), (k, v)
