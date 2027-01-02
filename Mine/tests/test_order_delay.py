"""The Backtest page's Order delay box: an order decided on a candle's close is booked some seconds later, and nothing else moves."""
from datetime import date

import pytest

from trading_app.Backtest import hilega_milega_engine as hme, st_bb_rsi_engine as sb
from trading_app.service import cpr_option_service as cos

DAY = '2026-12-10'


def _bars():
    """Closes 200, 201, 202 …; each minute opens at the last close, dips 1, rises to 3 over, closes 1 over."""
    out = []
    for k in range(375):
        o = 200.0 + k
        out.append({'time': f'{(555 + k) // 60:02d}:{(555 + k) % 60:02d}', 'open': o, 'low': o - 1, 'high': o + 3, 'close': o + 1})
    return out


@pytest.fixture(autouse=True)
def option(monkeypatch):
    def fetch(con, day):
        return _bars()
    monkeypatch.setattr(cos, '_option_minutes_fetcher', lambda *_a, **_k: fetch)
    monkeypatch.setattr(cos, '_cached_option_minutes_fetcher', lambda *_a, **_k: fetch)
    monkeypatch.setattr(cos, 'lot_size', lambda *_a: 65)
    monkeypatch.setattr(cos, 'contract', lambda s, d, side, level, cal: {
        'expiry': '2026-12-15', 'strike': 25000, 'option_type': 'CE' if side == 'BUY' else 'PE'})
    monkeypatch.setattr(sb, '_listed_expiries', lambda *_a: [])


def _trade(**kw):
    return dict({'type': 'Long', 'entry_time': f'{DAY} 10:00:00', 'exit_time': f'{DAY} 11:00:00', 'entry_price': 25000.0,
                 'exit_price': 25050.0, 'pnl': 50.0, 'exit_reason': 'flip'}, **kw)


def _one(t, **kw):
    got, _ = sb.attach_option_legs('NIFTY', [t], None, 5, calendar=[date(2026, 12, 10)], **kw)
    return got[0]


def test_the_price_walks_the_next_minute():
    bars = _bars()                                       # the 10:00 bar: 245 → 244 → 248 → 246, 7 points of travel
    assert cos.delayed_px(bars, '09:59', 0) is None
    assert cos.delayed_px(bars, '09:59', 6) == pytest.approx(244.3)
    assert cos.delayed_px(bars, '09:59', 30) == pytest.approx(246.5)
    assert cos.delayed_px(bars, '09:59', 60) == pytest.approx(246.0)
    assert cos.delayed_px(bars, '15:29', 3) is None      # no minute after the last
    down = [{'time': '10:00', 'open': 10.0, 'high': 12.0, 'low': 6.0, 'close': 8.0}]
    assert cos.delayed_px(down, '09:59', 6) == pytest.approx(11.0)      # a falling minute makes its high first


def test_both_orders_move_and_zero_is_the_old_answer():
    base, late = _one(_trade()), _one(_trade(), delay_s=6)
    assert base == _one(_trade(), delay_s=0)
    assert (base['entry_premium'], base['exit_premium']) == (245.0, 305.0)
    assert (late['entry_premium'], late['exit_premium']) == (244.3, 304.3)
    assert late['strike'] == base['strike'] and late['entry_time'] == base['entry_time']


def test_a_fill_inside_a_candle_keeps_its_price():
    t = _trade(intrabar_entry=True, intrabar_exit=True)
    assert _one(t, delay_s=6) == _one(t)


def test_the_premium_stop_is_decided_without_the_delay(monkeypatch):
    fall = [dict(b) for b in _bars()]
    for b in fall:
        if b['time'] >= '10:20':
            b.update(open=100.0, high=101.0, low=99.0, close=100.0)
    monkeypatch.setattr(cos, '_option_minutes_fetcher', lambda *_a, **_k: lambda con, day: fall)
    base, late = _one(_trade(), sl_pct=20), _one(_trade(), sl_pct=20, delay_s=6)
    assert base['exit_reason'] == late['exit_reason'] == 'Stop Loss'
    assert base['exit_premium'] == late['exit_premium'] and base['exit_time'] == late['exit_time']
    assert late['entry_premium'] == 244.3


def test_find_best_params_reads_the_same_prices():
    stops = [(0.0, 0.0, 0.0, 0.0, 0.0), (20.0, 0.0, 0.0, 0.0, 0.0), (20.0, 0.0, 0.0, 10.0, 3.0)]
    each, _ = sb.attach_option_legs('NIFTY', [_trade()], None, 5, calendar=[date(2026, 12, 10)], each_stop=stops, delay_s=6)
    for (sl, tx, ty, be, lock), got in zip(stops, each):
        want = _one(_trade(), sl_pct=sl, tsl_x=tx, tsl_y=ty, be_pct=be, lock_pct=lock, delay_s=6)
        for k in ('entry_premium', 'exit_premium', 'pnl', 'exit_time', 'exit_reason'):
            assert got[0][k] == want[k], (sl, be, k)


def test_a_trade_held_over_days_moves_at_its_two_ends():
    cal = [date(2026, 12, d) for d in (10, 11, 14, 15)]
    t = _trade(exit_time='2026-12-11 11:00:00')
    run = lambda **kw: hme.attach_positional_legs('NIFTY', [t], 0.0, calendar=cal, min_sessions=0, **kw)[0][0]      # noqa: E731
    assert (run()['entry_premium'], run()['exit_premium']) == (245.0, 305.0)
    assert (run(delay_s=6)['entry_premium'], run(delay_s=6)['exit_premium'], run(delay_s=6)['pnl']) == (244.3, 304.3, 60.0)


@pytest.mark.parametrize('sent, want', [({}, {}), (None, {}), ({'order_delay': 0}, {}), ({'order_delay': -3}, {}), ({'order_delay': 'x'}, {}),
                                        ({'order_delay': '3'}, {'delay_s': 3.0}), ({'order_delay': 500}, {'delay_s': 30.0})])
def test_the_box(sent, want):
    assert sb.delay_kw(sent) == want


def test_the_pages_open_on_the_live_algos_delay():
    """The Backtest page reads its box (and sends nothing at 0); /algo has no box and uses the server's figure."""
    import json, pathlib, re, shutil, subprocess      # noqa: E401
    if not shutil.which('node'):
        pytest.skip('node is not installed')
    root = pathlib.Path(__file__).resolve().parents[1]
    js = re.search(r'window\.BtDelay = \(function.*?\n\}\)\(\);', (root / 'static/js/backtest_combined.js').read_text(), re.S).group(0)
    code = """let el = null; const window = {LIVE_ORDER_DELAY: 3}, document = {getElementById: () => el, addEventListener() {}};
%s
const D = window.BtDelay, out = [D.of('hull-suite'), D.of('option-selling')];
el = {value: '5'}; out.push(D.of('/api/backtest/cpr-stack')); el = {value: '0'}; out.push(D.of('hull-suite'));
console.log(JSON.stringify(out));""" % js
    got = json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    assert got == [{'order_delay': 3}, {}, {'order_delay': 5}, {}]
    assert sb.LIVE_ORDER_DELAY == 3
    for page, want in (('algo.html', 'window.LIVE_ORDER_DELAY = {{ live_order_delay or 0 }}'), ('backtest.html', 'id="orderDelay" value="{{ live_order_delay or 0 }}"')):
        assert want in (root / 'templates' / page).read_text()
