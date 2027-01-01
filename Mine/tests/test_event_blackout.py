"""Event blackouts (RBI policy days): no new intraday entry from the open until the event's
end + resume_after; exits untouched. app/utils/event_blackout.py."""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402

from trading_app.app.utils import event_blackout as eb

IST = timezone(timedelta(hours=5, minutes=30))


def at(day, hm):
    h, m = map(int, hm.split(':'))
    y, mo, d = map(int, day.split('-'))
    return datetime(y, mo, d, h, m, tzinfo=IST)


@pytest.fixture
def rbi():
    return eb.add({'date': '2027-02-05', 'start': '10:00', 'end': '10:15'})


def test_the_users_example_rbi_10_to_1015_trades_from_1045(rbi):
    assert eb.window(rbi) == {'from': '09:00', 'until': '10:45'}
    for hm in ('09:15', '09:16', '10:00', '10:15', '10:44'):
        assert eb.blocked(at('2027-02-05', hm)), hm
    assert eb.blocked(at('2027-02-05', '10:45')) is None
    assert eb.blocked(at('2027-02-05', '14:00')) is None


def test_other_days_are_untouched(rbi):
    assert eb.blocked(at('2027-02-04', '10:05')) is None
    assert eb.blocked(at('2027-02-06', '10:05')) is None


def test_the_reason_names_the_event_and_the_resume_time(rbi):
    why = eb.blocked(at('2027-02-05', '09:30'))
    assert 'RBI policy' in why and '10:00-10:15' in why and '10:45' in why


def test_from_open_off_blocks_only_the_event_and_its_tail():
    eb.add({'date': '2027-02-05', 'start': '10:00', 'end': '10:15', 'resume_after': 15, 'from_open': False})
    assert eb.blocked(at('2027-02-05', '09:30')) is None
    assert eb.blocked(at('2027-02-05', '10:00'))
    assert eb.blocked(at('2027-02-05', '10:29'))
    assert eb.blocked(at('2027-02-05', '10:30')) is None


def test_a_naive_utc_clock_is_read_in_ist(rbi):
    # 04:15 UTC = 09:45 IST on the event day
    assert eb.blocked(datetime(2027, 2, 5, 4, 15, tzinfo=timezone.utc))


def test_bad_input_is_refused_with_a_reason():
    for bad, hint in (({'date': '5-2-2027', 'start': '10:00'}, 'date'),
                      ({'date': '2027-02-05', 'start': '25:00'}, 'start'),
                      ({'date': '2027-02-05', 'start': '10:15', 'end': '10:00'}, 'before'),
                      ({'date': '2027-02-05', 'start': '10:00', 'resume_after': 999}, 'resume_after')):
        with pytest.raises(ValueError, match=hint):
            eb.add(bad)


def test_a_duplicate_is_refused_and_remove_works(rbi):
    with pytest.raises(ValueError, match='already exists'):
        eb.add({'date': '2027-02-05', 'start': '10:00', 'end': '10:30'})
    assert eb.remove(rbi['id'])
    assert not eb.remove(rbi['id'])
    assert eb.blocked(at('2027-02-05', '10:05')) is None


def test_an_edit_on_disk_is_picked_up_without_a_restart(rbi):
    assert eb.blocked(at('2027-02-05', '10:05'))
    eb.save([])
    assert eb.blocked(at('2027-02-05', '10:05')) is None


def test_an_unreadable_file_blocks_nothing():
    with open(eb.PATH, 'w') as f:
        f.write('{not json')
    assert eb.blocked(at('2027-02-05', '10:05')) is None


def test_the_shipped_file_parses_and_carries_the_feb_2027_policy():
    real = os.path.join(os.path.dirname(eb.__file__), 'event_blackouts.json')
    import json
    events = [eb.normalise(e) for e in json.load(open(real))['events']]
    assert any(e['date'] == '2027-02-05' for e in events)


# ── the entry paths ────────────────────────────────────────────────────────

def test_the_simple_trader_chassis_marks_the_trade_missed_and_sends_nothing(rbi, monkeypatch):
    from trading_app.algo.st_bb_rsi import st_bb_rsi_algo as base
    algo = base.StBbRsiAlgo.__new__(base.StBbRsiAlgo)
    algo.p = type('P', (), {'tag': 'ST-test'})()
    notes = []
    algo._note = notes.append
    algo._pick_strike = lambda *a: pytest.fail('no strike may be picked in a blackout')
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'pending_entry': True}
    algo._enter(t, at('2027-02-05', '09:30'), {})
    assert t['status'] == 'missed' and t['legs'] == {} and not t['pending_entry']
    assert '10:45' in t['error'] and notes


def test_a_telegram_call_in_the_window_is_skipped(rbi, monkeypatch):
    from trading_app.app.order_placement import tg_call_engine as engine
    monkeypatch.setattr(engine, 'is_active', lambda u: True)
    monkeypatch.setattr(engine, '_in_hours', lambda u: True)
    monkeypatch.setattr(eb, '_now', lambda: at('2027-02-05', '10:10'))
    alerts = []
    monkeypatch.setattr(engine, '_alert', lambda *a, **k: alerts.append(a))
    out = engine.take_call('u', {'symbol': 'NIFTY', 'strike': 23150, 'option_type': 'CE',
                                 'entry': 81, 'stop': 65, 'targets': [95]})
    assert out['skipped'] and 'RBI policy' in out['error']
    assert alerts and alerts[0][1] == 'tg_call_skipped'


def test_a_30_min_fakeout_trigger_in_the_window_is_done_with_the_reason(rbi, monkeypatch):
    from trading_app.algo.thirty_min_fakeout import tmf_algo
    monkeypatch.setattr(eb, '_now', lambda: at('2027-02-05', '09:50'))
    algo = tmf_algo.TMFAlgo.__new__(tmf_algo.TMFAlgo)
    algo._paper_fill = lambda *a: pytest.fail('no paper fill in a blackout')
    algo._place_entry_orders = lambda *a: pytest.fail('no order in a blackout')
    s = {'direction': 'long', 'trigger': 100.0, 'phase': 'armed'}
    algo._fire_entry('ABC', s, 10000, True)
    assert s['phase'] == 'done' and 'blackout' in s['exit_reason']


# ── routes ────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def test_routes_add_list_and_remove(client):
    r = client.post('/api/algo/event-blackouts', json={'date': '2027-02-05', 'start': '10:00',
                                                       'end': '10:15', 'resume_after': 30})
    d = r.get_json()
    assert r.status_code == 200 and d['success']
    ev = d['event']
    assert [e['until'] for e in d['events']] == ['10:45']
    assert client.post('/api/algo/event-blackouts', json={'date': 'x'}).status_code == 400
    assert client.get('/api/algo/event-blackouts').get_json()['events'][0]['id'] == ev['id']
    assert client.delete(f"/api/algo/event-blackouts/{ev['id']}").get_json()['events'] == []
    assert client.delete(f"/api/algo/event-blackouts/{ev['id']}").status_code == 404


# ── the backtests (Backtest/event_blackout_filter.py) ─────────────────────────

from trading_app.Backtest import event_blackout_filter as ebf  # noqa: E402


def _t(entry, pnl=10.0, **kw):
    return dict({'entry_time': entry, 'exit_time': entry, 'pnl': pnl, 'option_type': 'CE'}, **kw)


def test_split_drops_entries_inside_the_window_only(rbi):
    trades = [_t('2027-02-05 09:20:00'), _t('2027-02-05 10:44:59'), _t('2027-02-05 10:45:00'),
              _t('2027-02-04 10:00:00'), _t('2027-02-05T10:30:00')]
    kept, out = ebf.split(trades)
    assert [t['entry_time'] for t in kept] == ['2027-02-05 10:45:00', '2027-02-04 10:00:00']
    assert len(out) == 3 and all('RBI policy 2027-02-05' in t['event_blackout'] for t in out)


def test_no_events_means_nothing_is_touched():
    trades = [_t('2027-02-05 09:20:00')]
    assert ebf.split(trades) == (trades, [])


def test_the_decorator_filters_simulate_and_run_and_keeps_the_dropped_ones(rbi):
    class Eng:
        _event_summarise = staticmethod(lambda ts: {'n': len(ts)})

        @ebf.excludes_events
        def simulate(self):
            return [_t('2027-02-05 09:30:00'), _t('2027-02-05 11:00:00')]

        @ebf.excludes_events
        def run(self):
            return [_t('2027-02-05 09:30:00'), _t('2027-02-05 11:00:00')], {'n': 2}

    e = Eng()
    assert [t['entry_time'] for t in e.simulate()] == ['2027-02-05 11:00:00']
    assert len(e.event_excluded) == 1
    trades, summ = e.run()
    assert len(trades) == 1 and summ == {'n': 1}


def test_the_simple_trader_engines_are_filtered_at_simulate():
    from trading_app.Backtest.st_bb_rsi_engine import StBbRsiEngine
    from trading_app.Backtest.hull_suite_engine import HullSuiteEngine
    from trading_app.Backtest.st_touch_break_engine import StTouchBreakEngine
    from trading_app.Backtest.ma_htf_engine import MaHtfEngine
    from trading_app.Backtest.hilega_milega_engine import HilegaMilegaEngine
    from trading_app.Backtest.st_ema_rsi_cci_engine import StEmaRsiCciEngine
    from trading_app.Backtest.second_candle_engine import SecondCandleBacktestEngine
    from trading_app.Backtest.option_breakout_engine import OptionBreakoutEngine
    for cls in (StBbRsiEngine, HullSuiteEngine, StTouchBreakEngine, MaHtfEngine, HilegaMilegaEngine,
                StEmaRsiCciEngine):
        assert cls.simulate.__wrapped__, cls
    for cls in (SecondCandleBacktestEngine, OptionBreakoutEngine):
        assert cls.run.__wrapped__, cls


def test_option_breakout_board_ranks_without_the_rbi_trades(rbi):
    from trading_app.Backtest import option_breakout_engine as ob
    combo = next(iter(ob.COMBO_GRID))
    good = [_t(f'2027-02-{d:02d} 09:20:00', pnl=5.0, result='WIN') for d in (1, 2, 3, 4)]
    bad = [_t('2027-02-05 09:20:00', pnl=-500.0, result='LOSS')]
    trades = [{**t, 'exit_time': t['entry_time'][:11] + '10:00:00', 'entry_price': 200.0} for t in good + bad]
    rows = ob.rank_combos({combo: trades}, min_trades=1)
    both = next(r for r in rows if r.get('total_trades') == 4)
    assert both['total_pnl'] == 20.0 and both['prem_peak'] == 200.0


def test_oi_momentum_run_all_hands_the_rbi_trades_aside(rbi, monkeypatch):
    from trading_app.Backtest import oi_momentum_engine as ome
    monkeypatch.setattr(ome, 'run_day', lambda d, p: ([_t(f'{d} 09:40:00')], {}))
    out = []
    kept = ome.run_all(['2027-02-04', '2027-02-05'], ome.Params(skip_events=True), excluded=out)
    assert [t['entry_time'][:10] for t in kept] == ['2027-02-04'] and len(out) == 1


def test_the_fingerprint_moves_when_an_event_is_added():
    a = ebf.fingerprint()
    eb.add({'date': '2027-02-05', 'start': '10:00', 'end': '10:15'})
    assert ebf.fingerprint() != a


def test_payload_rows_keep_the_window_and_respect_the_range(rbi):
    _, out = ebf.split([_t('2027-02-05 09:30:00')])
    p = ebf.payload(out, '2027-02-06')
    assert p == {'event_excluded': [], 'event_excluded_count': 0}
    p = ebf.payload(out)
    assert p['event_excluded_count'] == 1 and p['event_excluded'][0]['event_blackout']


def test_the_shipped_list_carries_past_rbi_meetings_for_the_backtests():
    import json
    real = os.path.join(os.path.dirname(eb.__file__), 'event_blackouts.json')
    days = {e['date'] for e in json.load(open(real))['events']}
    assert {'2018-02-07', '2020-03-27', '2022-05-04', '2024-10-09', '2025-12-05'} <= days


def test_carried_trades_ride_the_option_pricing_and_split_out_again(rbi):
    """carry → priced with the rest (dict(t, …) keeps event_blackout) → split sets them aside."""
    class E:
        pass
    eng = E()
    kept, eng.event_excluded = ebf.split([_t('2027-02-05 09:30:00'), _t('2027-02-05 11:00:00')])
    pool = kept + ebf.carry(eng, '2027-02-01')
    priced = [dict(t, entry_premium=250.0, exit_premium=262.0, pnl=12.0, strike=25000) for t in pool]
    k2, ex = ebf.split(priced)
    assert [t['entry_time'] for t in k2] == ['2027-02-05 11:00:00']
    assert len(ex) == 1 and ex[0]['entry_premium'] == 250.0
    assert ebf.carry(eng, '2027-02-06') == []


def test_a_priced_row_is_booked_in_rupees_as_the_backtest_books_it(rbi):
    from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
    _, out = ebf.split([_t('2027-02-05 09:30:00', pnl=12.0, entry_premium=250.0, exit_premium=262.0,
                           strike=25000)])
    r = ebf.payload(out, '', 65, 2)['event_excluded'][0]
    assert r['priced'] and r['strike'] == 25000 and r['entry_premium'] == 250.0
    assert r['gross_pnl_rupees'] == 12.0 * 65 * 2
    assert r['pnl_rupees'] == round(12.0 * 65 * 2 - brokerage_for(2), 2)
    # ₹ the route already booked (compounded lots) is kept, not recomputed
    _, out = ebf.split([_t('2027-02-05 09:30:00', entry_premium=250.0, pnl_rupees=999.0, lots=3)])
    assert ebf.payload(out, '', 65, 1)['event_excluded'][0]['pnl_rupees'] == 999.0
    # an index-only trade is not priced and gets no ₹
    _, out = ebf.split([_t('2027-02-05 09:30:00', entry_price=25000.0)])
    r = ebf.payload(out, '', 65, 1)['event_excluded'][0]
    assert not r['priced'] and 'pnl_rupees' not in r


def test_an_option_native_engine_reads_its_prices_as_premiums(rbi):
    _, out = ebf.split([_t('2027-02-05 09:30:00', entry_price=120.0, exit_price=140.0, pnl=20.0, strike=24900)])
    r = ebf.payload(out, '', 65, 1, native=True)['event_excluded'][0]
    assert r['priced'] and r['entry_premium'] == 120.0 and r['exit_premium'] == 140.0
    assert r['gross_pnl_rupees'] == 1300.0


# ── per-group allow switches ─────────────────────────────────────────────────

def test_groups_are_read_from_each_callers_tag():
    assert eb.group_of('TMF HDFCAMC') == 'tmf' and eb.group_of('Straddle') == 'straddle'
    assert eb.group_of('TgCall NIFTY 23150 CE') == 'tg'
    # a chassis strategy is its /algo tab, whatever its family (2026-12-08 night)
    assert eb.group_of('ST1') == 'st' and eb.group_of('ST7') == 'st'
    assert eb.group_of('ST78') == 'ar1' and eb.group_of('ST89') == 'ar1' and eb.group_of('ST110') == 'ar1'
    assert eb.group_of('ST115') == 'bs1' and eb.group_of('ST139') == 'bs1'
    assert eb.group_of('ST192') == 'hr1' and eb.group_of('ST167') == 'hr1'
    assert [k for k, _ in eb.GROUPS] == ['tmf', 'st', 'ar1', 'bs1', 'hr1', 'ovn', 'so', 'straddle', 'scp', 'tg']


def test_a_stale_switch_in_the_file_is_ignored(rbi):
    """A family's key, or a removed algo's (2nd 30s Candle, CPR Logic)."""
    eb.save(eb.load(), allow={'tmf': True, 'stb': True, 'sc': True, 'cpr': True})
    try:
        assert eb.allowed() == {'tmf': True, 'st': False, 'ar1': False, 'bs1': False, 'hr1': False,
                                'ovn': False, 'so': False, 'straddle': False, 'scp': False, 'tg': False}
        assert eb.blocked(at('2027-02-05', '10:05'), 'ST78')                # a Touch Break copy on 🏆: blocked
    finally:
        eb.save(eb.load(), allow={})                                       # the scratch file is shared


def test_an_allowed_group_trades_through_the_window_and_the_rest_stay_blocked(rbi):
    now = at('2027-02-05', '10:05')
    assert eb.allowed()['ar1'] is False
    assert eb.blocked(now, 'ST89') and eb.blocked(now, 'TMF X')
    eb.set_allow({'ar1': True})
    assert eb.blocked(now, 'ST89') is None and eb.blocked(now, 'ST78') is None
    assert eb.blocked(now, 'TMF X') and eb.blocked(now, 'ST1') and eb.blocked(now, 'ST115')
    # adding an event keeps the switches, and they can be turned back off
    eb.add({'date': '2027-04-09', 'start': '10:00', 'end': '10:15'})
    assert eb.allowed()['ar1'] is True
    eb.set_allow({'ar1': False})
    assert eb.blocked(now, 'ST89')
    with pytest.raises(ValueError):
        eb.set_allow({'nope': True})


def test_the_route_sets_a_switch(client, rbi):
    r = client.post('/api/algo/event-blackouts', json={'allow': {'tmf': True}})
    d = r.get_json()
    assert d['success'] and d['allow']['tmf'] is True and d['allow']['st'] is False
    assert [g['key'] for g in d['groups']][:3] == ['tmf', 'st', 'ar1']
    assert client.post('/api/algo/event-blackouts', json={'allow': {'bad': True}}).status_code == 400


def test_a_carried_trade_the_pricing_dropped_is_still_listed_on_the_index(rbi):
    class E:
        pass
    eng = E()
    _, eng.event_excluded = ebf.split([_t('2027-02-05 09:30:00', type='Long', entry_price=25000.0),
                                       _t('2027-02-05 10:00:00', type='Short', entry_price=25010.0)])
    priced_one = [dict(eng.event_excluded[0], entry_premium=250.0, exit_premium=260.0, pnl=10.0)]
    r = ebf.payload(priced_one, '', 65, 1, engine=eng)['event_excluded']
    assert [x['priced'] for x in r] == [True, False]
    assert r[1]['entry_price'] == 25010.0 and 'pnl_rupees' not in r[1]
