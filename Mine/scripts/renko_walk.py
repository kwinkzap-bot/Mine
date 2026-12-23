"""The search part of one Renko SuperTrend board, in a process of its own at low priority, so that 💰 Get real prices does
not take the live app's CPU in market hours. Started by renko_all_symbols.walk_apart only: argv = the pickled arguments of
renko_supertrend_engine.board_walk, where to write the pickled answer; progress goes to stdout. No app, no broker, no request."""
import os
import pickle
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
from trading_app.Backtest import event_blackout_filter as ebf, renko_supertrend_engine as rse  # noqa: E402

if __name__ == '__main__':
    os.nice(10)
    with open(sys.argv[1], 'rb') as f:
        args = pickle.load(f)
    got = rse.board_walk(**args, event_for=ebf.event_for, progress=lambda d, t, unit: print(d, t, unit, flush=True))
    with open(sys.argv[2], 'wb') as f:
        pickle.dump(got, f)
