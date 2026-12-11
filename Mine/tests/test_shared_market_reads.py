"""service/shared_market_reads.py — one broker read for many algo threads (2026-12-11)."""
import threading
import time
from datetime import datetime, timedelta

import pytest

from trading_app.service import shared_market_reads as smr


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    smr.SharedHistory._cache.clear()
    smr.SharedKite._books.clear()
    monkeypatch.setattr(smr, '_RETRY_SECS', 0.0)


class _Clock:
    """The wall clock and the monotonic one, moved together."""

    def __init__(self, monkeypatch, at):
        self.at, self.mono = at, 1000.0
        monkeypatch.setattr(smr, '_now', lambda: self.at)
        monkeypatch.setattr(smr._time, 'monotonic', lambda: self.mono)
        monkeypatch.setattr(smr._time, 'sleep', self.go)

    def go(self, secs):
        self.at += timedelta(seconds=secs)
        self.mono += secs


def _minutes(last, n=3):
    return [{'date': last - timedelta(minutes=n - 1 - i), 'close': 100.0 + i} for i in range(n)]


class _Feed:
    def __init__(self):
        self.answers, self.calls = [], 0

    def historical_data(self, *a, **kw):
        self.calls += 1
        return self.answers[min(self.calls, len(self.answers)) - 1]


ARGS = ('NSE:NIFTY50-INDEX', '2026-12-11', '2026-12-11', 'minute')


def test_a_complete_candle_read_is_shared(monkeypatch):
    clock, feed = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6, 2)), _Feed()
    feed.answers = [_minutes(datetime(2026, 12, 11, 14, 5))]
    first = smr.SharedHistory(feed).historical_data(*ARGS)
    clock.go(2)
    assert smr.SharedHistory(feed).historical_data(*ARGS) is first and feed.calls == 1
    clock.go(1.5)                                          # 3.5 s on: read again
    smr.SharedHistory(feed).historical_data(*ARGS)
    assert feed.calls == 2


def test_a_read_without_the_last_closed_minute_is_retried_within_a_second(monkeypatch):
    clock, feed = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6, 1)), _Feed()
    short, full = _minutes(datetime(2026, 12, 11, 14, 4)), _minutes(datetime(2026, 12, 11, 14, 5))
    feed.answers = [short, full]
    a = smr.SharedHistory(feed)
    assert a.historical_data(*ARGS) is short
    assert a.historical_data(*ARGS) is short and feed.calls == 1      # the threads already waiting on it
    clock.go(1.0)
    assert a.historical_data(*ARGS) is full and feed.calls == 2


def test_a_read_begun_in_the_minute_before_is_never_served_after_the_close(monkeypatch):
    clock, feed = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 5, 59)), _Feed()
    feed.answers = [_minutes(datetime(2026, 12, 11, 14, 5)),          # 14:05 is still forming here
                    _minutes(datetime(2026, 12, 11, 14, 5))]
    smr.SharedHistory(feed).historical_data(*ARGS)
    clock.go(1.5)
    smr.SharedHistory(feed).historical_data(*ARGS)
    assert feed.calls == 2


def test_settled_days_count_as_complete_and_empty_answers_are_not_kept(monkeypatch):
    clock, feed = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6, 2)), _Feed()
    feed.answers = [[], _minutes(datetime(2026, 12, 10, 15, 29))]
    args = ('NSE:NIFTY50-INDEX', '2026-12-01', '2026-12-10', 'minute')
    a = smr.SharedHistory(feed)
    assert a.historical_data(*args) == []
    a.historical_data(*args)
    clock.go(2)
    a.historical_data(*args)
    assert feed.calls == 2


def test_two_algos_on_different_feeds_never_share(monkeypatch):
    _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6, 2))
    from trading_app.service import multichart_service as mc
    chains = {'algo_st74': ['FYERS', 'ICICI'], 'algo_st75': ['ICICI', 'FYERS'], 'algo_st76': ['FYERS', 'ICICI']}
    monkeypatch.setattr(mc, 'algo_chain', lambda user, ctx: chains[ctx])
    feeds = {}
    for ctx in chains:
        feeds[ctx] = f = _Feed()
        f.context, f.user = ctx, 'Mine'
        f.answers = [_minutes(datetime(2026, 12, 11, 14, 5))]
        smr.SharedHistory(f).historical_data(*ARGS)
    assert [feeds[c].calls for c in chains] == [1, 1, 0]


class _Kite:
    def __init__(self, token='t1'):
        self.access_token, self.asked, self.fail, self.px, self.hist = token, [], 0, 100.0, 0

    def ltp(self, keys):
        self.asked.append(sorted(keys))
        if self.fail:
            self.fail -= 1
            raise RuntimeError('Too many requests')
        return {k: {'last_price': self.px} for k in keys if k != 'NFO:NONE'}

    def historical_data(self, *a, **kw):
        self.hist += 1
        return [{'close': self.hist}]


def test_many_threads_asking_one_price_cost_one_request():
    kite = _Kite()
    slow = kite.ltp
    kite.ltp = lambda keys: (time.sleep(0.05), slow(keys))[1]
    got = []
    ts = [threading.Thread(target=lambda: got.append(smr.SharedKite.of(kite).ltp(['NFO:A']))) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(got) == 20 and all(g == {'NFO:A': {'last_price': 100.0}} for g in got)
    assert len(kite.asked) == 1


def test_one_request_refreshes_every_watched_price(monkeypatch):
    clock, kite = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6)), _Kite()
    k = smr.SharedKite.of(kite)
    k.ltp(['NFO:A'])
    k.ltp(['NFO:B'])
    clock.go(1.1)
    k.ltp(['NFO:A'])
    k.ltp(['NFO:B'])                                       # came with A's request
    assert kite.asked[-1] == ['NFO:A', 'NFO:B'] and len(kite.asked) == 3
    clock.go(13)
    k.ltp(['NFO:B'])                                       # nobody has asked for A in 12 s
    assert kite.asked[-1] == ['NFO:B']


def test_a_strike_ladder_is_not_watched(monkeypatch):
    clock, kite = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6)), _Kite()
    k = smr.SharedKite.of(kite)
    k.ltp([f'NFO:{i}' for i in range(40)])
    clock.go(1.1)
    k.ltp(['NFO:A'])
    assert kite.asked[-1] == ['NFO:A']


def test_a_refused_quote_is_retried_then_answered_from_a_price_under_3_seconds_old(monkeypatch):
    clock, kite = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 6)), _Kite()
    k = smr.SharedKite.of(kite)
    kite.fail = 1
    assert k.ltp(['NFO:A'])['NFO:A']['last_price'] == 100.0            # the second try answers
    kite.px, kite.fail = 110.0, 99
    clock.go(2)
    assert k.ltp(['NFO:A'])['NFO:A']['last_price'] == 100.0            # 2 s old: still good
    clock.go(2)
    with pytest.raises(RuntimeError):                                   # 4 s old: say so, never a stale price
        k.ltp(['NFO:A'])


def test_an_error_that_is_not_a_rate_limit_is_not_retried():
    kite = _Kite()
    kite.ltp = lambda keys: (kite.asked.append(keys), (_ for _ in ()).throw(RuntimeError('Incorrect api_key')))
    with pytest.raises(RuntimeError):
        smr.SharedKite.of(kite).ltp(['NFO:A'])
    assert len(kite.asked) == 1


def test_a_contract_kite_does_not_know_is_left_out_as_kite_does():
    k = smr.SharedKite.of(_Kite())
    assert k.ltp(['NFO:NONE', 'NFO:A']) == {'NFO:A': {'last_price': 100.0}} == k.ltp(['NFO:NONE', 'NFO:A'])


def test_option_candles_are_shared_within_the_minute_asked_for(monkeypatch):
    clock, kite = _Clock(monkeypatch, datetime(2026, 12, 11, 14, 5, 59)), _Kite()
    k = smr.SharedKite.of(kite)
    ask = lambda to: k.historical_data(1, '2026-12-11 14:00:00', to, 'minute')
    assert ask('2026-12-11 14:05:58') == ask('2026-12-11 14:05:59') and kite.hist == 1
    assert ask('2026-12-11 14:06:00') == [{'close': 2}]                # a new minute: never the half-formed one


def test_a_new_login_starts_its_own_book():
    a, b = _Kite('t1'), _Kite('t2')
    smr.SharedKite.of(a).ltp(['NFO:A'])
    smr.SharedKite.of(b).ltp(['NFO:A'])
    assert len(a.asked) == len(b.asked) == 1
    smr.SharedKite.of(_Kite('t1')).ltp(['NFO:A'])                      # the same login through a new client
    assert len(a.asked) == 1
