"""Zerodha PRICE reads for the live algos: straight to Kite, with a short wait, instead of through the static-IP proxy.

The proxy exists for orders (they must leave from the registered address). Prices went through it too, with the 30 s wait
an order needs: on 2026-12-17 one read held an entry for about 8 s and the proxy dropped nine others. A read here goes
direct; if that fails or takes too long it is asked once more through the proxy, as before. When the proxy fails too, direct
is asked a last time, unless it was the slow one in this same read (1 Jan 2027, 11:21: one dropped connection sent
every read to the proxy for 30 s, the proxy timed out, and open positions had no price).

**No order can go out of this session**: every call that would change anything at the broker is refused here. Orders use
the sessions `provider_logic.get_kite` hands out, which are untouched. `ALGO_PRICE_DIRECT=false` (restart) turns it off.

**Not every login may read prices**: Kite gives them only to an API key with the paid data. On 2026-12-31 broker 2 was put on
the 📈 tab, its algos then took their prices from broker 2, and every read was refused for as long as they traded. `choose`
takes the first login that Kite answers, so an account can take the orders while another one reads the prices.
"""
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, Tuple

import requests
from kiteconnect import KiteConnect
from kiteconnect import exceptions as kex

from trading_app.app.utils.logger import logger

DIRECT_WAIT = (1.5, 2.5)      # seconds to connect, seconds to answer
PROXY_WAIT = (3.0, 5.0)       # the second try
SKIP_SECS = 30.0              # after a failed direct read the proxy is asked first for this long
QUICK_SECS = 1.0              # a direct read that failed faster than this (a dropped connection) is worth one more try
SLOW_SECS = 1.5               # a read slower than this is written to the log

_READS = ('ltp', 'quote', 'ohlc', 'historical_data')
_REFUSED = ('place_', 'modify_', 'cancel_', 'exit_', 'delete_', 'convert_', '_post', '_put', '_delete', '_request')
_clients: Dict[Tuple, '_Pair'] = {}
_guard = threading.Lock()

REFUSED_SECS = 600.0          # a login Kite refused prices to is asked again after this long
UNKNOWN_SECS = 30.0           # a login that could not be asked (the network) is taken as good for this long
_can: Dict[str, Tuple[bool, float]] = {}      # access token -> (reads prices, until when that is believed)
_served: Dict[str, Any] = {}                  # 'last' -> the pair that answered last
_probe = threading.Lock()
_NO = (kex.PermissionException, kex.TokenException)
_NET = (requests.exceptions.RequestException, kex.DataException)      # the network, or an unreadable answer


class _Pair:
    """One login's direct and proxied clients, kept so their connections stay open."""

    def __init__(self, kite):
        def client(wait, proxies):
            return KiteConnect(api_key=kite.api_key, access_token=kite.access_token, timeout=wait, proxies=proxies)
        self.direct, self.proxied = client(DIRECT_WAIT, None), client(PROXY_WAIT, dict(kite.proxies or {}))
        self.skip_until = 0.0
        self.token = kite.access_token

    def _answered(self) -> None:
        _can[self.token] = (True, float('inf'))              # a token lives one day; a refusal later replaces this
        _served['last'] = self

    def read(self, name: str, args, kw) -> Any:
        began = time.monotonic()
        way = 'direct'
        again = True                                             # may direct be asked after the proxy fails too?
        try:
            if began >= self.skip_until:
                try:
                    got = getattr(self.direct, name)(*args, **kw)
                    self._answered()
                    return got
                # the network, an unreadable answer, or Kite not serving this address: not Kite's answer to the question
                except (*_NET, kex.PermissionException) as e:
                    self.skip_until = time.monotonic() + SKIP_SECS
                    again = isinstance(e, _NET) and time.monotonic() - began < QUICK_SECS
                    logger.warning(f'[PriceKite] direct {name} failed after {time.monotonic() - began:.1f} s '
                                   f'({type(e).__name__}): asking through the proxy')
            way = 'proxy'
            try:
                got = getattr(self.proxied, name)(*args, **kw)
            except _NET as e:
                self.skip_until = 0.0                            # the proxy is no better: the next read goes direct first
                if not again:
                    raise
                logger.warning(f'[PriceKite] the proxy failed {name} too ({type(e).__name__}): asking direct once more')
                way = 'direct again'
                try:
                    got = getattr(self.direct, name)(*args, **kw)
                except (*_NET, kex.PermissionException):
                    raise e
            self._answered()
            return got
        except _NO as e:
            _can[self.token] = (False, time.monotonic() + REFUSED_SECS)
            logger.warning(f'[PriceKite] login {str(self.direct.api_key)[:4]}… may not read prices ({e}): another login is '
                           f'used for {REFUSED_SECS / 60:.0f} minutes')
            raise
        finally:
            took = time.monotonic() - began
            if took >= SLOW_SECS:
                logger.warning(f'[PriceKite] {name} took {took:.1f} s ({way})')


def _pair_of(kite) -> _Pair:
    key = (kite.api_key, kite.access_token, str(sorted((kite.proxies or {}).items())))
    with _guard:
        pair = _clients.get(key)
        if pair is None:
            if len(_clients) > 8:                         # yesterday's logins
                _clients.clear()
            pair = _clients[key] = _Pair(kite)
    return pair


def can_read(kite) -> bool:
    """Does Kite give this login prices? Asked once (one small read), then known. True when it cannot be asked now."""
    if not isinstance(kite, KiteConnect):                  # a test's, another broker's
        return True

    def known():
        ok, until = _can.get(kite.access_token, (None, 0.0))
        return ok if time.monotonic() < until else None
    ok = known()
    if ok is None:
        with _probe:
            ok = known()                                   # asked by another thread while this one waited
            if ok is None:
                try:
                    _pair_of(kite).read('ltp', (['NSE:NIFTY 50'],), {})
                    ok = True
                except _NO:
                    ok = False
                except Exception:
                    _can[kite.access_token] = (True, time.monotonic() + UNKNOWN_SECS)
                    ok = True
    return ok


def choose(items: Iterable[Any], kite_of: Callable[[Any], Any] = lambda k: k) -> Any:
    """The first of `items` whose login reads prices, else the first one there is (None without any)."""
    first = None
    for it in items:
        if it is None:
            continue
        if can_read(kite_of(it)):
            return it
        first = it if first is None else first
    return first


def ltp_for(kite, key: str) -> Dict[str, Any]:
    """`kite.ltp(key)`; a login refused prices is answered by the one that read them last. For the order paths, which
    hold only the account that trades."""
    try:
        return kite.ltp(key)
    except kex.PermissionException:
        pair = _served.get('last')
        if pair is None:
            raise
        return pair.read('ltp', ([key],), {})


class PriceKite:
    """A Kite login that only reads. What is not a price (the contract list, constants) is the login's own."""

    def __init__(self, kite, pair: _Pair):
        self._kite, self._pair = kite, pair

    @classmethod
    def of(cls, kite) -> Any:
        """`kite` itself when it is not a Kite login (a test's, another broker's) or the switch is off."""
        if not isinstance(kite, KiteConnect) or os.getenv('ALGO_PRICE_DIRECT', 'true').strip().lower() == 'false':
            return kite
        return cls(kite, _pair_of(kite))

    def __getattr__(self, name):
        if name.startswith(_REFUSED):
            raise AttributeError(f'{name}: this session only reads prices')
        if name in _READS:
            return lambda *a, **kw: self._pair.read(name, a, kw)
        return getattr(self._kite, name)


__all__ = ['PriceKite', 'can_read', 'choose', 'ltp_for']
