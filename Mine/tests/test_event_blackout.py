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
