"""The Active Trade tab's ⚖ Compare: live trades paired with the backtest's (service/live_vs_backtest.py)."""
import pandas as pd
import pytest

from trading_app.service import live_vs_backtest as lvb


def _lv(**kw):
    t = {'side': 'BUY', 'entry_time': '11:57', 'exit_time': '12:39', 'index_entry': 25483.3,
         'index_exit': 25461.6, 'strike': 25250, 'option_type': 'CE', 'entry_premium': 251.55,
         'exit_premium': 223.55, 'reason': 'SuperTrend Down', 'status': 'closed'}
    t.update(kw)
    return t


def test_the_same_trade_a_second_apart_is_a_match():
    bt = dict(_lv(), index_entry=25483.7, index_exit=25463.9, entry_premium=252.1, exit_premium=224.0)
    rows = lvb.match([_lv()], [bt])
    assert [r['status'] for r in rows] == ['match']
    assert rows[0]['diffs'] == []


def test_a_late_exit_and_a_different_reason_are_named():
    bt = dict(_lv(), exit_time='13:05', index_exit=25440.0, reason='Time Exit')
    (row,) = lvb.match([_lv()], [bt])
    assert row['status'] == 'differs'
    assert {d['field'] for d in row['diffs']} == {'Exit time', 'Index exit', 'Exit reason'}
    assert next(d for d in row['diffs'] if d['field'] == 'Exit time')['gap'] == '26 min'


def test_a_premium_only_gap_is_a_fill_difference_not_a_logic_one():
    """17 Nov 2026, ST1: same 11:57 BUY, same index, exit and reason; the CE ran 238 -> 252 inside the
    11:56 minute, the backtest booked its 245.65 close and live's order at 11:57:04 filled 251.55."""
    (row,) = lvb.match([_lv()], [dict(_lv(), entry_premium=245.65, exit_premium=223.35)])
    assert row['status'] == 'fill' and [d['field'] for d in row['diffs']] == ['Option entry']
    (row,) = lvb.match([_lv()], [dict(_lv(), entry_premium=245.65, exit_time='13:05')])
    assert row['status'] == 'differs'                  # a different minute is logic, whatever the premium


def test_a_small_index_gap_at_the_same_minute_is_a_fill():
    """2 Dec 2026, Touch Break 4 (BANKNIFTY): live sold at 11:53:06 with the index 8 pts through the
    line; the backtest books that wick minute's close, stamped 11:54. Same decision, executed apart."""
    lv = _lv(exit_time='11:53', index_exit=63342.65, exit_premium=497.5, reason='SuperTrend stop')
    (row,) = lvb.match([lv], [dict(lv, exit_time='11:54', index_exit=63350.65, exit_premium=492.0)])
    assert row['status'] == 'fill'
    assert {d['field'] for d in row['diffs']} == {'Index exit', 'Option exit'}
    # the same gap two minutes apart is a different exit
    (row,) = lvb.match([lv], [dict(lv, exit_time='11:55', index_exit=63350.65)])
    assert row['status'] == 'differs'
    # and a gap past 0.03 % of the index at the same minute is a different level
    (row,) = lvb.match([lv], [dict(lv, index_exit=63342.65 + 25)])
    assert row['status'] == 'differs'


def test_unpaired_trades_on_either_side_are_reported():
    live = [_lv(), _lv(side='SELL', entry_time='14:10')]
    bt = [_lv(entry_time='11:58'), _lv(side='BUY', entry_time='13:30')]
    rows = lvb.match(live, bt)
    assert [r['status'] for r in rows] == ['match', 'backtest_only', 'live_only']
    assert lvb.summary(rows) == {'match': 1, 'fill': 0, 'differs': 0, 'live_only': 1, 'backtest_only': 1, 'not_running': 0}


def test_a_side_never_pairs_with_the_other_side():
    rows = lvb.match([_lv()], [_lv(side='SELL')])
    assert sorted(r['status'] for r in rows) == ['backtest_only', 'live_only']


def test_a_missed_live_setup_beside_a_backtest_trade_differs():
    lv = _lv(status='missed', entry_time=None, signal_bar='11:54')
    (row,) = lvb.match([lv], [_lv()])
    assert row['status'] == 'differs' and row['diffs'][0]['live'] == 'missed'


def test_live_rows_come_off_the_day_state_and_skip_armed_setups():
    state = {'day': {'date': '2026-11-17', 'trades': [
        {'n': 1, 'type': 'Long', 'status': 'closed', 'mode': 'live', 'entry_time': '11:57', 'exit_time': '12:39',
         'index_entry': 25483.3, 'index_exit': 25461.6, 'result': 'SuperTrend Down',
         'signal_bar': '2026-11-17 11:54:00', 'option': {'strike': 25250, 'type': 'CE'},
         'legs': {'1': {'qty': 65, 'entry': 251.55, 'exit': 223.55}, '2': {'qty': 130, 'entry': 252.0, 'exit': 224.0}}},
        {'n': 2, 'type': 'Short', 'status': 'expired'},
    ]}}
    (t,) = lvb.live_simple(state, '2026-11-17')
    assert t['side'] == 'BUY' and t['signal_bar'] == '11:54'
    assert t['entry_premium'] == 251.85          # quantity-weighted over the two accounts
    assert lvb.live_simple(state, '2026-11-18') == []


@pytest.mark.usefixtures('retired_specs')
def test_backtest_replay_uses_the_live_spec_engine(monkeypatch):
    """A spec is replayed through its own engine class with engine_kwargs, today's trades only."""
    from trading_app.service import simple_trader_live_engine as sim
    seen = {}

    class FakeEngine:
        def __init__(self, df, **kw):
            seen.update(kw)

        def run(self):
            return [{'entry_time': '2026-11-16 10:00:00', 'type': 'Long'},
                    {'entry_time': '2026-11-17 11:57:00', 'exit_time': '2026-11-17 12:39:00', 'type': 'Long',
                     'entry_price': 25483.7, 'exit_price': 25463.9, 'exit_reason': 'SuperTrend Down'}], {}

    spec = sim.SPECS[1]
    monkeypatch.setattr(spec, 'cls', FakeEngine)
    minutes = pd.DataFrame({'open': [1.0], 'high': [1.0], 'low': [1.0], 'close': [1.0]},
                           index=pd.DatetimeIndex(['2026-11-17 09:15']))
    got = lvb.backtest_simple(spec, {'max_trades': 3}, minutes, pd.DataFrame(), '2026-11-17', price=False)
    assert [t['entry_time'][:10] for t in got['trades']] == ['2026-11-17']
    assert seen['max_trades_per_day'] == 3 and seen['entry_start'] == spec.entry_start
    (row,) = lvb.bt_rows_simple(got['trades'])
    assert (row['side'], row['entry_time'], row['exit_time'], row['reason']) == ('BUY', '11:57', '12:39', 'SuperTrend Down')


def test_compare_route_is_registered():
    from tests.route_app import build_route_app
    rules = {r.rule: r for r in build_route_app().url_map.iter_rules()}
    assert 'GET' in rules['/api/algo/compare-today/<key>'].methods


# ── 30-Min Fakeout (2026-11-19) ──


def _tmf_day(direction='long'):
    """One stock's 1-minute day: c1/c2 red, c3 fakes below c2's low and closes back, 10:50 breaks c3's high."""
    idx = pd.date_range('2026-11-19 09:15', '2026-11-19 15:29', freq='1min')
    df = pd.DataFrame({'open': 100.0, 'high': 100.2, 'low': 99.8, 'close': 100.0}, index=idx)
    def seg(a, b, o, h, l, c):
        m = (df.index >= pd.Timestamp(f'2026-11-19 {a}')) & (df.index < pd.Timestamp(f'2026-11-19 {b}'))
        df.loc[m, ['open', 'high', 'low', 'close']] = [o, h, l, c]
    seg('09:15', '09:45', 110, 111, 104, 105)       # c1 red, the session high 111
    seg('09:45', '10:15', 104.5, 105, 98, 99)       # c2 red, closes under c1's low
    seg('10:15', '10:45', 99, 101, 97, 100)         # c3 dips under c2's low, closes back in the lower half
    seg('10:45', '10:50', 100, 100.5, 99.5, 100)
    seg('10:50', '11:30', 101, 106, 100.5, 105)     # breaks c3's high 101
    seg('11:30', '15:30', 105, 111.5, 104, 111)     # reaches the pre-entry high 111
    return df


def test_tmf_engine_live_target_is_the_session_extreme_before_the_entry():
    from trading_app.Backtest.thirty_min_fakeout_engine import ThirtyMinFakeoutEngine
    df = _tmf_day()
    (t,) = ThirtyMinFakeoutEngine(df, exit_hour=15, exit_minute=5, use_entry_buffer=False,
                                  target_rule='to_entry').run()[0]
    assert t['type'] == 'Long' and t['target_price'] == 111.0 and t['exit_reason'] == 'Target Hit'
    (h,) = ThirtyMinFakeoutEngine(df, exit_hour=15, exit_minute=5, use_entry_buffer=False).run()[0]
    assert h['target_price'] == 111.5                # the Backtest page's hindsight target is unchanged


def test_tmf_backtest_pairs_per_stock(monkeypatch):
    from trading_app.Backtest import tmf_symbol_universe as u
    combo = {'direction': 'both', 'use_entry_buffer': False, 'use_body_filter': False, 'use_c2_close_filter': True}
    monkeypatch.setitem(u.TMF_SYMBOL_DEFAULTS, 'AAA', combo)
    monkeypatch.setitem(u.TMF_SYMBOL_DEFAULTS, 'BBB', combo)
    got = lvb.backtest_tmf(['AAA', 'BBB', 'CCC'], lambda s: _tmf_day() if s == 'AAA' else None, '2026-11-19')
    (b,) = got['trades']
    assert b['symbol'] == 'AAA' and b['qty'] == 500000 // 101
    assert 'BBB' in got['warning']
    hist = [{'symbol': 'AAA', 'direction': 'BUY', 'qty': 4950, 'entry_price': 101.05, 'exit_price': 111.0,
             'sl_price': 97.0, 'target_price': 111.0, 'reason': 'Target Hit', 'entry_time': '2026-11-19T10:50:20',
             'exit_time': b['exit_time'][:11] + b['exit_time'][11:16] + ':10', 'mode': 'paper', 'date': '2026-11-19'},
            {'symbol': 'BBB', 'direction': 'BUY', 'qty': 10, 'entry_price': 50, 'exit_price': 51,
             'reason': 'Time Exit', 'entry_time': '2026-11-19T10:50:00', 'exit_time': '2026-11-19T15:05:00',
             'date': '2026-11-19'}]
    rows = lvb.match(lvb.live_tmf(hist, '2026-11-19'), lvb.bt_rows_tmf(got['trades']))
    by = {(r['live'] or r['backtest'])['symbol']: r['status'] for r in rows}
    assert by == {'AAA': 'match', 'BBB': 'live_only'}


def test_a_stock_price_gap_is_read_against_its_own_price():
    lv = {'symbol': 'X', 'side': 'BUY', 'entry_time': '10:50', 'index_entry': 1000.0, 'px_tol': 1.0}
    (row,) = lvb.match([lv], [dict(lv, index_entry=1002.5)])
    assert row['status'] == 'differs' and row['diffs'][0]['field'] == 'Price entry'


# ── 3 Dec 2026: every entry compared on the feed live decided on ──

def test_a_premium_stop_at_the_same_minute_is_a_fill_whatever_the_index():
    """3 Dec 2026, Simple Trader 6 (SENSEX): both stopped on the premium at 09:21, the option 0.8 apart,
    the index 41 pts (0.05 %) apart — read as 'logic differs' against the 0.03 % index rule."""
    lv = _lv(entry_time='09:20', exit_time='09:21', index_entry=84070.74, index_exit=83981.72, strike=83700,
             entry_premium=501.45, exit_premium=409.1, reason='Stop Loss')
    (row,) = lvb.match([lv], [dict(lv, index_exit=83940.8, exit_premium=409.9)])
    assert row['status'] == 'fill'
    # an index-decided exit keeps the 0.03 % rule
    st = dict(lv, reason='SuperTrend stop')
    (row,) = lvb.match([st], [dict(st, index_exit=83940.8)])
    assert row['status'] == 'differs'
    # and a premium stop a different minute is a different exit
    (row,) = lvb.match([lv], [dict(lv, exit_time='09:25', index_exit=83940.8)])
    assert row['status'] == 'differs'


def test_another_strike_of_the_same_type_is_a_fill():
    """3 Dec 2026, 3 SuperTrend 1 (SENSEX ≈500): live bought 83900 PE at 457.6 off its quote, the backtest
    84000 PE at 540.8 off the candle — same side, minutes and index; the pick is execution."""
    lv = _lv(side='SELL', entry_time='11:32', exit_time='13:35', strike=83900, option_type='PE',
             entry_premium=457.6, exit_premium=507.5, reason='ST stop')
    (row,) = lvb.match([lv], [dict(lv, strike=84000, entry_premium=540.83, exit_premium=601.6)])
    assert row['status'] == 'fill'
    assert next(d for d in row['diffs'] if d['field'] == 'Strike').get('fill')
    (row,) = lvb.match([lv], [dict(lv, option_type='CE')])
    assert row['status'] == 'differs'


def test_today_is_replayed_on_the_live_algos_own_feed(monkeypatch):
    """3 Dec 2026, ST Touch Break 1: Kite opens an index minute at the previous close (14:33 → 25,614.15),
    Fyers — the feed live reads — at the real first tick (25,618.40). The 14:33 break candle's body was
    43 % on one and 66 % on the other (50 % asked), so the replay showed live's 14:36 short as 'live only'.
    Today's minutes now come off the algo's own chain; the run-in days stay the store's."""
    from trading_app.app.routes import api
    from trading_app.service import multichart_service as mc
    from tests.route_app import build_route_app

    idx = pd.date_range('2026-12-02 14:33', periods=3, freq='1min').append(
        pd.date_range('2026-12-03 14:33', periods=3, freq='1min'))
    stored = pd.DataFrame({'open': [1, 1, 1, 25614.15, 25619.4, 25608.25], 'high': [2, 2, 2, 25619.95, 25621.25, 25609.4],
                           'low': [0, 0, 0, 25613.55, 25604.15, 25602.8], 'close': [1, 1, 1, 25619.35, 25605.35, 25606.2],
                           'volume': [0] * 6}, index=idx)
    live_rows = [{'date': f'2026-12-03T{t}:00+05:30', 'open': o, 'high': h, 'low': l, 'close': c, 'volume': 9}
                 for t, o, h, l, c in (('14:33', 25618.4, 25619.95, 25613.55, 25619.35),
                                       ('14:34', 25619.4, 25621.25, 25604.15, 25605.35),
                                       ('14:35', 25608.25, 25609.4, 25602.8, 25606.2),
                                       ('15:35', 1, 1, 1, 1))]        # the closing session is not the day's
    asked = {}

    class Feed:
        def historical_data(self, sym, a, b, interval, **kw):
            asked.update(sym=sym, interval=interval, **kw)
            return live_rows

    monkeypatch.setattr(mc, 'algo_provider', lambda ctx, user=None: asked.update(ctx=ctx) or Feed())
    monkeypatch.setattr(mc, 'algo_chain', lambda user, ctx: ['FYERS'])
    app = build_route_app()
    app.secret_key = 'x'
    with app.test_request_context('/'):
        today = api._compare_live_feed_today('algo_st8', 'NIFTY', '2026-12-03')
        spliced = api._compare_splice_today(stored, today, '2026-12-03')
    assert asked['ctx'] == 'algo_st8' and asked['interval'] == 'minute' and asked['use_cache'] is False
    assert list(today.index.strftime('%H:%M')) == ['14:33', '14:34', '14:35']
    assert spliced.loc['2026-12-03 14:33', 'open'] == 25618.4            # Fyers' open, not Kite's
    assert len(spliced.loc['2026-12-02']) == 3                           # run-in untouched
    bar = api._sbr_bars(spliced, '3minute', '2026-12-03')[0].iloc[-1]
    assert abs(bar['close'] - bar['open']) / (bar['high'] - bar['low']) > 0.5   # the body live saw


def test_the_live_feed_failing_leaves_the_stored_minutes(monkeypatch):
    from trading_app.app.routes import api
    from trading_app.service import multichart_service as mc
    from tests.route_app import build_route_app

    def boom(ctx, user=None):
        raise RuntimeError('Fyers not logged in')
    monkeypatch.setattr(mc, 'algo_provider', boom)
    app = build_route_app()
    app.secret_key = 'x'
    with app.test_request_context('/'):
        assert api._compare_live_feed_today('algo_st8', 'NIFTY', '2026-12-03') is None


def test_an_algo_that_did_not_run_today_is_not_a_mismatch():
    """2026-12-03: 3 SuperTrend NIFTY (spec 61) went in that evening; its 11:07 backtest SELL
    read 'Backtest only' though no live thread existed to take it."""
    from trading_app.service import live_vs_backtest as lvb
    bt = [{'side': 'SELL', 'entry_time': '11:07', 'exit_time': '13:09', 'symbol': 'NIFTY'}]
    assert not lvb.ran_today({}, '2026-12-03')
    assert not lvb.ran_today({'day': {'date': '2026-12-02'}}, '2026-12-03')
    assert lvb.ran_today({'day': {'date': '2026-12-03'}}, '2026-12-03')
    rows = lvb.not_running(lvb.match([], bt))
    assert [r['status'] for r in rows] == ['not_running']
    s = lvb.summary(rows)
    assert s['not_running'] == 1 and s['backtest_only'] == 0


def test_chassis_rows_carry_its_flat_brokerage():
    bt = lvb.bt_rows_simple([{'type': 'Long', 'entry_time': '2026-12-09 11:38', 'exit_time': '2026-12-09 13:06'}])
    assert bt[0]['charges'] == 103.0


# ── 10 Dec 2026: what Compare called a logic difference and was not ──────────

def _ist_minutes(rows, day='2026-12-10'):
    return pd.DataFrame([{'open': o, 'high': h, 'low': l, 'close': c} for _, o, h, l, c in rows],
                        index=pd.to_datetime([f'{day} {t}' for t, *_ in rows]))


def test_a_price_inside_its_own_minutes_range_is_a_fill_however_fast_the_minute():
    """Simple Trader 6 (SENSEX): the backtest buys the 09:29 close; live's order went out 6 s into a minute that
    ran 73 points. Same signal, minute, strike and exit reason."""
    lv = _lv(entry_time='09:30', exit_time='09:35', index_entry=84774.04, index_exit=84664.09, strike=84300,
             entry_premium=564.56, exit_premium=434.0, reason='Stop Loss')
    bt = dict(lv, index_entry=84732.01, index_exit=84637.36, entry_premium=523.75, exit_premium=434.75)
    assert lvb.match([dict(lv)], [bt])[0]['status'] == 'differs'          # without the minutes: 42 pts is over 0.03 %
    m = _ist_minutes([('09:30', 84732.01, 84804.73, 84732.01, 84781.42), ('09:35', 84697.95, 84709.39, 84637.36, 84637.36)])
    (row,) = lvb.match(lvb.attach_minute_ranges([dict(lv)], m, '2026-12-10'), [bt])
    assert row['status'] == 'fill' and {d['field'] for d in row['diffs']} == {'Index entry', 'Index exit', 'Option entry'}
    # a price the index never traded that minute is another series' price, not a fill
    (row,) = lvb.match(lvb.attach_minute_ranges([dict(lv, index_entry=84900.0)], m, '2026-12-10'), [bt])
    assert row['status'] == 'differs'
    # and the same prices for another reason are still a different decision
    (row,) = lvb.match(lvb.attach_minute_ranges([dict(lv, reason='SuperTrend Down')], m, '2026-12-10'), [bt])
    assert row['status'] == 'differs'


def _state(*trades, **day):
    return {'day': dict({'date': '2026-12-10', 'trades': list(trades)}, **day)}


def test_a_setup_found_while_catching_up_is_not_running_not_a_logic_difference():
    late = {'n': 1, 'type': 'Short', 'status': 'missed', 'signal_bar': '2026-12-10 09:48:00', 'break_start': 591,
            'error': 'the break candle closed while the algo was not watching — not chased'}
    bt = [_lv(side='SELL', entry_time='09:54')]
    (row,) = lvb.match(lvb.live_simple(_state(late), '2026-12-10'), bt)
    assert row['status'] == 'not_running' and row['backtest'] is bt[0]
    (row,) = lvb.match(lvb.live_simple(_state(dict(late, error=None)), '2026-12-10'), bt)      # books written before this
    assert row['status'] == 'not_running'
    # one live watched and let go is still a difference
    run = dict(late, error='the index was already 30.0 pts past the 64,136.6 level when it was read — not chased')
    (row,) = lvb.match(lvb.live_simple(_state(run), '2026-12-10'), bt)
    assert row['status'] == 'differs'


def test_a_missed_setup_pairs_anywhere_in_the_window_it_waited_in():
    """Hull Suite: signal 12:15 on 15-minute candles, live to 13:15; the backtest filled at 12:35, 20 min after the signal."""
    hull = {'n': 1, 'type': 'Short', 'status': 'missed', 'signal_bar': '2026-12-10 12:15:00', 'break_start': 750,
            'break_end': 795, 'error': 'the level was crossed while the algo was not watching — not chased'}
    rows = lvb.match(lvb.live_simple(_state(hull), '2026-12-10'), [_lv(side='SELL', entry_time='12:35')])
    assert [r['status'] for r in rows] == ['not_running']
    rows = lvb.match(lvb.live_simple(_state(hull), '2026-12-10'), [_lv(side='SELL', entry_time='13:20')])
    assert sorted(r['status'] for r in rows) == ['backtest_only', 'not_running']


def test_backtest_trades_from_before_the_algo_began_watching_are_not_running():
    bt = [_lv(entry_time='12:30'), _lv(entry_time='15:25')]
    rows = lvb.before_start(lvb.match([], bt), _state(watch_from='15:23'))
    assert [r['status'] for r in rows] == ['not_running', 'backtest_only']
    rows = lvb.before_start(lvb.match([], bt), _state())                  # a book without the mark: as before
    assert [r['status'] for r in rows] == ['backtest_only', 'backtest_only']


def test_a_close_decided_entry_says_how_late_its_order_was():
    def lag(**t):
        (row,) = lvb.live_simple(_state({'n': 1, 'type': 'Long', 'status': 'closed', 'mode': 'paper',
                                         'entry_time': '14:06', 'legs': {'0': {'qty': 30, 'entry': 515.05,
                                                                              'entry_time': '14:06:07'}}, **t}),
                                 '2026-12-10')
        return row['entry_lag']
    assert lag() == 7                                                 # a candle signal
    assert lag(break_start=840, confirm=True) == 7                    # a break judged at its candle's close
    assert lag(break_start=840) is None                               # a level can be crossed at any second
    assert lag(late=True) is None                                     # found after a restart
    assert lag(legs={'0': {'qty': 30, 'entry': 515.05}}) is None      # an old leg without the order's seconds


def test_future_candles_without_volume_still_make_bars():
    """2026-12-17: Compare said "Column(s) ['volume'] do not exist" for every strategy on the NIFTY future."""
    import pandas as pd
    from trading_app.app.routes import api
    idx = pd.date_range('2026-12-17 09:15', periods=6, freq='min')
    m = pd.DataFrame({'open': range(6), 'high': range(1, 7), 'low': range(6), 'close': range(1, 7)}, index=idx, dtype=float)
    bars, n = api._sbr_bars(m, '3minute', '2026-12-17')
    assert n == 2 and list(bars.columns) == ['date', 'open', 'high', 'low', 'close'] and list(bars['close']) == [3, 6]
    assert list(api._sbr_bars(m.assign(volume=2.0), '3minute', '2026-12-17')[0]['volume']) == [6, 6]
