"""🎓 Simple Trader's Find Best Params (⛏️ Mine): each timeframe searched and priced in a process of its own (2026-12-31, the user:
"takes lots of time"). On one core inside the live app an index took ~7 minutes. The answer is the in-app search's, to the last
digit (tests/test_simple_trader_search.py); a timeframe whose process fails is done here instead."""
import logging
import os
import pickle
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, Callable, Dict

logger = logging.getLogger(__name__)
SCRIPT = os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), '..', '..', '..', 'scripts', 'simple_trader_search.py'))
SETTLED_DAYS = 45           # an expiry this long before the last candle is known from the candles alone (monthly ones too)
_room = threading.Semaphore(max(1, min(6, (os.cpu_count() or 2) - 3)))      # processes at once, over every search running


def _one(asked: str, tf: str, folder: str, said: Callable[[str, int, int], None], price_live) -> Dict[str, Any]:
    answer = os.path.join(folder, tf)
    with _room, open(answer + '.err', 'w+') as err, subprocess.Popen(
            [sys.executable, SCRIPT, asked, tf, answer], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True) as p:
        try:
            for line in p.stdout:
                stage, done, total = line.split()
                if stage != 'ask':
                    said(stage, int(done), int(total))
                    continue
                with open(answer + '.ask', 'rb') as f:
                    trades, premium, mpb, stops = pickle.load(f)
                try:
                    got = price_live(trades, premium, mpb, stops)
                except Exception as e:      # noqa: BLE001 — no login: the board keeps its index rows and says why
                    got = str(e) or type(e).__name__
                with open(answer + '.legs', 'wb') as f:
                    pickle.dump(got, f)
                p.stdin.write('\n')
                p.stdin.flush()
            code = p.wait()
        finally:
            p.kill()
        if code:
            err.seek(0)
            raise RuntimeError(err.read()[-300:])
    with open(answer, 'rb') as f:
        return pickle.load(f)


def boards(strategy: str, symbol: str, data: Dict[str, Any], minutes, calendar, start: str, bars_for, on_future: bool,
           progress: Callable[..., None]) -> Dict[str, Dict[str, Any]]:
    """What optimise_timeframes + verify_timeframes return for a `full` request. A process prices from the saved option candles;
    the legs that are not saved are priced here, live, as always."""
    from trading_app.Backtest import simple_trader_optimise as sto
    price = bool(data.get('price_options', True))
    tfs = sto.FULL_TIMEFRAMES
    at: Dict[str, tuple] = {}

    def said(tf, stage, done, total):
        at[tf] = (stage, done, total)
        now = list(at.values())
        searching = [v for v in now if v[0] == 'search']
        pricing = [v for v in now if v[0] == 'pricing']
        still = len(now) < len(tfs) or any(v[1] < v[2] for v in searching)
        rows = pricing if pricing and not (still and searching) else searching
        progress(sum(v[1] for v in rows), sum(v[2] for v in rows), **({'stage': 'pricing'} if rows is pricing else {}))

    def live(trades, premium, mpb, stops):
        return sto.attach_option_legs(symbol, trades, premium, mpb, calendar=calendar, index_minutes=minutes, each_stop=stops,
                                      **sto.delay_kw(data))

    def here(tf):
        def early(t):
            return sto.early_bars(bars_for(t), data)
        one = sto.optimise_timeframes(strategy, early, data, from_date=start, top=80, only=(tf,),
                                      progress=lambda d, t, **_k: said(tf, 'search', d, t))
        if price:
            sto.verify_timeframes(strategy, one, early, data, symbol, calendar, start, minutes=minutes, on_future=on_future,
                                  progress=lambda d, t, **_k: said(tf, 'pricing', d, t))
            if data.get('later_from'):
                sto.add_later(strategy, one[tf], bars_for(tf), data, symbol, tf, calendar, minutes)
        return one[tf]

    with tempfile.TemporaryDirectory() as folder:
        asked = os.path.join(folder, 'in')
        with open(asked, 'wb') as f:
            pickle.dump(dict(strategy=strategy, symbol=symbol, data=data, minutes=minutes, calendar=calendar, start=start,
                             bars={tf: bars_for(tf) for tf in tfs}, on_future=on_future, price=price,
                             settled=(max(calendar) - timedelta(days=SETTLED_DAYS)).isoformat()), f, protocol=4)

        def run(tf):
            try:
                return _one(asked, tf, folder, lambda *a: said(tf, *a), live)
            except Exception as e:      # noqa: BLE001 — the search itself still has to answer
                logger.warning('[SIMPLE-TRADER OPT] the %s %s process failed, searching here: %s', symbol, tf, e)
                return here(tf)
        with ThreadPoolExecutor(max_workers=len(tfs)) as pool:
            return dict(zip(tfs, pool.map(run, tfs)))
