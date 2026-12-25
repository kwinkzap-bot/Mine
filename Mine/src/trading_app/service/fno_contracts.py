"""Today's listed NSE futures: which stocks have F&O, their lots and their near-month tokens.

Read from the contract lists KiteService saves once a day (`.cache/kite_instruments_v3.pkl`, `fyers_…`), the ones live
orders use. KiteService refuses an empty or cut-short download and keeps the file it has. Until 2026-12-25 the Backtest
page read `.cache/nfo_instruments.json` instead, whose only writer went with the 9:20 strategy on 2026-06-28: it stood
still at 8 June, with 9 stocks' lots wrong and 15 newer stocks missing. Nothing here downloads anything."""
import logging
import os
import pickle
import threading
import time
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.cache')
SOURCES = ('kite', 'fyers')
INDEX_LOTS = {'NIFTY': 65, 'BANKNIFTY': 30, 'FINNIFTY': 60, 'MIDCPNIFTY': 120, 'SENSEX': 25}   # only when no list names it
SENSEX_25_FROM = date(2027, 1, 1)                # its contracts up to 31 Dec 2026 are 20
_INDICES = set(INDEX_LOTS) | {'NIFTYNXT50'}
MIN_STOCKS = 100              # a list with fewer stocks is not a whole one (218 on 2026-12-25)
OLD_DAYS = 7                  # say so in the log when the newest list is older than this

_lock = threading.Lock()
_read: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}       # source -> (file time, its futures)


def _path(source: str) -> str:
    return os.path.join(CACHE_DIR, f'{source}_instruments_v3.pkl')


def _on_nse(token: Any) -> bool:
    """BSE lists futures on some of the same stocks. Kite's token carries the segment (2 = NFO), Fyers' its exchange."""
    return token.startswith('NSE:') if isinstance(token, str) else int(token or 0) & 0xFF == 2


def _parse(master: Dict[str, Any]) -> List[Dict[str, Any]]:
    cash = master['tokens_by_symbol']
    out = []
    for rows in master['nfo_by_name'].values():
        for r in rows:
            name, expiry = r.get('name'), r.get('expiry')
            if r.get('instrument_type') != 'FUT' or not name or not expiry or not r.get('lot_size'):
                continue
            if name != 'SENSEX' and not _on_nse(r.get('instrument_token')):
                continue
            if name not in _INDICES and name not in cash and f'{name}-EQ' not in cash:
                continue                                        # an index with no share behind it (NIFTYFPI)
            out.append({'name': name, 'expiry': str(expiry)[:10], 'lot_size': int(r['lot_size']),
                        'instrument_token': r['instrument_token']})
    out.sort(key=lambda r: r['expiry'])
    return out


def _futures(source: str) -> Tuple[float, List[Dict[str, Any]]]:
    """(when its file was saved, its futures by expiry). A file that cannot be read, or is not whole, leaves the last good
    reading standing; (0, []) when there never was one."""
    with _lock:
        have = _read.get(source, (0.0, []))
        try:
            saved = os.path.getmtime(_path(source))
            if saved != have[0]:
                with open(_path(source), 'rb') as f:
                    rows = _parse(pickle.load(f))
                stocks = len({r['name'] for r in rows} - _INDICES)
                if stocks < MIN_STOCKS:
                    raise ValueError(f'only {stocks} stocks in it')
                have = _read[source] = (saved, rows)
        except FileNotFoundError:
            pass
        except Exception as e:      # noqa: BLE001 — the other list, or the last good reading, answers instead
            logger.warning('[F&O list] %s contract list not used: %s', source, e)
        return have


def _usual(day: str) -> Dict[str, int]:
    return {**INDEX_LOTS, 'SENSEX': 20} if day < SENSEX_25_FROM.isoformat() else dict(INDEX_LOTS)


def index_lots(today: Optional[date] = None) -> Dict[str, int]:
    """{index: lot} of the five indices' nearest contract; the usual lots when there is no list. Never raises."""
    usual = _usual((today or date.today()).isoformat())
    try:
        lots = lot_sizes(today)
    except FileNotFoundError:
        return usual
    return {s: lots[s] for s in usual}


def lot_sizes(today: Optional[date] = None) -> Dict[str, int]:
    """{symbol: lot} of every F&O stock and index, off its nearest contract still listed (a lot can change with the month).
    From the list saved last. Raises FileNotFoundError when there is none with a contract still trading."""
    day = (today or date.today()).isoformat()
    for saved, rows in sorted((_futures(s) for s in SOURCES), key=lambda x: x[0], reverse=True):
        lots: Dict[str, int] = {}
        for r in rows:
            if r['expiry'] >= day:
                lots.setdefault(r['name'], r['lot_size'])
        if lots:
            if time.time() - saved > OLD_DAYS * 86400:
                logger.warning('[F&O list] the newest contract list is %d days old', (time.time() - saved) // 86400)
            return {**_usual(day), **lots}
    raise FileNotFoundError('No current F&O contract list. Log in to Zerodha or Fyers to download it.')


def near_future_token(symbol: str, today: Optional[date] = None) -> Optional[int]:
    """Zerodha's token of the symbol's nearest future, None when it lists none."""
    day = (today or date.today()).isoformat()
    return next((r['instrument_token'] for r in _futures('kite')[1]
                 if r['name'] == symbol and r['expiry'] >= day), None)
