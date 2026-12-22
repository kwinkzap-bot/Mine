"""Regression tests for the 30-Min Opening Fakeout live algo.

These pin down the three defects seen on the 2026-08-03 live day:
  1. the reconciliation sweep adopted another strategy's NIFTY option leg,
  2. the entry LIMIT rested at the trigger — the wrong side of the market —
     so VOLTAS never filled and JSWSTEEL filled 15 of 392 shares, and
  3. a partially-filled Target leg was misread as an under-filled entry, so
     COLPAL booked +₹2,511 on a trade Kite settled at +₹8,152.80.
"""
import pytest

from trading_app.algo.thirty_min_fakeout.tmf_algo import TMFAlgo


class FakeKite:
    """Just enough of kite.positions() for the reconciliation sweep."""

    def __init__(self, net):
        self._net = net

    def positions(self):
        return {'net': self._net}


class FakeService:
    """Records every order the algo places, and answers status lookups from
    a scripted {order_id: (status, filled_qty, avg_price)} table."""

    def __init__(self, net=(), fills=None):
        self.kite = FakeKite(list(net))
        self.fills = fills or {}
        self.placed = []
        self.cancelled = []
        self._next_id = 9000

    def _new_id(self):
        self._next_id += 1
        return str(self._next_id)

    def get_tick_size(self, symbol, exchange='NSE'):
        return 0.05

    def place_equity_order(self, tradingsymbol, transaction_type, quantity, price, product='MIS'):
        self.placed.append({'kind': 'LIMIT', 'symbol': tradingsymbol, 'txn': transaction_type,
                            'qty': quantity, 'price': price})
        return {'success': True, 'order_id': self._new_id()}

    def place_equity_sl_order(self, tradingsymbol, transaction_type, quantity, trigger_price, product='MIS'):
        self.placed.append({'kind': 'SL', 'symbol': tradingsymbol, 'txn': transaction_type,
                            'qty': quantity, 'price': trigger_price})
        return {'success': True, 'order_id': self._new_id()}

    def cancel_order(self, order_id, variety=None):
        self.cancelled.append(str(order_id))
        return {'success': True}

    def get_order_status(self, order_id):
        entry = self.fills.get(str(order_id))
        if entry is None:
            return {'success': True, 'status': 'OPEN', 'filled_quantity': 0, 'average_price': 0}
        status, filled, avg = entry
        return {'success': True, 'status': status, 'filled_quantity': filled, 'average_price': avg}


@pytest.fixture
def algo(tmp_path, monkeypatch):
    a = TMFAlgo('test-user')
    # History/state writes must not touch the real live-algo files.
    monkeypatch.setattr('trading_app.algo.thirty_min_fakeout.tmf_algo.HISTORY_FILE',
                        str(tmp_path / 'hist.json'))
    monkeypatch.setattr('trading_app.algo.thirty_min_fakeout.tmf_algo.ALL_HISTORY_FILE',
                        str(tmp_path / 'all.json'))
    return a


# ── 1. Universe scope: no options, no indices, no other strategies ──────────

def test_reconcile_ignores_non_tmf_positions(algo):
    """The broker's position book is account-wide. Only NSE cash-market
    scrips inside TMF_STOCK_UNIVERSE belong to this strategy."""
    svc = FakeService(net=[
        {'product': 'MIS', 'exchange': 'NFO', 'tradingsymbol': 'NIFTY2680424750PE',
         'quantity': 2600, 'average_price': 170.3},
        {'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'RELIANCE',   # not in the universe
         'quantity': 100, 'average_price': 1400.0},
        {'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'COLPAL',
         'quantity': -237, 'average_price': 2105.0},
        {'product': 'CNC', 'exchange': 'NSE', 'tradingsymbol': 'VOLTAS',     # not intraday
         'quantity': 50, 'average_price': 1334.0},
    ])
    assert set(algo._get_broker_mis_positions(svc)) == {'COLPAL'}


def test_reconcile_leaves_option_position_untouched(algo):
    """The option leg must not be adopted into TMF state, re-armed, or
    squared off by this algo's EOD sweep."""
    svc = FakeService(net=[{'product': 'MIS', 'exchange': 'NFO',
                            'tradingsymbol': 'NIFTY2680424750PE',
                            'quantity': 2600, 'average_price': 170.3}])
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {}}
    algo._reconcile_orphaned_positions(state, force_square_off=True)
    assert state['stocks'] == {}
    assert svc.placed == [] and svc.cancelled == []


# ── 2. Entry LIMIT must be marketable (VOLTAS) ──────────────────────────────

def test_short_entry_limit_is_below_the_market(algo, monkeypatch):
    """VOLTAS 2026-08-03: SHORT trigger 1334.4 fires once price is already
    at 1331.2, so a SELL LIMIT at 1334.4 sits ABOVE the market and can only
    fill if price climbs back — it never did, and the order was cancelled
    unfilled. The limit has to be priced through the market instead."""
    svc = FakeService()
    algo._broker_list = [(1, svc)]
    s = {'direction': 'short', 'trigger': 1334.4, 'sl_level': 1343.6, 'ltp': 1331.2}
    algo._fire_entry('VOLTAS', s, capital_per_trade=100000, algo_active=True)

    order = svc.placed[0]
    assert order['txn'] == 'SELL'
    assert order['price'] < s['ltp'], 'a SELL LIMIT at or above the market is not marketable'
    assert order['price'] < s['trigger']
    assert order['price'] >= s['ltp'] * 0.99, 'slippage cap is too loose'
    assert s['phase'] == 'pending_entry'


def test_long_entry_limit_is_above_the_market(algo):
    svc = FakeService()
    algo._broker_list = [(1, svc)]
    s = {'direction': 'long', 'trigger': 1274.8, 'sl_level': 1268.7, 'ltp': 1276.0}
    algo._fire_entry('JSWSTEEL', s, capital_per_trade=100000, algo_active=True)

    order = svc.placed[0]
    assert order['txn'] == 'BUY'
    assert order['price'] > s['ltp'], 'a BUY LIMIT at or below the market is not marketable'
    assert order['price'] <= s['ltp'] * 1.01


def test_entry_limit_falls_back_to_the_trigger_without_an_ltp(algo):
    svc = FakeService()
    algo._broker_list = [(1, svc)]
    s = {'direction': 'short', 'trigger': 2105.0, 'sl_level': 2116.6}
    algo._fire_entry('COLPAL', s, capital_per_trade=100000, algo_active=True)
    assert svc.placed[0]['price'] < 2105.0


# ── 3. A partially filled exit leg is not an under-filled entry (COLPAL) ────

def test_partially_filled_target_is_booked_not_dropped(algo):
    """COLPAL 2026-08-03: 164 of 237 shares had already exited on the Target
    leg when the sweep ran. Reading that as 'the entry filled further' threw
    the 164 away — the app booked ₹2,511 where Kite settled ₹8,152.80."""
    svc = FakeService(
        net=[{'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'COLPAL',
              'quantity': -73, 'average_price': 2105.0}],
        fills={'TGT1': ('OPEN', 164, 2070.6), 'SL1': ('OPEN', 0, 0)},
    )
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {'COLPAL': {
        'phase': 'in_position', 'direction': 'short', 'trigger': 2105.0,
        'sl_level': 2116.6, 'target_level': 2070.6, 'entry_price': 2105.0,
        'qty': 237, 'ltp': 2070.6,
        'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                              'entry_price': 2105.0, 'filled_qty': 237,
                              'sl_order_id': 'SL1', 'target_order_id': 'TGT1'}],
    }}}

    algo._reconcile_orphaned_positions(state, force_square_off=False)

    s = state['stocks']['COLPAL']
    # The 164 that already exited are booked at the Target price.
    assert s['realized_pnl'] == pytest.approx((2105.0 - 2070.6) * 164, abs=0.01)
    # ...and the remaining 73 are still protected, sized to what is open —
    # an SL still standing for 237 would flip the position 164 the wrong way.
    assert s['broker_positions'][0]['filled_qty'] == 73
    assert {o['kind'] for o in svc.placed if o['qty'] == 73} == {'SL', 'LIMIT'}
    assert {'SL1', 'TGT1'} <= set(svc.cancelled), 'the stale, over-sized legs must be pulled'
    # Together with the 73 the re-armed Target will book on its own fill, the
    # full 237 reaches the P&L — Kite's ₹8,152.80, not the old ₹2,511.
    final = (2105.0 - 2070.6) * 73
    assert s['realized_pnl'] + final == pytest.approx(8152.8, abs=0.01)


def test_entry_still_filling_rearms_upward(algo):
    """The original case the sweep was written for still works: the broker
    holds MORE than this app tracked, because the entry kept filling."""
    svc = FakeService(
        net=[{'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'MAZDOCK',
              'quantity': -210, 'average_price': 2378.8}],
    )
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {'MAZDOCK': {
        'phase': 'in_position', 'direction': 'short', 'sl_level': 2400.0,
        'target_level': 2350.0, 'entry_price': 2378.8, 'qty': 50, 'ltp': 2378.0,
        'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                              'entry_price': 2378.8, 'filled_qty': 50,
                              'sl_order_id': 'SL1', 'target_order_id': 'TGT1'}],
    }}}

    algo._reconcile_orphaned_positions(state, force_square_off=False)

    s = state['stocks']['MAZDOCK']
    assert s['broker_positions'][0]['filled_qty'] == 210
    assert s.get('realized_pnl') is None, 'nothing exited — nothing to book'
    assert {o['qty'] for o in svc.placed} == {210}


# ── 4. A rejected square-off is not an exit ─────────────────────────────────

def test_rejected_square_off_is_not_booked_as_a_fill(algo):
    """2026-08-03: the 15:18 cutoff fell past Zerodha's 15:10 MIS deadline,
    every square-off was rejected, and the requested (never-traded) padded
    price was booked anyway — DALBHARAT went in at -₹4,504 on no fill."""
    class RejectingService(FakeService):
        def place_equity_order(self, *a, **kw):
            return {'success': False, 'error': 'Intraday orders (MIS) are allowed only till 3:10 PM.'}

    svc = RejectingService()
    algo._broker_list = [(1, svc)]
    s = {'phase': 'in_position', 'direction': 'short', 'sl_level': 1846.6,
         'target_level': 1795.0, 'entry_price': 1829.0, 'qty': 273, 'ltp': 1827.2,
         'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                               'entry_price': 1829.0, 'filled_qty': 273,
                               'sl_order_id': 'SL1', 'target_order_id': 'TGT1'}]}

    algo._square_off('DALBHARAT', s)

    assert s.get('realized_pnl') is None, 'a rejected order must not book a P&L'
    assert s['broker_positions'][0].get('closed') is not True
    assert s['phase'] == 'in_position'
    assert 'REJECTED' in s['exit_reason']


def test_broker_auto_square_off_is_booked_from_the_position_book(algo):
    """The other half of not inventing an exit: once the app's own square-off
    is rejected, Zerodha closes the position itself at 15:20. Those are the
    real DALBHARAT numbers from Kite — sold 273 @ 1,829.00, bought back @
    1,828.87, +₹35.90 — against the -₹4,504.50 the invented exit booked."""
    svc = FakeService(net=[{
        'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'DALBHARAT',
        'quantity': 0, 'average_price': 0.0,
        'buy_quantity': 273, 'buy_price': 1828.87, 'buy_value': 499281.10,
        'sell_quantity': 273, 'sell_price': 1829.00, 'sell_value': 499317.00,
        'pnl': 35.90,
    }])
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {'DALBHARAT': {
        'phase': 'in_position', 'direction': 'short', 'sl_level': 1846.6,
        'target_level': 1795.0, 'entry_price': 1829.0, 'qty': 273, 'ltp': 1827.2,
        'exit_reason': 'Square-off REJECTED — still open at broker (...)',
        'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                              'entry_price': 1829.0, 'filled_qty': 273}],
    }}}

    algo._book_closed_at_broker(state)

    s = state['stocks']['DALBHARAT']
    assert s['exit_price'] == 1828.87
    assert s['realized_pnl'] == 35.90, 'the broker states the realised figure — use it'
    assert s['phase'] == 'done'
    assert s['exit_reason'] == 'Time Exit (broker auto square-off)'


def test_long_auto_square_off_books_the_sell_side(algo):
    """JSWSTEEL from Kite: bought 15 @ 1,274.80, sold @ 1,281.50, +₹100.50 —
    the app had booked -₹112.50 at an exit price that never traded."""
    svc = FakeService(net=[{
        'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'JSWSTEEL',
        'quantity': 0, 'average_price': 0.0,
        'buy_quantity': 15, 'buy_price': 1274.80, 'buy_value': 19122.00,
        'sell_quantity': 15, 'sell_price': 1281.50, 'sell_value': 19222.50,
        'pnl': 100.50,
    }])
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {'JSWSTEEL': {
        'phase': 'in_position', 'direction': 'long', 'sl_level': 1268.7,
        'target_level': 1294.7, 'entry_price': 1274.8, 'qty': 15, 'ltp': 1280.1,
        'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                              'entry_price': 1274.8, 'filled_qty': 15}],
    }}}

    algo._book_closed_at_broker(state)

    s = state['stocks']['JSWSTEEL']
    assert s['exit_price'] == 1281.50
    assert s['realized_pnl'] == 100.50
    assert s['phase'] == 'done'


def test_still_open_position_is_not_booked_early(algo):
    """A position the broker has NOT flattened yet must be left alone — the
    sweep runs every tick between the cutoff and 15:30."""
    svc = FakeService(net=[{
        'product': 'MIS', 'exchange': 'NSE', 'tradingsymbol': 'DALBHARAT',
        'quantity': -273, 'average_price': 1829.0,
        'buy_quantity': 0, 'buy_price': 0, 'sell_quantity': 273, 'sell_price': 1829.0,
        'pnl': -1200.0,
    }])
    algo._broker_list = [(1, svc)]
    state = {'date': '2026-08-03', 'stocks': {'DALBHARAT': {
        'phase': 'in_position', 'direction': 'short', 'entry_price': 1829.0, 'qty': 273,
        'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'E1', 'filled': True,
                              'entry_price': 1829.0, 'filled_qty': 273}],
    }}}

    algo._book_closed_at_broker(state)

    s = state['stocks']['DALBHARAT']
    assert s.get('realized_pnl') is None
    assert s['phase'] == 'in_position'


def test_square_off_without_any_price_reference_does_not_crash(algo):
    """An orphan recovered with no setup behind it has no sl_level — reading
    it as a dict key aborted the whole 2026-08-03 EOD sweep."""
    svc = FakeService()
    algo._broker_list = [(1, svc)]
    s = {'phase': 'in_position', 'direction': 'long', 'entry_price': 170.3, 'qty': 2600,
         'broker_positions': [{'broker_idx': 1, 'entry_order_id': 'RECONCILED', 'filled': True,
                               'entry_price': 170.3, 'filled_qty': 2600}]}

    algo._square_off('SOMETHING', s)   # must not raise

    assert svc.placed == []
    assert s['phase'] == 'in_position'


# ── 4. A stale broker session must not silently eat the day (2026-08-20) ────
#
# The thread caches its KiteService objects at 9:15, and a Kite access token
# lasts one trading day. On 2026-08-20 the app came up at 08:03 and the daily
# browser login landed at 08:54, so the cached session held a token that was
# already dead while a valid one sat in env/Mine.env. Every entry from 10:47
# was rejected with "Incorrect `api_key` or `access_token`" and 360ONE, PFC
# and BDL were each marked done with a bare "Entry order placement failed".

_KITE_AUTH_ERROR = 'Incorrect `api_key` or `access_token`.'
_TICK_SIZE_ERROR = ('Tick size for this script is 0.10. Kindly enter price in '
                    'the multiple of tick size for this script')


class RejectingService(FakeService):
    """A broker that rejects every order with one fixed message."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def place_equity_order(self, tradingsymbol, transaction_type, quantity, price, product='MIS'):
        self.placed.append({'kind': 'LIMIT', 'symbol': tradingsymbol, 'txn': transaction_type,
                            'qty': quantity, 'price': price})
        return {'success': False, 'error': self.error}


def test_auth_errors_are_told_apart_from_real_rejections():
    from trading_app.algo.thirty_min_fakeout.tmf_algo import _is_auth_error
    assert _is_auth_error(_KITE_AUTH_ERROR)
    assert _is_auth_error('Invalid session; please re-login')
    # A price the exchange refused is a rejection to respect, not a session to
    # rebuild — retrying it just sends the same bad price again.
    assert not _is_auth_error(_TICK_SIZE_ERROR)
    assert not _is_auth_error('Insufficient funds')
    assert not _is_auth_error(None)


def test_entry_is_retried_on_a_fresh_session_after_an_auth_rejection(algo, monkeypatch):
    """The trade the trigger fired for must survive a token refresh."""
    stale, fresh = RejectingService(_KITE_AUTH_ERROR), FakeService()
    algo._broker_list = [(1, stale)]
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: [(1, fresh)])

    s = {'direction': 'long', 'trigger': 1325.0, 'sl_level': 1315.0, 'ltp': 1325.0}
    algo._fire_entry('BDL', s, capital_per_trade=100000, algo_active=True)

    assert len(stale.placed) == 1, 'the stale session should be tried exactly once'
    assert len(fresh.placed) == 1, 'the rebuilt session should carry the retry'
    assert s['phase'] == 'pending_entry'
    assert s['broker_positions'][0]['broker_idx'] == 1
    # Same order, not a re-priced one — this is still the trigger's own trade.
    assert fresh.placed[0]['price'] == stale.placed[0]['price']
    assert fresh.placed[0]['qty'] == stale.placed[0]['qty']


def test_a_genuine_rejection_is_not_retried(algo, monkeypatch):
    """A tick-size rejection is the exchange refusing this price. Rebuilding
    the session and sending it again would only get it refused twice."""
    svc = RejectingService(_TICK_SIZE_ERROR)
    algo._broker_list = [(1, svc)]
    rebuilt = []
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: rebuilt.append(1) or [(1, svc)])

    s = {'direction': 'long', 'trigger': 1325.0, 'sl_level': 1315.0, 'ltp': 1325.0}
    algo._fire_entry('BDL', s, capital_per_trade=100000, algo_active=True)

    assert rebuilt == [], 'a price rejection must not trigger a session rebuild'
    assert len(svc.placed) == 1
    assert s['phase'] == 'done'


def test_failed_entry_reason_carries_the_brokers_own_words(algo, monkeypatch):
    """"Entry order placement failed" alone cannot tell a dead login from a
    refused price — the difference is a log dig hours later."""
    svc = RejectingService(_KITE_AUTH_ERROR)
    algo._broker_list = [(1, svc)]
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: [(1, svc)])

    s = {'direction': 'short', 'trigger': 1211.2, 'sl_level': 1222.9, 'ltp': 1211.0}
    algo._fire_entry('360ONE', s, capital_per_trade=100000, algo_active=True)

    assert s['phase'] == 'done'
    assert s['exit_reason'].startswith('Entry order placement failed')
    assert 'access_token' in s['exit_reason']


def test_stale_session_is_alerted_once_not_once_per_stock(algo, monkeypatch):
    """A dead login fails every stock in the universe. Twenty identical
    alerts is how the one that mattered gets scrolled past."""
    sent = []
    monkeypatch.setattr('trading_app.service.notification_service.create_notification',
                        lambda **kw: sent.append(kw) or 1)
    svc = RejectingService(_KITE_AUTH_ERROR)
    algo._broker_list = [(1, svc)]
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: [(1, svc)])

    for symbol in ('360ONE', 'PFC', 'BDL'):
        algo._fire_entry(symbol, {'direction': 'long', 'trigger': 400.0,
                                  'sl_level': 395.0, 'ltp': 400.0},
                         capital_per_trade=100000, algo_active=True)

    assert len(sent) == 1
    assert sent[0]['category'] == 'tmf_order_failed'


def test_a_failed_positions_read_rebuilds_the_session_before_a_trigger_fires(algo, monkeypatch):
    """The 30s reconcile is the earliest sight of a dead session — rebuilding
    there means the next trigger goes out on a live token, with no trade
    riding on the retry."""
    class DeadKite:
        def positions(self):
            raise Exception(_KITE_AUTH_ERROR)

    dead = FakeService()
    dead.kite = DeadKite()
    algo._broker_list = [(1, dead)]
    fresh = FakeService()
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: [(1, fresh)])

    assert algo._get_broker_mis_positions(dead) == {}
    assert algo._broker_list == [(1, fresh)], 'auth failure should rebuild the sessions'


def test_a_non_auth_positions_failure_does_not_churn_the_session(algo, monkeypatch):
    class FlakyKite:
        def positions(self):
            raise Exception('Read timed out')

    flaky = FakeService()
    flaky.kite = FlakyKite()
    algo._broker_list = [(1, flaky)]
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: pytest.fail('rebuilt on a timeout'))

    assert algo._get_broker_mis_positions(flaky) == {}
    assert algo._broker_list == [(1, flaky)]


# ── 8. Paper mode (TMF_MODE=paper): record everything, place nothing ──────────

class ExplodingService(FakeService):
    """A broker session no paper path may ever reach."""

    def place_equity_order(self, *a, **k):
        raise AssertionError('paper mode placed a real order')

    def place_equity_sl_order(self, *a, **k):
        raise AssertionError('paper mode placed a real SL order')

    def cancel_order(self, *a, **k):
        raise AssertionError('paper mode cancelled a real order')

    def get_orderbook_by_id(self):
        raise AssertionError('paper mode read a real orderbook')


@pytest.fixture
def paper(algo, monkeypatch):
    monkeypatch.setattr(algo, '_uvar', lambda key, default='': 'paper' if key == 'TMF_MODE' else default)
    monkeypatch.setattr(algo, '_compute_target', lambda *a, **k: 1300.0)
    return algo


def _paper_round_trip(algo, svc):
    """Trigger → simulated fill → in_position, through the same tick path a
    live entry takes."""
    s = {'direction': 'short', 'trigger': 1334.4, 'sl_level': 1343.6, 'ltp': 1331.2}
    algo._fire_entry('VOLTAS', s, capital_per_trade=100000, algo_active=True)
    assert s['phase'] == 'pending_entry'
    algo._check_entry_fill(None, False, 'VOLTAS', s, {}, now_mins=660, cutoff_mins=905)
    return s


def test_paper_entry_fills_at_the_crossing_price_and_places_nothing(paper):
    """Even with a live-armed broker in the list, paper sends it nothing —
    and it does not need TMF_ALGO_ACTIVE either."""
    svc = ExplodingService()
    paper._broker_list = [(1, svc)]
    s = _paper_round_trip(paper, svc)

    assert s['mode'] == 'paper'
    assert s['phase'] == 'in_position'
    assert s['entry_price'] == 1331.2, 'paper fills at the price that crossed the trigger'
    assert s['target_level'] == 1300.0
    leg = s['broker_positions'][0]
    assert leg['paper'] is True and leg['broker_idx'] == 0
    assert leg['sl_order_id'] is None and leg['target_order_id'] is None
    assert svc.placed == [] and svc.cancelled == []


def test_paper_entry_needs_neither_kill_switch_nor_broker(paper):
    paper._broker_list = []
    s = {'direction': 'long', 'trigger': 1274.8, 'sl_level': 1268.7, 'ltp': 1276.0}
    paper._fire_entry('BDL', s, capital_per_trade=100000, algo_active=False)
    assert s['phase'] == 'pending_entry'
    assert s['broker_positions'][0]['paper'] is True


def test_paper_sl_is_watched_on_the_ltp_and_booked_at_the_level(paper):
    svc = ExplodingService()
    paper._broker_list = [(1, svc)]
    s = _paper_round_trip(paper, svc)

    paper._mark_to_market(s, 1340.0)          # between SL and target: nothing
    paper._check_position_exit('VOLTAS', s, {})
    assert s['phase'] == 'in_position'

    paper._mark_to_market(s, 1344.0)          # through the stop
    paper._check_position_exit('VOLTAS', s, {})
    assert s['phase'] == 'done'
    assert s['exit_reason'] == 'SL Hit'
    assert s['exit_price'] == 1343.6
    qty = s['qty']
    assert s['realized_pnl'] == round((1331.2 - 1343.6) * qty, 2)
    assert svc.placed == [] and svc.cancelled == []


def test_paper_target_is_watched_on_the_ltp(paper):
    svc = ExplodingService()
    paper._broker_list = [(1, svc)]
    s = _paper_round_trip(paper, svc)
    paper._mark_to_market(s, 1299.0)
    paper._check_position_exit('VOLTAS', s, {})
    assert s['phase'] == 'done' and s['exit_reason'] == 'Target Hit'
    assert s['exit_price'] == 1300.0


def test_paper_square_off_books_the_last_mark(paper, tmp_path):
    import json
    svc = ExplodingService()
    paper._broker_list = [(1, svc)]
    s = _paper_round_trip(paper, svc)
    paper._mark_to_market(s, 1320.5)
    paper._square_off('VOLTAS', s)
    assert s['phase'] == 'done' and s['exit_reason'] == 'Time Exit'
    assert s['exit_price'] == 1320.5
    assert svc.placed == [] and svc.cancelled == []

    rows = json.load(open(tmp_path / 'all.json'))
    assert rows[0]['mode'] == 'paper'
    assert rows[0]['reason'] == 'Time Exit'


def test_live_records_are_tagged_live(algo, monkeypatch, tmp_path):
    """The Book column reads `mode`; a live leg must say so explicitly."""
    import json
    monkeypatch.setattr(algo, '_uvar', lambda key, default='': default)
    svc = FakeService()
    algo._broker_list = [(1, svc)]
    s = {'direction': 'long', 'trigger': 100.0, 'sl_level': 99.0,
         'broker_positions': [{'broker_idx': 1, 'filled': True, 'entry_price': 100.0, 'filled_qty': 10}]}
    algo._record_exit('X', s, s['broker_positions'][0], 101.0, 'Target Hit')
    assert json.load(open(tmp_path / 'all.json'))[0]['mode'] == 'live'


def test_a_live_leg_is_still_managed_at_the_broker_after_the_flip_to_paper(paper):
    """The leg decides, not the flag: flipping to paper mid-day must not
    orphan a position that is already at the broker."""
    svc = FakeService()
    paper._broker_list = [(1, svc)]
    s = {'direction': 'short', 'trigger': 1334.4, 'sl_level': 1343.6, 'ltp': 1331.2, 'qty': 100,
         'phase': 'in_position', 'entry_price': 1331.0, 'target_level': 1300.0,
         'broker_positions': [{'broker_idx': 1, 'filled': True, 'entry_price': 1331.0, 'filled_qty': 100,
                               'entry_order_id': '1', 'sl_order_id': '2', 'target_order_id': '3'}]}
    paper._square_off('VOLTAS', s)
    assert svc.cancelled == ['2', '3']
    assert svc.placed and svc.placed[0]['txn'] == 'BUY'


# ── Margin-refused entry drops that one stock to paper ──────────────────────

_MARGIN_ERROR = ('Insufficient funds. Margin required: 761579.00. Margin available: '
                 '685325.44. Add 76253.56 to place this order.')


def test_margin_refused_entry_is_taken_on_paper(algo, monkeypatch, tmp_path):
    """2026-10-12: 360ONE, BDL and MAZDOCK were refused for margin and simply
    dropped. That stock is now taken on paper at the crossing price, watched
    on the LTP and booked in the paper book — TMF_MODE itself stays live."""
    import json
    svc = RejectingService(_MARGIN_ERROR)
    algo._broker_list = [(1, svc)]
    monkeypatch.setattr(algo, '_get_active_brokers', lambda: [(1, svc)])
    monkeypatch.setattr(algo, '_compute_target', lambda *a, **k: 1050.0)

    s = {'direction': 'short', 'trigger': 1058.4, 'sl_level': 1065.8, 'ltp': 1058.0}
    algo._fire_entry('360ONE', s, capital_per_trade=100000, algo_active=True)

    assert len(svc.placed) == 1, 'one live attempt, no retry'
    assert s['mode'] == 'paper' and s['phase'] == 'pending_entry'
    assert 'Insufficient funds' in s['paper_fallback']
    leg = s['broker_positions'][0]
    assert leg['paper'] is True and leg['broker_idx'] == 0 and leg['entry_price'] == 1058.0
    assert algo._mode() == 'live'

    algo._check_entry_fill(None, False, '360ONE', s, {}, now_mins=660, cutoff_mins=905)
    assert s['phase'] == 'in_position'
    algo._mark_to_market(s, 1049.0)
    algo._check_position_exit('360ONE', s, {})
    assert s['phase'] == 'done'
    assert s['exit_reason'] == 'Target Hit (paper — margin)'
    assert len(svc.placed) == 1, 'nothing reaches the broker after the fallback'

    rec = json.load(open(tmp_path / 'hist.json'))
    rec = rec[-1] if isinstance(rec, list) else rec
    assert rec['mode'] == 'paper' and 'Insufficient funds' in rec['paper_fallback']


def test_margin_errors_are_told_apart():
    from trading_app.algo.thirty_min_fakeout.tmf_algo import _is_margin_error
    assert _is_margin_error(_MARGIN_ERROR)
    assert not _is_margin_error(_TICK_SIZE_ERROR)
    assert not _is_margin_error(_KITE_AUTH_ERROR)


# ── the SL level traded before the entry (2026-12-10, BAJAJHLDNG) ────────────

class _MinuteProvider:
    """Today's 1-minute bars and a last price; counts the candle reads."""

    def __init__(self, bars, ltp, fail=False):
        self.bars, self.last, self.fail, self.reads = bars, ltp, fail, 0

    def historical_data(self, instrument_token, from_date, to_date, interval, use_cache=True):
        self.reads += 1
        if self.fail:
            raise RuntimeError('429')
        assert use_cache is False
        day = __import__('datetime').date.today().isoformat()
        return [{'date': f'{day} {t}:00', 'open': o, 'high': h, 'low': l, 'close': c, 'volume': 1}
                for t, o, h, l, c in self.bars]

    def ltp(self, tokens):
        return {t: {'last_price': self.last} for t in tokens}


_SPIKE = [('10:30', 11830, 11900, 11813, 11814),          # before the watch window: its high does not count
          ('10:58', 11820, 11848, 11815, 11839), ('10:59', 11837, 11856, 11762, 11783)]


def _watching_tick(algo, provider, direction='short', trigger=11776.0, sl=11850.0):
    s = {'phase': 'watching', 'direction': direction, 'trigger': trigger, 'sl_level': sl}
    algo._broker_list = []
    algo._tick(provider, True, {'stocks': {'BAJAJHLDNG': s}}, 100000, 905, False, now_mins=10 * 60 + 59)
    return s


def test_a_spike_through_the_sl_that_no_poll_saw_voids_the_setup(paper):
    p = _MinuteProvider(_SPIKE, 11769.0)
    s = _watching_tick(paper, p)
    assert s['phase'] == 'done' and s['exit_reason'] == 'Invalidated (SL hit before entry)'
    assert 'broker_positions' not in s and p.reads == 1


def test_without_the_spike_the_entry_goes_out_as_before(paper):
    bars = _SPIKE[:2] + [('10:59', 11837, 11849, 11762, 11783)]        # a point short of the SL; 10:30's 11,900 is too early
    s = _watching_tick(paper, _MinuteProvider(bars, 11769.0))
    assert s['phase'] == 'in_position' and s['entry_price'] == 11769.0


def test_a_long_reads_the_low_and_an_unreadable_feed_leaves_the_entry_alone(paper):
    bars = [('10:50', 100, 101, 94.9, 100)]
    s = _watching_tick(paper, _MinuteProvider(bars, 103.0), 'long', 102.0, 95.0)
    assert s['exit_reason'] == 'Invalidated (SL hit before entry)'
    s = _watching_tick(paper, _MinuteProvider([], 103.0, fail=True), 'long', 102.0, 95.0)
    assert s['phase'] == 'in_position'


def test_the_candles_are_read_only_when_a_trigger_is_crossed(paper):
    p = _MinuteProvider(_SPIKE, 11800.0)                                 # between the trigger and the SL
    assert _watching_tick(paper, p)['phase'] == 'watching' and p.reads == 0


# ── a level a paper leg touched between two polls (2026-12-22, MUTHOOTFIN) ───

def _at(monkeypatch, hms):
    import trading_app.algo.thirty_min_fakeout.tmf_algo as mod

    class _Clock(mod.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(f'2026-12-22T{hms}')
    monkeypatch.setattr(mod, 'datetime', _Clock)


def test_a_paper_stop_touched_between_two_polls_is_taken_when_the_minute_closes(paper, monkeypatch):
    """The 11:23 minute dipped to 2,417.3 through a 2,417.8 stop and closed 2,420.0; no poll read it and paper held on
    to 12:20. The entry minute's own low is before the fill and must not count."""
    import pandas as pd
    bars = pd.DataFrame({'high': [2431.2, 2421.6, 2420.7], 'low': [2410.0, 2419.0, 2417.3], 'close': [2430.8, 2419.7, 2420.0]},
                        index=pd.to_datetime(['2026-12-22 10:48', '2026-12-22 11:22', '2026-12-22 11:23']))
    asked, now = [], ['']
    monkeypatch.setattr(paper, '_fetch_today_candles',
                        lambda *a, **k: asked.append(now[0]) or bars[bars.index.strftime('%H:%M') <= now[0][:5]])
    s = {'phase': 'in_position', 'direction': 'long', 'sl_level': 2417.8, 'target_level': 2456.8, 'entry_time': '2026-12-22T10:48:48',
         'entry_price': 2431.1,
         'broker_positions': [{'broker_idx': 0, 'paper': True, 'filled': True, 'entry_price': 2431.1, 'filled_qty': 205}]}

    def poll(hms, ltp):
        now[0] = hms
        _at(monkeypatch, hms)
        s['ltp'] = ltp
        paper._paper_minutes(None, True, 'MUTHOOTFIN', s)
        paper._check_position_exit('MUTHOOTFIN', s, {})
    poll('11:00:10', 2440.0)                      # far from both levels: no request
    assert asked == []
    poll('11:22:30', 2420.0)
    poll('11:23:05', 2420.2)                      # the 11:22 bar: no touch
    assert asked == ['11:23:05'] and s['phase'] == 'in_position'
    poll('11:23:40', 2420.0)
    assert len(asked) == 1
    poll('11:24:05', 2421.0)
    assert s['phase'] == 'done' and s['exit_reason'] == 'SL Hit' and s['exit_price'] == 2417.8
