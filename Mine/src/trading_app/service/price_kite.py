"""Zerodha PRICE reads for the live algos: straight to Kite, with a short wait, instead of through the static-IP proxy.

The proxy exists for orders (they must leave from the registered address). Prices went through it too, with the 30 s wait
an order needs: on 2026-12-17 one read held an entry for about 8 s and the proxy dropped nine others. A read here goes
direct; if that fails or takes too long it is asked once more through the proxy, as before.

**No order can go out of this session**: every call that would change anything at the broker is refused here. Orders use
the sessions `provider_logic.get_kite` hands out, which are untouched. `ALGO_PRICE_DIRECT=false` (restart) turns it off.
"""
import os
import threading
import time
from typing import Any, Dict, Tuple

import requests
from kiteconnect import KiteConnect
from kiteconnect import exceptions as kex

from trading_app.app.utils.logger import logger

DIRECT_WAIT = (1.5, 2.5)      # seconds to connect, seconds to answer
PROXY_WAIT = (3.0, 5.0)       # the second try
SKIP_SECS = 30.0              # after a failed direct read the proxy is asked first for this long
SLOW_SECS = 1.5               # a read slower than this is written to the log

_READS = ('ltp', 'quote', 'ohlc', 'historical_data')
_REFUSED = ('place_', 'modify_', 'cancel_', 'exit_', 'delete_', 'convert_', '_post', '_put', '_delete', '_request')
_clients: Dict[Tuple, '_Pair'] = {}
_guard = threading.Lock()


class _Pair:
    """One login's direct and proxied clients, kept so their connections stay open."""

    def __init__(self, kite):
        def client(wait, proxies):
            return KiteConnect(api_key=kite.api_key, access_token=kite.access_token, timeout=wait, proxies=proxies)
        self.direct, self.proxied = client(DIRECT_WAIT, None), client(PROXY_WAIT, dict(kite.proxies or {}))
        self.skip_until = 0.0

    def read(self, name: str, args, kw) -> Any:
        began = time.monotonic()
        way = 'direct'
        try:
            if began >= self.skip_until:
                try:
                    return getattr(self.direct, name)(*args, **kw)
                # the network, an unreadable answer, or Kite not serving this address: not Kite's answer to the question
                except (requests.exceptions.RequestException, kex.DataException, kex.PermissionException) as e:
                    self.skip_until = time.monotonic() + SKIP_SECS
                    logger.warning(f'[PriceKite] direct {name} failed after {time.monotonic() - began:.1f} s '
                                   f'({type(e).__name__}): asking through the proxy')
            way = 'proxy'
            return getattr(self.proxied, name)(*args, **kw)
        finally:
            took = time.monotonic() - began
            if took >= SLOW_SECS:
                logger.warning(f'[PriceKite] {name} took {took:.1f} s ({way})')


class PriceKite:
    """A Kite login that only reads. What is not a price (the contract list, constants) is the login's own."""

    def __init__(self, kite, pair: _Pair):
        self._kite, self._pair = kite, pair

    @classmethod
    def of(cls, kite) -> Any:
        """`kite` itself when it is not a Kite login (a test's, another broker's) or the switch is off."""
        if not isinstance(kite, KiteConnect) or os.getenv('ALGO_PRICE_DIRECT', 'true').strip().lower() == 'false':
            return kite
        key = (kite.api_key, kite.access_token, str(sorted((kite.proxies or {}).items())))
        with _guard:
            pair = _clients.get(key)
            if pair is None:
                if len(_clients) > 8:                     # yesterday's logins
                    _clients.clear()
                pair = _clients[key] = _Pair(kite)
        return cls(kite, pair)

    def __getattr__(self, name):
        if name.startswith(_REFUSED):
            raise AttributeError(f'{name}: this session only reads prices')
        if name in _READS:
            return lambda *a, **kw: self._pair.read(name, a, kw)
        return getattr(self._kite, name)


__all__ = ['PriceKite']
