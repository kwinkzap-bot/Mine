"""One timeframe of 🎓 Simple Trader's Find Best Params (⛏️ Mine) in a process of its own, so that the timeframes and the indexes
run side by side and off the live app's core. Started by service/simple_trader_search.py only: argv = the pickled request, the
timeframe, where to write the pickled answer. It reads SAVED option prices only: no app, no login, no broker, no request. A
trade whose prices are not saved is asked of the app: "ask" on stdout, the trades in <answer>.ask, a line on stdin when
<answer>.legs holds what the app's own pricing said."""
import logging
import os
import pickle
import sys

TALK, sys.stdout = sys.stdout, sys.stderr            # stdout is the talk with the app: nothing else may print there
logging.disable(logging.INFO)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
from trading_app.Backtest import simple_trader_optimise as sto, st_bb_rsi_engine as sb  # noqa: E402
from trading_app.service import cpr_option_service as cos  # noqa: E402


def _not_saved(*_a, **_k):
    raise cos.OptionCacheMiss(cos.NOT_CACHED)


_days = {}


def _saved_prices(symbol):
    """The saved candles, each option day read from the disk once. Kept pickled (~20 KB, a tenth of the list): the rows of a
    board ask for the same few thousand days about five times over."""
    read = cos._cached_option_minutes_fetcher(symbol, cos.OPTION_EXCHANGE.get(symbol, 'NFO'))

    def fetch(con, day):
        key = (con['expiry'], con['strike'], con['option_type'], day)
        kept = _days.get(key)
        if kept is None:
            try:
                kept = pickle.dumps(read(con, day), protocol=4)
            except cos.OptionCacheMiss as e:
                kept = e
            _days[key] = kept
        if isinstance(kept, Exception):
            raise kept
        return pickle.loads(kept)
    fetch.cache_only = True
    return fetch


def main(asked, tf, answer):
    os.nice(10)
    with open(asked, 'rb') as f:
        ask = pickle.load(f)
    cos._option_minutes_fetcher = _saved_prices
    sb._WORKERS = 1                                 # nothing to wait for here: more threads only take turns
    cos._kite_option_minutes = cos._fyers_option_minutes = _not_saved
    cos._live_expiry = lambda *_a: None
    sb._listed_expiries = lambda *_a: []
    saved = sto.attach_option_legs

    def legs(symbol, batch, premium, mpb, prog=None, each_stop=None, **kw):
        try:
            each, info = saved(symbol, batch, premium, mpb, prog, each_stop=each_stop, **kw)
            miss = set(info.get('not_cached') or [])
        except cos.OptionDataUnavailable:           # no saved prices at all
            each, info, miss = [[None] * len(batch) for _ in each_stop], {}, set(range(len(batch)))
        # An expiry near the end of the candles may fall on another day than worked out here: the app looks those up.
        miss = sorted(miss | {n for n, t in enumerate(batch) if t['entry_time'][:10] > ask['settled']})
        if miss:
            with open(answer + '.ask', 'wb') as f:
                pickle.dump(([batch[n] for n in miss], premium, mpb, each_stop), f)
            print('ask', 0, 0, file=TALK, flush=True)
            sys.stdin.readline()
            with open(answer + '.legs', 'rb') as f:
                got = pickle.load(f)
            if isinstance(got, str):
                raise cos.OptionDataUnavailable(got)
            for one, theirs in zip(each, got[0]):
                for n, t in zip(miss, theirs):
                    one[n] = t
            info = got[1]
        return each, info

    sto.attach_option_legs = legs

    def say(done, total, stage='search', **_kw):
        print(stage, done, total, file=TALK, flush=True)
    bars, minutes = ask['bars'][tf], ask['minutes']
    early = sto.early_bars(bars, ask['data'])
    boards = sto.optimise_timeframes(ask['strategy'], lambda _tf: early, ask['data'], from_date=ask['start'], top=80, progress=say, only=(tf,))
    if ask['price']:
        sto.verify_timeframes(ask['strategy'], boards, lambda _tf: early, ask['data'], ask['symbol'], ask['calendar'], ask['start'],
                              progress=say, minutes=minutes, on_future=ask['on_future'])
        if ask['data'].get('later_from'):
            sto.add_later(ask['strategy'], boards[tf], bars, ask['data'], ask['symbol'], tf, ask['calendar'], minutes)
    with open(answer, 'wb') as f:
        pickle.dump(boards[tf], f)


if __name__ == '__main__':
    main(*sys.argv[1:4])
