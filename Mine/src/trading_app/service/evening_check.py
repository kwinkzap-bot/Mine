"""The evening check: every live algo's trades of the day beside its own backtest, in one message.

It is the ⚖ Compare page run for every tab at once (``routes/api._compare_today``; no rule is re-stated here), read for
what a person must look at: a trade only one side took, an entry or exit that differs, an order the broker refused, an
order sent late, an algo that never ran. Prices a few points apart on the same trade are not a problem and are only in
the ₹ totals. It reads candles and the algos' own records and sends no order.

Saved as ``data/evening_check/<date>.json`` and sent once to the bell and Telegram. ``EVENING_CHECK=false`` turns it off.
Not covered, because they have no replay: ATM Straddle, EMA Confluence, Swing Momentum, Telegram calls, Option Selling.
"""
import json
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path
from statistics import median
from typing import Any, Callable, Dict, List, Optional, Tuple

from trading_app.app.utils.logger import logger

DIR = Path(__file__).resolve().parents[1] / 'data' / 'evening_check'
LATE_SECS = 8           # an order this long after the close it was decided on is late (2-5 s is normal)
LATE_SECS_STOCK = 20    # Stock Option reads its stocks one after another: 5-15 s is normal
SHOW = 8                # problems written out in the message; the rest are counted
_lock = threading.Lock()


# ── reading one algo's answer ────────────────────────────────────────────

def _hm(v: Any) -> Optional[int]:
    return int(v[:2]) * 60 + int(v[3:5]) if v else None


def _rupees(t: Optional[Dict[str, Any]], r: Dict[str, Any]) -> Optional[float]:
    """One trade's ₹ before charges, on the Compare page's footing: one lot (30-Min Fakeout: its own quantity)."""
    if not t:
        return None
    if r['basis'] == 'equity':
        if None in (t.get('index_entry'), t.get('index_exit')) or not t.get('qty'):
            return None
        return (t['index_exit'] - t['index_entry']) * (-1 if t['side'] == 'SELL' else 1) * t['qty']
    if r['basis'] != 'option':
        return None
    if t.get('lot'):
        return t['points'] * t['lot'] if t.get('points') is not None else None
    if None in (t.get('entry_premium'), t.get('exit_premium')) or not r.get('lot'):
        return None
    return (t['exit_premium'] - t['entry_premium']) * r['lot']


def _lag(x: Dict[str, Any]) -> Optional[int]:
    """Seconds from the close to the order. The chassis records only the order's own seconds, so whole minutes
    late are added from the two entry times; Stock Option records the full figure."""
    lv, bt = x['live'], x['backtest']
    if not lv or lv.get('entry_lag') is None:
        return None
    late = 0
    if 'sid' not in lv and bt and bt.get('entry_time') and lv.get('entry_time'):
        late = max(0, _hm(lv['entry_time']) - _hm(bt['entry_time']))
    return int(lv['entry_lag']) + 60 * late


def _problem(x: Dict[str, Any]) -> Optional[str]:
    """What is wrong with one pair, in words, or None."""
    lv, bt, st = x['live'], x['backtest'], x['status']
    if lv and lv.get('status') == 'failed':
        return f"order failed: {lv.get('reason') or 'no reason recorded'}"
    if st in ('match', 'fill', 'not_running'):
        return None
    missed = lv and lv.get('status') == 'missed'
    if missed and (not bt or 'blackout' in str(lv.get('reason') or '')):
        return None                                  # neither side traded, or an RBI window the user chose
    if missed:
        return f"missed, the backtest entered at {bt['entry_time']}: {lv.get('reason') or 'no reason recorded'}"
    if st == 'backtest_only':
        return f"missed, the backtest entered at {bt['entry_time']}" + (f" ({x['note']})" if x.get('note') else '')
    if st == 'live_only':
        return 'live traded, the backtest did not' + (f" ({x['note']})" if x.get('note') else '')
    return 'differs: ' + '; '.join(f"{d['field'].lower()} {d['live']}, backtest {d['backtest']}" for d in x['diffs'] if not d.get('fill'))


def _is_trade(t: Optional[Dict[str, Any]]) -> bool:
    return bool(t) and t.get('status') not in ('missed', 'failed')


def read(key: str, label: str, r: Dict[str, Any]) -> Dict[str, Any]:
    """One algo's answer as the check keeps it: its problems, its orders' delays and its ₹ on both sides."""
    out = {'key': key, 'label': label, 'trades': 0, 'real': 0, 'same': 0, 'not_watching': 0, 'problems': [], 'lags': [],
           'live': 0.0, 'backtest': 0.0, 'uncounted': 0, 'real_live': 0.0, 'real_backtest': 0.0}
    if r.get('enabled') and not r.get('ran'):
        out['problems'].append({'what': f'{label}: switched on, but it did not run today', 'real': r.get('mode') == 'live'})
    limit = LATE_SECS_STOCK if key.startswith('so') else LATE_SECS
    for x in r['rows']:
        lv, bt = x['live'], x['backtest']
        t = lv or bt
        # A trade live never took would have been real money when the algo is live now.
        real = (lv.get('mode') if _is_trade(lv) else r.get('mode')) == 'live'
        who = f"{label}: " + ' '.join(str(v) for v in (t.get('symbol'), t['side'], t.get('entry_time') or t.get('signal_bar')) if v)
        if x['status'] == 'not_running':
            out['not_watching'] += 1
            continue
        if _is_trade(lv):
            out['trades'] += 1
            out['real'] += real
        why = _problem(x)
        lag = _lag(x)
        if lag is not None:
            out['lags'].append([lag, who])
        if why:
            out['problems'].append({'what': f'{who}: {why}', 'real': real})
        elif _is_trade(lv):
            out['same'] += 1
        if lag is not None and lag >= limit:
            out['problems'].append({'what': f'{who}: order sent {lag} s after the close', 'real': real, 'late': True})
        # ₹ only where both sides can be read: a trade one side did not take counts as 0 there.
        a, b = _rupees(lv, r) if _is_trade(lv) else 0.0, _rupees(bt, r) if bt else 0.0
        if a is None or b is None:
            out['uncounted'] += 1
            continue
        out['live'] += a
        out['backtest'] += b
        if real:
            out['real_live'] += a
            out['real_backtest'] += b
    return out


# ── the whole day ────────────────────────────────────────────────────────

def algos(user: str) -> List[Tuple[str, str]]:
    """[(compare key, name)] of every algo that has a replay."""
    from trading_app.algo.simple_trader import simple_trader_algo as sta
    from trading_app.service import stock_option_set as sos
    return ([(f'st{n}', p.label) for n, p in sorted(sta.PROFILES.items())] + [('tmf', '30-Min Fakeout')]
            + [(f"so{x['id']}", x['name']) for x in sos.sets(user)])


def build(day: date, user: str, keys: List[Tuple[str, str]], compare: Callable[[str, str], Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    rows, errors, warnings = [], {}, []
    for key, label in keys:
        try:
            r = compare(key, user)
            if r is None:
                raise LookupError('no backtest replay for it')
            rows.append(read(key, label, r))
            if r.get('warning'):
                warnings.append(f"{label}: {r['warning']}")
        except Exception as e:      # noqa: BLE001 — one algo that cannot be read must not hide the others
            logger.warning(f'[EveningCheck] {label}: {e}')
            errors.setdefault(str(e) or type(e).__name__, []).append(label)
    out = {'date': day.isoformat(), 'made': datetime.now().isoformat(timespec='seconds'), 'algos': rows, 'errors': errors,
           'warnings': warnings}
    out['title'], out['text'] = message(out)
    return out


def _money(v: float) -> str:
    return f"{'−' if round(v) < 0 else '+'}₹{abs(round(v)):,}"


def message(r: Dict[str, Any]) -> Tuple[str, str]:
    """(title, text) in plain words, the real-money problems first."""
    rows = r['algos']
    total = lambda k: sum(a[k] for a in rows)
    problems = sorted((p for a in rows for p in a['problems']), key=lambda p: (not p['real'], bool(p.get('late'))))
    late = sum(1 for p in problems if p.get('late'))
    wrong, trades, real = len(problems) - late, total('trades'), total('real')
    unread = sum(len(v) for v in r['errors'].values())
    when = datetime.strptime(r['date'], '%Y-%m-%d').strftime('%-d %b')
    found = [f"{wrong} to look at"] * bool(wrong) + [f"{late} late order{'s' * (late != 1)}"] * bool(late) \
        + [f"{unread} algo{'s' * (unread != 1)} not checked"] * bool(unread)
    title = (f"⚠️ Evening check {when}: {', '.join(found)}" if found else
             f"✅ Evening check {when}: " + (f"all {trades} trades match the backtest" if trades else 'no trades, and the backtest had none'))
    lines = []

    def book(name, n, a, b):
        return f"{name}: {n} trade{'s' * (n != 1)}" + (f", live {_money(a)}, backtest {_money(b)}" if n or round(a) or round(b) else '')
    lines.append(book('Real money', real, total('real_live'), total('real_backtest')))
    lines.append(book('Paper', trades - real, total('live') - total('real_live'), total('backtest') - total('real_backtest')))
    if trades:
        lines.append(f"{total('same')} of {trades} trades follow the backtest. ₹ is for 1 lot, before charges"
                     + (f"; {total('uncounted')} still open or without a price are left out" if total('uncounted') else '') + '.')
    lags = sorted(x for a in rows for x in a['lags'])
    if lags:
        lines.append(f"Orders after the close: usually {median(x[0] for x in lags):.0f} s, slowest {lags[-1][0]} s ({lags[-1][1]}).")
    if problems:
        lines += [''] + [f"{'🔴 REAL MONEY ' if p['real'] else '• '}{p['what']}" for p in problems[:SHOW]]
        if len(problems) > SHOW:
            lines.append(f'… and {len(problems) - SHOW} more on the ⚖ Compare page')
    if total('not_watching'):
        lines += ['', f"{total('not_watching')} setups came while an algo was off or restarting."]
    for why, names in r['errors'].items():
        lines += ['', f"Not checked: {', '.join(names[:4])}{f' and {len(names) - 4} more' if len(names) > 4 else ''} ({why})"]
    if r['warnings']:
        lines += [''] + r['warnings'][:3]
    return title, '\n'.join(lines)


# ── once a day ───────────────────────────────────────────────────────────

def path(day: date) -> Path:
    return DIR / f'{day.isoformat()}.json'


def load(day: date) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path(day).read_text())
    except (OSError, ValueError):
        return None


def enabled(user: str) -> bool:
    from trading_app.app.utils.user_env import UserEnvManager
    v = str(UserEnvManager.get_user_var(user, 'EVENING_CHECK', '') or '').split('#', 1)[0].strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def send(user: str, r: Dict[str, Any]) -> None:
    from trading_app.app.utils.user_env import UserEnvManager
    try:
        from trading_app.service.notification_service import create_notification
        create_notification(category='evening_check', title=r['title'], summary=r['text'].split('\n')[0][:200], data={'text': r['text']})
    except Exception as e:      # noqa: BLE001
        logger.error(f'[EveningCheck] notification failed: {e}')
    token, chat = (str(UserEnvManager.get_user_var(user, k, '') or '').strip() for k in ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'))
    if token and chat:
        from trading_app.service.telegram_service import TelegramService
        TelegramService(token=token, chat_id=chat).send_text(f"{r['title']}\n\n{r['text']}")


def run_once(user: str, day: Optional[date] = None) -> Optional[Dict[str, Any]]:
    """Today's check, unless it is already done. One that could not read some algos is tried again at the next hour, and
    a message goes out again only when that changed what it says."""
    from trading_app.app.routes.api import _compare_today
    day = day or date.today()
    if not enabled(user) or not _lock.acquire(blocking=False):
        return None
    try:
        old = load(day)
        if old and not old['errors']:
            return None
        began = time.monotonic()
        r = build(day, user, algos(user), _compare_today)
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = path(day).with_suffix('.tmp')
        tmp.write_text(json.dumps(r, indent=1, ensure_ascii=False, default=str))
        os.replace(tmp, path(day))
        logger.info(f"[EveningCheck] {r['title']} ({time.monotonic() - began:.0f} s)")
        if not old or (old['title'], old['text']) != (r['title'], r['text']):
            send(user, r)
        return r
    finally:
        _lock.release()


__all__ = ['build', 'message', 'read', 'run_once', 'load', 'algos']
