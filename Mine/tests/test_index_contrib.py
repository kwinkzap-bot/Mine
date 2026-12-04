"""Index Contributors service: the weight fit, the minute store and the payloads.

A fake provider builds an index exactly as an index is built (Σ k·P), so the
fit must recover k and the day's points must add up to the index's move. No
broker is reached: `Ctx` is handed fake history/quote calls.
"""
from datetime import date, datetime, timedelta

import numpy as np
import pytest

from trading_app.service import index_contrib as ic


K = {'AAA': 2.0, 'BBB': 0.5, 'CCC': 1.25}


def _paths(day_seed: int):
    rng = np.random.default_rng(day_seed)
    out = {}
    for i, s in enumerate(K):
        steps = rng.normal(0, 0.8, len(ic.GRID))
        out[s] = 100 + 30 * i + np.cumsum(steps)
    out['IDX'] = sum(K[s] * out[s] for s in K)
    return out


DAYS = [date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27)]
PATHS = {d: _paths(j) for j, d in enumerate(DAYS)}
TOK = {ic.stock_token(s): s for s in K}


def fake_history(token, frm, to, interval):
    name = 'IDX' if token == 'NSE:NIFTY50-INDEX' else TOK.get(token)
    if name is None:
        return []
    a, b = date.fromisoformat(str(frm)[:10]), date.fromisoformat(str(to)[:10])
    rows = []
    for d in DAYS:
        if not a <= d <= b:
            continue
        px = PATHS[d][name]
        if interval == 'day':
            rows.append({'date': datetime(d.year, d.month, d.day), 'open': px[0], 'high': px.max(),
                         'low': px.min(), 'close': px[-1]})
            continue
        for t, v in zip(ic.GRID, px):
            h, m = map(int, t.split(':'))
            rows.append({'date': datetime(d.year, d.month, d.day, h, m), 'open': v, 'close': v})
    return rows


@pytest.fixture(autouse=True)
def _no_collector(monkeypatch):
    """The backend collector's memory is module state: every test starts without it."""
    monkeypatch.setattr(ic, '_collector', {'at': 0.0, 'day': None, 'quotes': {}, 'n': 0, 'error': None,
                                           'history_at': 0.0, 'eod': None, 'prewarm': None})


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setattr(ic, 'ROOT', str(tmp_path))
    monkeypatch.setattr(ic, '_CONS_FILE', str(tmp_path / 'constituents.json'))
    monkeypatch.setattr(ic, 'STORE', ic.MinuteStore(str(tmp_path)))
    monkeypatch.setattr(ic, 'DAILY', ic.DailyStore(str(tmp_path)))
    monkeypatch.setattr(ic, 'STOCK_DAILY_DIR', str(tmp_path / 'nostocks'))
    monkeypatch.setattr(ic, '_now', lambda: datetime(2026, 11, 30, 20, 0))
    csv_text = 'Company Name,Industry,Symbol,Series,ISIN Code\n' + ''.join(
        f'{s} Ltd,Test,{s},EQ,X\n' for s in K)
    monkeypatch.setattr(ic, 'constituents',
                        lambda key, fetch=None: [{**r, 'listed': True} for r in ic.parse_constituents_csv(csv_text)])
    return tmp_path


def test_fit_recovers_the_multipliers():
    idx = [dict(zip(ic.GRID, PATHS[d]['IDX'])) for d in DAYS[:4]]
    st = {s: [dict(zip(ic.GRID, PATHS[d][s])) for d in DAYS[:4]] for s in K}
    res = ic.fit_multipliers(idx, st)
    for s, k in K.items():
        assert res['k'][s] == pytest.approx(k, rel=1e-6)
    assert res['r2'] == pytest.approx(1.0)


def test_a_stock_outside_the_index_fits_zero():
    idx = [dict(zip(ic.GRID, PATHS[d]['IDX'])) for d in DAYS[:4]]
    st = {s: [dict(zip(ic.GRID, PATHS[d][s])) for d in DAYS[:4]] for s in K}
    rng = np.random.default_rng(99)
    st['ZZZ'] = [dict(zip(ic.GRID, 50 + np.cumsum(rng.normal(0, 1, len(ic.GRID))))) for _ in DAYS[:4]]
    res = ic.fit_multipliers(idx, st)
    assert res['k']['ZZZ'] == pytest.approx(0, abs=1e-6)


def test_day_payload_points_add_up_to_the_index_move(scratch):
    ctx = ic.Ctx(fake_history)
    p = ic.day_payload(ctx, 'NIFTY', DAYS[-1])
    assert p['fit']['sessions'] == [d.isoformat() for d in DAYS[:4]]
    assert len(p['grid']) == len(ic.GRID)
    ix = p['index']
    # Points vs the previous close, at the last minute
    pts = sum(x['k'] * (x['c'][-1] - x['prev']) for x in p['stocks'])
    assert pts == pytest.approx(ix['c'][-1] - ix['prev'], abs=1e-6)
    # ...and over a 5-minute window anywhere in the day
    pts5 = sum(x['k'] * (x['c'][200] - x['c'][195]) for x in p['stocks'])
    assert pts5 == pytest.approx(ix['c'][200] - ix["c"][195], abs=0.05)  # prices are sent to 2 decimals
    # prev close is the previous session's last minute (no daily store here)
    assert ix['prev'] == pytest.approx(PATHS[DAYS[-2]]['IDX'][-1], abs=0.01)


def test_since_returns_only_the_tail(scratch):
    p = ic.day_payload(ic.Ctx(fake_history), 'NIFTY', DAYS[-1], since='15:20')
    assert p['grid'][0] == '15:20' and p['grid'][-1] == '15:29'
    assert all(len(x['c']) == 10 for x in p['stocks'])


def test_settled_days_are_read_once(scratch):
    calls = []

    def counting(token, frm, to, interval):
        calls.append((token, interval))
        return fake_history(token, frm, to, interval)
    ctx = ic.Ctx(counting)
    ic.day_payload(ctx, 'NIFTY', DAYS[-1])
    n = len(calls)
    ic.day_payload(ctx, 'NIFTY', DAYS[-1])
    assert len(calls) == n
    # a fresh process reads them from disk
    ic.STORE = ic.MinuteStore(str(scratch))
    ic.day_payload(ctx, 'NIFTY', DAYS[-1])
    assert all(i == 'day' for _, i in calls[n:])


def test_live_quotes_fill_minutes_history_has_not_reached():
    st = ic.MinuteStore('/nonexistent-dir-for-test')
    st._days['2026-12-04'] = {'NSE:AAA-EQ': {'o': 10.0, 'c': {'09:15': 10.0, '09:16': 10.5}}}
    st.record_quotes({'NSE:AAA-EQ': {'last_price': 11.0}}, now=datetime(2026, 12, 4, 9, 18, 30))
    st.record_quotes({'NSE:AAA-EQ': {'last_price': 9.0}}, now=datetime(2026, 12, 4, 9, 15, 30))
    s = st.series('2026-12-04', 'NSE:AAA-EQ')
    assert s == {'09:15': 10.0, '09:16': 10.5, '09:18': 11.0}   # history wins where it has the minute
    assert ic.grid_values(s, 3) == [10.0, 10.5, 10.5, 11.0]


def test_weekend_is_refused(scratch):
    with pytest.raises(ic.BadRequest):
        ic.day_payload(ic.Ctx(fake_history), 'NIFTY', date(2026, 11, 28))
    with pytest.raises(ic.BadRequest):
        ic.day_payload(ic.Ctx(fake_history), 'NOPE', DAYS[-1])


def test_a_failed_read_of_today_waits_before_it_is_retried(tmp_path):
    """The page polls every 5 s: a refused read must not go back to Fyers on each poll."""
    calls = []

    def refusing(token, frm, to, interval):
        calls.append(token)
        return []
    st = ic.MinuteStore(str(tmp_path))
    st.ensure(refusing, ['NSE:AAA-EQ'], ['2026-12-04'], today='2026-12-04')
    st.ensure(refusing, ['NSE:AAA-EQ'], ['2026-12-04'], today='2026-12-04')
    assert calls == ['NSE:AAA-EQ']
    st._tried_at['NSE:AAA-EQ'] -= ic.RETRY_SECS + 1
    st.ensure(refusing, ['NSE:AAA-EQ'], ['2026-12-04'], today='2026-12-04')
    assert len(calls) == 2


def test_k_is_not_rescaled_while_a_stock_is_missing(scratch, monkeypatch):
    fit = ic.fit_for(ic.Ctx(fake_history), 'NIFTY', DAYS[-1], ic.constituents('NIFTY'))

    def no_ccc_that_day(token, frm, to, interval):
        if token == ic.stock_token('CCC') and str(frm)[:10] == DAYS[-1].isoformat():
            return []
        return fake_history(token, frm, to, interval)
    p = ic.day_payload(ic.Ctx(no_ccc_that_day), 'NIFTY', DAYS[-1])
    assert [x['s'] for x in p['stocks']] == ['AAA', 'BBB']
    assert p['fit']['scale'] == 1.0
    for x in p['stocks']:
        assert x['k'] == pytest.approx(fit['k'][x['s']])


def test_parse_constituents_csv():
    rows = ic.parse_constituents_csv('Company Name,Industry,Symbol,Series,ISIN Code\n'
                                     'Mahindra & Mahindra Ltd.,Automobile,M&M,EQ,INE101A01026\n')
    assert rows == [{'symbol': 'M&M', 'name': 'Mahindra & Mahindra Ltd.', 'industry': 'Automobile'}]


def test_routes_answer_401_without_a_provider(monkeypatch):
    from tests.route_app import build_route_app
    app = build_route_app()
    app.secret_key = 'x'

    def no_provider():
        raise ic.ProviderUnavailable('Fyers login required')
    monkeypatch.setattr(ic, 'provider_ctx', no_provider)
    c = app.test_client()
    with c.session_transaction() as s:
        s['username'] = 'Mine'
        s['user_authenticated'] = True
    r = c.get('/api/index-contrib/day/NIFTY')
    assert r.status_code in (401, 302)


def test_today_before_the_open_shows_the_last_session(scratch, monkeypatch):
    monkeypatch.setattr(ic, '_now', lambda: datetime(2026, 11, 30, 8, 40))   # Monday, pre-market
    p = ic.day_payload(ic.Ctx(fake_history), 'NIFTY', date(2026, 11, 30))
    assert p['date'] == '2026-11-27' and p['live'] is False
    monkeypatch.setattr(ic, '_now', lambda: datetime(2026, 11, 29, 12, 0))   # Sunday
    assert ic.indices_payload(ic.Ctx(fake_history), date(2026, 11, 29))['date'] == '2026-11-27'


class FakeKite:
    """Kite's shape: numeric tokens for history, 'EX:tradingsymbol' for quotes."""
    TOK = {'AAA': 11, 'BBB': 12, 'CCC': 13, 'NIFTY 50': 256265}

    def __init__(self):
        self.calls = []

    def historical_data(self, token, frm, to, interval):
        self.calls.append((token, frm, to, interval))
        back = {v: k for k, v in self.TOK.items()}
        name = back[token]
        sym = 'NSE:NIFTY50-INDEX' if name == 'NIFTY 50' else ic.stock_token(name)
        return fake_history(sym, frm[:10], to[:10], interval)

    def quote(self, keys):
        return {k: {'last_price': 1.0, 'ohlc': {'close': 1.0}} for k in keys}


def test_kite_names_and_tokens():
    assert ic.kite_quote_name('NSE:M&M-EQ') == 'NSE:M&M'
    assert ic.kite_quote_name('NSE:NIFTY50-INDEX') == 'NSE:NIFTY 50'
    assert ic.kite_quote_name('BSE:SENSEX-INDEX') == 'BSE:SENSEX'
    assert ic.kite_token('BSE:SENSEX-INDEX', {}) == 265
    assert ic.kite_token('NSE:INFY-EQ', {'INFY': 408065}) == 408065
    assert ic.kite_token('NSE:NOPE-EQ', {}) is None
    # every index on the page has a Kite name
    assert all(i.fyers in ic.KITE_INDEX for i in ic.INDICES)


def test_a_day_built_on_kite_keeps_its_own_store(scratch, monkeypatch):
    monkeypatch.setattr(ic, 'KITE_STORE', ic.MinuteStore(str(scratch), sub='minutes_kite'))
    monkeypatch.setattr(ic, 'KITE_DAILY', ic.DailyStore(str(scratch), sub='daily_kite'))
    kite = FakeKite()
    ctx = ic.Ctx.from_kite(kite, FakeKite.TOK)
    p = ic.day_payload(ctx, 'NIFTY', DAYS[-1])
    assert p['source'] == 'kite'
    pts = sum(x['k'] * (x['c'][-1] - x['prev']) for x in p['stocks'])
    assert pts == pytest.approx(p['index']['c'][-1] - p['index']['prev'], abs=1e-6)
    # minute requests span the session, by Kite token
    tok, frm, to, interval = next(c for c in kite.calls if c[3] == 'minute')
    assert frm.endswith('09:00:00') and to.endswith('15:35:00') and isinstance(tok, int)
    assert (scratch / 'minutes_kite').is_dir() and not (scratch / 'minutes').exists()
    q = ctx.quote(['NSE:AAA-EQ', 'NSE:NIFTY50-INDEX'])
    assert set(q) == {'NSE:AAA-EQ', 'NSE:NIFTY50-INDEX'}


def test_the_fit_skips_minutes_the_stocks_have_no_bar_for():
    """Kite: stock minutes end at 15:14, the index's at 15:29 — those minutes are not fitted."""
    idx = [dict(zip(ic.GRID, PATHS[d]['IDX'])) for d in DAYS[:4]]
    st = {s: [{t: v for t, v in zip(ic.GRID, PATHS[d][s]) if t < '15:15'} for d in DAYS[:4]] for s in K}
    res = ic.fit_multipliers(idx, st)
    assert res['r2'] == pytest.approx(1.0)
    assert res['n'] == 4 * (ic.GRID.index('15:14'))


def test_no_kite_means_no_data_never_another_broker(monkeypatch):
    """The algos run on Fyers / ICICI: without Kite the page says so, it does not borrow theirs."""
    from trading_app.service import provider_logic
    monkeypatch.setattr(ic, '_kite_ctx', lambda *a: None)

    def forbidden(*a, **k):
        raise AssertionError('reached for another broker')
    monkeypatch.setattr(provider_logic, 'get_data_provider', forbidden)
    monkeypatch.setattr(provider_logic, 'get_icici_adapter', forbidden)
    with pytest.raises(ic.ProviderUnavailable, match='Kite'):
        ic.provider_ctx()


# ── backend collector ──────────────────────────────────────────────────────

OPEN = datetime(2026, 11, 27, 11, 0, 20)     # DAYS[-1], in the session


def _quoting(calls):
    def quote(syms):
        calls.append(list(syms))
        return {s: {'last_price': 123.0, 'ohlc': {'close': 120.0}} for s in syms}
    return quote


def test_universe_is_every_index_and_every_constituent_once(scratch):
    u = ic.universe()
    assert len(u) == len(ic.INDICES) + len(K) == len(set(u))
    assert 'NSE:AAA-EQ' in u and 'BSE:SENSEX-INDEX' in u


def test_the_collector_reads_nothing_outside_the_session(scratch):
    calls = []
    assert ic.collect_tick(ic.Ctx(fake_history, _quoting(calls)))['skipped']
    assert calls == [] and not ic.collector_fresh()


def test_a_page_reads_the_collectors_quotes_not_the_broker(scratch, monkeypatch):
    monkeypatch.setattr(ic, '_now', lambda: OPEN)
    calls = []
    assert ic.collect_tick(ic.Ctx(fake_history, _quoting(calls))) == {'quotes': len(ic.INDICES) + len(K)}
    assert len(calls) == 1 and ic.collector_fresh()
    assert ic.STORE.series('2026-11-27', 'NSE:AAA-EQ')['11:00'] is not None

    def no_quote(syms):
        raise AssertionError('the page asked the broker for quotes')
    page = ic.Ctx(fake_history, no_quote)
    p = ic.day_payload(page, 'NIFTY', DAYS[-1])
    assert p['live'] and p['collector']['running'] and p['collector']['quotes'] == len(ic.INDICES) + len(K)
    assert all(x['prev'] == 120.0 for x in p['stocks'])          # the collector's previous close
    assert ic.indices_payload(page, DAYS[-1])['indices'][0]['prev'] == 120.0

    # While the collector runs today's history is never re-read on a page request.
    hist = []
    page2 = ic.Ctx(lambda *a: hist.append(a) or fake_history(*a), no_quote)
    for st in ic.STORE._today_at:
        ic.STORE._today_at[st] -= ic.TODAY_TTL + 1
    ic.day_payload(page2, 'NIFTY', DAYS[-1])
    assert not [h for h in hist if h[3] == 'minute' and str(h[1])[:10] == '2026-11-27']


def test_a_page_reads_kite_itself_when_the_collector_is_down(scratch, monkeypatch):
    monkeypatch.setattr(ic, '_now', lambda: OPEN)
    calls = []
    ic.day_payload(ic.Ctx(fake_history, _quoting(calls)), 'NIFTY', DAYS[-1])
    assert len(calls) == 1 and not ic.collector_fresh()


def test_end_of_day_keeps_the_bars_and_the_collectors_last_minutes(tmp_path):
    """Kite's stock minutes end at 15:14; the collector's quotes carry on to 15:29."""
    def history(sym, frm, to, interval):
        return [{'date': datetime(2026, 12, 4, 9, m), 'open': 10.0 + m, 'close': 10.0 + m} for m in (15, 16)] \
            if sym == 'NSE:AAA-EQ' else []
    st = ic.MinuteStore(str(tmp_path))
    st.record_quotes({'NSE:AAA-EQ': {'last_price': 50.0}, 'NSE:BBB-EQ': {'last_price': 7.0}},
                     now=datetime(2026, 12, 4, 15, 20, 40))
    st.record_quotes({'NSE:AAA-EQ': {'last_price': 40.0}}, now=datetime(2026, 12, 4, 9, 15, 40))
    out = st.settle(history, ['NSE:AAA-EQ', 'NSE:BBB-EQ', 'NSE:CCC-EQ'], '2026-12-04')
    assert out == {'bars': 1, 'live_only': 1}
    assert st.series('2026-12-04', 'NSE:AAA-EQ') == {'09:15': 25.0, '09:16': 26.0, '15:20': 50.0}
    assert ic.MinuteStore(str(tmp_path)).get('2026-12-04', 'NSE:BBB-EQ')['c'] == {'15:20': 7.0}  # on disk
    calls = []
    st.ensure(lambda *a: calls.append(a) or [], ['NSE:AAA-EQ'], ['2026-12-04'], today='2026-12-04')
    assert calls == []                                       # settled: not re-read as today


def test_prewarm_fits_every_index_before_the_open(scratch, monkeypatch):
    monkeypatch.setattr(ic, '_now', lambda: datetime(2026, 11, 27, 9, 5))
    monkeypatch.setattr(ic, 'INDICES', [ic.BY_KEY['NIFTY']])
    res = ic.prewarm(ic.Ctx(fake_history), DAYS[-1])
    assert res == {'day': '2026-11-27', 'done': 1, 'failed': []}
    hist = []
    ic.fit_for(ic.Ctx(lambda *a: hist.append(a) or []), 'NIFTY', DAYS[-1], ic.constituents('NIFTY'))
    assert hist == []                                        # the page finds the fit cached
