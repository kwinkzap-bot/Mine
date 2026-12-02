"""2nd 30-Sec Candle — the live order path (since 2026-12-02).

The algo (``second_candle_algo``) decides; this module is the only place it
talks to a broker. It is reached for two things only:

* an ENTRY while ``SC_MODE=live`` (read at the entry, the tab's Live/Paper
  toggle — default ``paper``), and
* the EXIT of a trade that carries live legs, whatever the toggle says now —
  **the leg decides, not the flag**: a position at a broker is flattened there
  even if the tab went back to Paper meanwhile.

A paper entry never imports this module, so it never reads a ``BROKER_*``
variable (``tests/test_second_candle_paper_only.py`` holds that).

Per account (``BROKER_N_ACTIVE`` + ``BROKER_N_SC_ACTIVE=true``, zerodha/fyers
only, sized by ``BROKER_N_SC_LOTS`` — unset is refused, never guessed): a
MARKET BUY of the strike the algo priced, through
``_dispatch_order_to_brokers(strategy='sc')`` (its own flag, no automatic
``entry − 20`` stop), stored as ``strategy='op'`` / ``source='sc'`` records so
the /orderplacement strip, ✕ and Exit see them. Then an SL-M **backstop** at
``fill − SC_BACKSTOP_X (1.5) × index risk`` — the floor if the app is down,
not the exit; the exit is the index SL / target / cut-off, sold at market via
``exit_selected_records`` capped at the leg's own quantity.
"""
import json
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger('trading_app.algo.second_candle.second_candle_algo')

SYMBOL = 'NIFTY'
_STOPPABLE = ('zerodha', 'fyers')
BACKSTOP_X = 1.5


def _uvar(username: str, name: str, default: str = '') -> str:
    from trading_app.app.utils.user_env import UserEnvManager
    v = UserEnvManager.get_user_var(username, name, default)
    return default if v in (None, '') else str(v).strip()


def _flag(username: str, name: str, default: str = 'false') -> bool:
    return _uvar(username, name, default).lower() in ('true', '1', 'yes')


def mode(username: str) -> str:
    return 'live' if _uvar(username, 'SC_MODE', 'paper').lower() == 'live' else 'paper'


def backstop_x(username: str) -> float:
    try:
        return float(_uvar(username, 'SC_BACKSTOP_X', str(BACKSTOP_X)))
    except (TypeError, ValueError):
        return BACKSTOP_X


def accounts(username: str) -> List[Dict[str, Any]]:
    """The accounts a live entry reaches. ``lots`` is BROKER_N_SC_LOTS (None
    when unset or not a number — such an account is refused)."""
    from trading_app.app.routes.api import is_broker_active
    out = []
    for i in range(1, 21):
        b_type = _uvar(username, f'BROKER_{i}_TYPE').lower()
        if not b_type or not is_broker_active(username, i):
            continue
        if not _flag(username, f'BROKER_{i}_SC_ACTIVE'):
            continue
        try:
            lots = int(_uvar(username, f'BROKER_{i}_SC_LOTS')) or None
        except (TypeError, ValueError):
            lots = None
        out.append({'instance': i, 'type': b_type, 'lots': lots,
                    'name': _uvar(username, f'BROKER_{i}_NAME', f'{b_type} {i}'),
                    'stoppable': b_type in _STOPPABLE})
    return out


def signal_id(trade: Dict[str, Any]) -> str:
    return f"sc-{str(trade.get('entry_time') or '')[:10]}"


# ── alerts ────────────────────────────────────────────────────────────────

def alert(username: str, category: str, title: str, summary: str,
          trade: Optional[Dict[str, Any]] = None) -> None:
    """Bell + Telegram, as CPR Logic does. Never raises."""
    try:
        from trading_app.service.notification_service import create_notification
        data = json.loads(json.dumps({k: (trade or {}).get(k) for k in
                                      ('direction', 'strike', 'option_type', 'entry_spot',
                                       'sl_level', 'target_level', 'mode')}, default=str))
        create_notification(category=category, title=title, summary=(summary or '')[:200], data=data)
    except Exception as e:
        logger.error(f'[SC] notification failed: {e}')
    token, chat = _uvar(username, 'TELEGRAM_BOT_TOKEN'), _uvar(username, 'TELEGRAM_CHAT_ID')
    if not (token and chat):
        return

    def _send():
        try:
            from trading_app.service.telegram_service import TelegramService
            TelegramService(token=token, chat_id=chat).send_text(f'{title}\n{summary}')
        except Exception as e:
            logger.error(f'[SC] Telegram alert failed: {e}')
    threading.Thread(target=_send, daemon=True, name='SCNotify').start()


# ── the contract ──────────────────────────────────────────────────────────

def order_contract_matches(trade: Dict[str, Any]) -> Optional[str]:
    """None when the contract the dispatcher will buy (Kite's nearest expiry
    of this strike) is the one the algo priced; else why not. The dispatcher
    resolves the symbol itself, so a disagreement here would be a real order
    on a contract nobody looked at."""
    try:
        from trading_app.app.routes.api import get_kite
        from trading_app.service.kite_order_services import KiteService
        kite = get_kite()
        if not kite:
            return 'Kite is not logged in — the option symbol cannot be resolved'
        ks = KiteService(kite_instance=kite)
        sym = ks.get_option_symbol(SYMBOL, trade['strike'], trade['option_type'])
        if not sym:
            return f"no Kite contract for NIFTY {trade['strike']} {trade['option_type']}"
        exp = next((o.get('expiry') for o in (ks.get_nfo_instruments(SYMBOL) or [])
                    if o.get('tradingsymbol') == sym), None)
        if exp is None or str(exp)[:10] != str(trade.get('expiry') or '')[:10]:
            return f"Kite's {sym} expires {exp}, the algo priced the {trade.get('expiry')} expiry"
        trade['kite_symbol'] = sym
        return None
    except Exception as e:
        return f'contract check failed: {e}'


# ── entry ─────────────────────────────────────────────────────────────────

def enter(username: str, trade: Dict[str, Any]) -> Dict[str, Any]:
    """Buy the trade's option at every SC account; return its legs, keyed by
    broker instance. A leg with ``qty`` 0 carries an ``error`` and is not held."""
    from trading_app.app.routes.api import _dispatch_order_to_brokers, resolve_standard_lot
    from trading_app.app.order_placement.op_signal_engine import _place_stop_leg, _session, lot_chunks
    from trading_app.app.routes.order_placement_api import OP_STRATEGY
    from trading_app.app.utils.mine_order_store import MineOrderStore

    legs: Dict[str, Any] = {}
    accts = accounts(username)
    if not accts:
        trade['live_error'] = 'no account has BROKER_N_SC_ACTIVE=true'
        return legs
    why = order_contract_matches(trade)
    if why:
        trade['live_error'] = why
        return legs
    lot_size = resolve_standard_lot(SYMBOL)
    if not lot_size:
        trade['live_error'] = 'NIFTY lot size unavailable — no order sent'
        return legs
    session_data = _session(username)
    sid = signal_id(trade)
    risk = abs(float(trade['entry_spot']) - float(trade['sl_level']))
    x = backstop_x(username)

    for a in accts:
        key = str(a['instance'])
        if not a['stoppable'] or not a['lots']:
            legs[key] = {'name': a['name'], 'instance': a['instance'], 'qty': 0, 'open': False,
                         'error': 'not zerodha/fyers' if not a['stoppable'] else 'BROKER_N_SC_LOTS unset'}
            continue
        summary, qty, prices = [], 0, []
        for chunk in lot_chunks(a['lots']):
            try:
                res = _dispatch_order_to_brokers(
                    symbol=SYMBOL, strike=trade['strike'], option_type=trade['option_type'],
                    action='BUY', strategy='sc', username=username, session_data=session_data,
                    lots_for=lambda _i, _n=chunk: _n,
                    gate=lambda i, _b, _w=a['instance']: i == _w)
            except Exception as e:
                logger.error(f"[SC] entry at {a['name']} failed: {e}", exc_info=True)
                res = {'success': False, 'summary': [], 'error': str(e)}
            for b in res.get('summary') or []:
                summary.append(b)
                r = b.get('result') or {}
                if r.get('success'):
                    qty += int(b.get('quantity') or 0)
                    if float(r.get('price') or 0) > 0:
                        prices.append(float(r['price']))
        entry = round(sum(prices) / len(prices), 2) if prices else trade.get('opt_entry_price')
        rec = MineOrderStore.add_order({
            'mode': 'broker', 'symbol': SYMBOL, 'strike': trade['strike'],
            'option_type': trade['option_type'], 'action': 'BUY', 'strategy': OP_STRATEGY,
            'order_type': 'MARKET', 'type': 'MARKET', 'instrument': 'NFO', 'price': 0.0,
            'quantity': qty, 'entry_price': entry, 'status': 'EXECUTED' if qty else 'REJECTED',
            'username': username, 'source': 'sc', 'signal_id': sid, 'leg': 'ENTRY',
            'executed_at': int(time.time() * 1000) if qty else None,
            'broker_order_ids': summary,
        })
        leg = {'name': a['name'], 'instance': a['instance'], 'lots': qty // lot_size if lot_size else 0,
               'qty': qty, 'entry': entry, 'open': qty > 0, 'entry_record': rec['id']}
        if qty:
            trigger = round(entry - x * risk, 1) if (x > 0 and entry) else None
            sl_id = None
            if trigger and trigger > 0.05:
                sig = {'id': sid, 'symbol': SYMBOL, 'strike': trade['strike'],
                       'option_type': trade['option_type'], 'action': 'BUY', 'lot_size': lot_size}
                sl_id = _place_stop_leg(sig, a['instance'], qty // lot_size, trigger,
                                        username, session_data, source='sc')
            leg.update(backstop=trigger, sl_record=sl_id)
            if trigger and trigger > 0.05 and not sl_id:
                alert(username, 'sc_order_failed', f"2nd Candle — no backstop SL at {a['name']}",
                      f'the SL-M at {trigger} was refused; the index stop still exits', trade)
        else:
            leg['error'] = next(((b.get('result') or {}).get('error') for b in summary
                                 if not (b.get('result') or {}).get('success')), None) \
                or (res.get('error') if isinstance(res, dict) else None) or 'refused'
        legs[key] = leg
    return legs


# ── the broker's side of a leg ────────────────────────────────────────────

def fills(username: str, record_id: Optional[str]) -> Optional[tuple]:
    """(status, avg, qty) of one stored order at its broker, or None."""
    if not record_id:
        return None
    from trading_app.app.routes.api import leg_fills
    from trading_app.app.order_placement.op_signal_engine import _session
    from trading_app.app.utils.mine_order_store import MineOrderStore
    rec = MineOrderStore.get_order(record_id)
    if not rec:
        return None
    try:
        rows = leg_fills(rec, username, _session(username))
    except Exception as e:
        logger.debug(f'[SC] fills of {record_id} unavailable: {e}')
        return None
    if not rows:
        return None
    status = 'OPEN' if any(r[0] == 'OPEN' for r in rows.values()) else next(iter(rows.values()))[0]
    qty = sum(int(r[2] or 0) for r in rows.values())
    px = [r[1] for r in rows.values() if r[1]]
    return status, (round(sum(px) / len(px), 2) if px else None), qty


def exit_leg(username: str, trade: Dict[str, Any], leg: Dict[str, Any],
             quote: Optional[float]) -> Dict[str, Any]:
    """Cancel the backstop and sell what this account still holds of this
    trade. Returns the leg's update; ``open`` stays True (with ``exit_error``)
    when the broker refused, so the caller retries. Never raises."""
    from trading_app.app.routes.api import exit_selected_records
    from trading_app.app.order_placement.op_signal_engine import _session
    from trading_app.app.routes.order_placement_api import OP_STRATEGY
    from trading_app.app.utils.mine_order_store import MineOrderStore
    ids = {leg.get('entry_record'), leg.get('sl_record')} - {None}
    try:
        res = exit_selected_records(
            username, _session(username),
            lambda: [o for o in MineOrderStore.get_today_orders() if o.get('id') in ids],
            log_tag=f"SC {signal_id(trade)} {leg['name']}", max_qty=int(leg.get('qty') or 0))
    except Exception as e:
        logger.error(f"[SC] exit at {leg['name']} failed: {e}", exc_info=True)
        return {'open': True, 'exit_error': str(e)}
    errs = res.get('errors') or []
    if errs:
        return {'open': True, 'exit_error': str(errs[0])}
    exits = [ex for ex in (res.get('exits') or []) if int(ex.get('instance') or 0) == int(leg['instance'])]
    if not exits:
        # Nothing left to sell: the broker had already closed it (the backstop,
        # or a hand square-off) — book that fill, not this quote.
        f = fills(username, leg.get('sl_record'))
        if f and f[0] == 'EXECUTED' and f[2] > 0:
            return {'open': False, 'exit': f[1], 'exit_confirmed': True,
                    'exit_reason': 'backstop SL-M filled at the broker'}
        return {'open': False, 'exit': quote, 'exit_reason': 'already flat at the broker — fill unknown'}
    rec = MineOrderStore.add_order({
        'mode': 'broker', 'symbol': SYMBOL, 'strike': trade['strike'],
        'option_type': trade['option_type'], 'action': exits[0].get('side') or 'SELL',
        'strategy': OP_STRATEGY, 'order_type': 'MARKET', 'type': 'MARKET', 'instrument': 'NFO',
        'price': None, 'quantity': sum(int(e.get('quantity') or 0) for e in exits),
        'status': 'OPEN', 'username': username, 'source': 'sc',
        'signal_id': signal_id(trade), 'leg': 'EXIT',
        'broker_order_ids': [{'broker': e.get('broker'), 'instance': leg['instance'], 'order_id': oid,
                              'success': True, 'quantity': int(e.get('quantity') or 0)}
                             for e in exits for oid in (e.get('order_ids') or [])],
    })
    return {'open': False, 'exit': quote, 'exit_record': rec['id'], 'exit_error': None}


def backstop_filled(username: str, leg: Dict[str, Any]) -> Optional[float]:
    """The fill price when this leg's backstop SL-M has executed, else None."""
    if not (leg.get('open') and leg.get('sl_record')):
        return None
    f = fills(username, leg['sl_record'])
    if f and f[0] == 'EXECUTED' and f[2] > 0:
        return f[1]
    return None


def settle(username: str, legs: Dict[str, Any], wait_secs: float = 12.0,
           sleep: Callable[[float], None] = time.sleep) -> bool:
    """Read the real entry / exit fills back onto the legs, waiting up to
    ``wait_secs`` for the order book. True when every held leg is confirmed."""
    deadline = time.monotonic() + wait_secs
    while True:
        pending = False
        for leg in legs.values():
            if not leg.get('qty'):
                continue
            if not leg.get('entry_confirmed'):
                f = fills(username, leg.get('entry_record'))
                if f and f[0] == 'EXECUTED' and f[1]:
                    leg.update(entry=f[1], entry_confirmed=True)
                else:
                    pending = True
            if not leg.get('exit_confirmed'):
                f = fills(username, leg.get('exit_record'))
                if f and f[0] == 'EXECUTED' and f[1]:
                    leg.update(exit=f[1], exit_confirmed=True)
                else:
                    pending = True
        if not pending or time.monotonic() >= deadline:
            return not pending
        sleep(1.5)
