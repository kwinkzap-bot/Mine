# Mine — working notes

Live-money intraday trading app. Flask + APScheduler, two original live algo threads
(30-Min Fakeout — live by default, **paper under `TMF_MODE=paper`**, the
Live/Paper toggle on its Algo tab, re-read at every entry so no restart, a
paper leg has `broker_idx=0` and never reaches a broker while a leg already
at the broker is managed there until flat — and EMA Confluence — paper by
default, **live under `EMA_CONFLUENCE_MODE=live`**, see below), the Simple Trader chassis
tabs and the ATM Straddle (below), plus the Order Placement signal engine, four brokers.
The 2nd 30s Candle and CPR Logic live algos were removed on 2026-12-10 (see "Removed algos"). Treat every change as touching real orders.

## Hard rules

**Never call `create_app()` outside the real app.** It runs
`init_extensions` → `init_scheduler` (`app/__init__.py:27` →
`extensions.py:96` → `scheduler.py:1215`), which registers 24 cron jobs and
immediately restarts the live algos. A test or REPL that imports it during
market hours places real orders. Tests build a bare `Flask()` instead — see
`tests/route_app.py`.

**No merges, restarts or branch switches during 09:00–15:45 IST.** Check
first:

```bash
TZ=Asia/Kolkata date "+%H:%M"; pgrep -fl main.py
grep -l '"active_trade": {' src/trading_app/algo/*/*state*.json
```

**Untracked runtime files are deleted by branch switches.** `env/Mine.env`,
`.users.json`, `algo/**/*_state*.json` and `app/utils/{mine_orders,bot_orders,
rtp_opt_cache,sm_opt_cache}.json` are gitignored but load-bearing. They were
tracked until 2026-08-18; any `git checkout` to a commit at or before
`prerefactor-2026-08-18` re-materialises them, and switching back **deletes
the working-tree copy**. This bit once already.

Back them up before any branch work, and restore with:

```bash
for f in env/Mine.env .users.json; do git show prerefactor-2026-08-18:Mine/$f > $f; done
```

`env/Mine.env` holds the broker credentials — losing it means the app cannot
place orders on its next restart.

## Running the server

The app is not started by hand — the **`com.mine.livealgo` LaunchAgent** owns
it (`~/Library/LaunchAgents/com.mine.livealgo.plist`), starting it at login and
respawning it within ~15s if it dies. `start_live.sh` runs the same command in
the foreground and is only for driving it manually; running both at once
fights over port 5000.

```bash
launchctl kickstart -k gui/$(id -u)/com.mine.livealgo   # restart
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.mine.livealgo.plist
launchctl bootout gui/$(id -u)/com.mine.livealgo        # stop
```

`launchctl stop` does **not** stop it: `KeepAlive` is true, so it comes back a
few seconds later. Booting it out is the real stop, and `bootstrap` puts it
back.

A restart takes ~8s to serve again and re-runs `init_scheduler`, so it
re-registers the 24 cron jobs and **restarts the live algos** — the same reason
`create_app()` is dangerous. Verify afterwards:

```bash
launchctl list | grep com.mine.livealgo    # PID, and last exit status
lsof -nP -iTCP:5000 -sTCP:LISTEN           # actually listening
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:5000/   # 302 = healthy
tail -n 30 logs/launchd_live.log
```

`302` is the normal answer at `/` — it redirects to `/auth/user-login`.

## Tests

```bash
PYTHONPATH=src ../.venv/bin/python -m pytest -q
```

`trading_app` is not pip-installed; the rootdir `conftest.py` puts `src/` on
the path.

`tests/route_inventory.txt` is the golden URL surface — 760 rules with their
endpoints, methods and `strict_slashes`. **If a refactor commit's `git diff`
touches it, the public API moved.** Regenerate only deliberately, with
`python tests/regenerate_route_inventory.py`, in its own commit.

## Shared helpers (2026-12-20 cleanup)

Use these before writing another copy:

* **Refresh buttons (2026-12-24)**: class `rf-btn` (`static/css/components/refresh-button.css` + `.js`, loaded by base.html) draws the one arrow and turns it into the
  loading ring while the button is disabled or `rfSpin(btn, promise)` runs. Empty button = icon only (give it `title` + `aria-label`); never type ↻ in the text. `rf-idle` = also disabled for other reasons.
* `app/routes/api.py`, before `_sbr_opt_tasks`: `_sbr_route`, `_sbr_form`, `_sbr_read`, `_sbr_price_legs`, `_sbr_reply` … the one path
  behind the 12 ST + BB + RSI-style backtest routes; a new one of that family is a form, an engine and a reply. `_start_strategy_sweep` is the
  same for a Find Best Params that runs one `optimise` + `verify_on_option` module (Hilega Milega, MA + HTF, Hull Suite).
* **F&O stocks and lots (2026-12-25)**: `service/fno_contracts.py` (`lot_sizes`, `near_future_token`; `_fno_lot_sizes` in api.py calls it) reads the contract lists KiteService saves
  daily (`.cache/kite_` / `fyers_instruments_v3.pkl`, the one saved last; no download of its own). It replaced `.cache/nfo_instruments.json`, whose only writer went with the 9:20 strategy on
  2026-06-28: 9 stocks' lots were wrong (TECHM 600, now 1,200) and 15 newer stocks missing, 8 delisted ones still there. That file is unread now; the dead writer `Kite_data_fetch_services.py` is deleted. The lot is the
  nearest contract's, NSE only. An empty, cut-short or unreadable list never replaces a good one, and KiteService now saves its file whole or not at all. **No live order read the old file**: orders take their
  lot from the contract itself or `resolve_standard_lot`. ₹ of saved boards for those stocks used the old lots. **SENSEX's lot is 20 up to its 31 Dec 2026
  contract and 25 after it**: every index lot (`cos.lot_size`, `_bt_lot_value`, `live_backtest_defs`, the pages' `window.INDEX_LOTS`) comes from `fno_contracts.index_lots()`; never type one. A backtest books all its
  trades at today's lot, so SENSEX ₹ reads 25 % higher (before brokerage) from January; board figures noted in this file are at 20. Tests get fixed lots (`conftest.py`). Tests: `tests/test_fno_contracts.py`.
* **Capital ₹ on the Find Best Params boards (2026-12-25)** = most money open at once + the row's max drawdown, as the 💰 panel. Python: `optimise_common.cap_peak(trades, cost)` → row `cap_peak` (₹) or
  `prem_peak` (option points; the page × lot × lots); page: `_capNeed`, `_CAP_COL` (legacy boards), `_capGridCol` (own grids), kept above `OB_OPT_COLS` because the columns are built as the page loads. Rows that carry
  `book` need nothing from the server. A stock traded on its own price counts a fifth of its value (`STOCK_MARGIN`, a guess); CPR Stack estimates missing option prices (`option_estimate`, the Combined popup's formula). "—" = a cached board
  from before (Recalculate), an index-points board, or a daily 3 SuperTrend row without trades. Not on EMA Confluence, Weekly CPR Breakout, Swing Momentum, ATM Straddle, Call Ratio. Tests: `tests/test_board_capital.py`.
* **Order Delay box on /backtest (2027-01-02, the user)**: `order_delay` seconds (0-30, 0 = off, nothing sent). **The box opens on 3** (`sb.LIVE_ORDER_DELAY`, later that day; the route and engines still default to none) and /algo's 🧪 Backtest and 💰 Capital popups send the same 3 (`window.LIVE_ORDER_DELAY`). An option order decided on a candle's close is priced that far into the NEXT minute's bar (`cos.delayed_px`, open → first
  extreme → second → close) instead of at the close. Only the two prices move: not the signals, strike, premium stop (level or price), fills inside a minute, rolls or orders at the opening bell. Path: `sb.delay_kw(data)` → `delay_s` on `attach_option_legs` /
  `attach_positional_legs` / `legs_at`; page `window.BtDelay` (its endpoint list) and `ORDER_DELAY` in backtest.js (who shows the box): a new strategy goes in both. Runs, Find Best Params and the Combined popups use it. Not in ⚖ Compare, the evening check
  or a 3 SuperTrend daily run; a Renko board with a delay (so the page's default too) is not kept for 🏆 All symbols, whose figures are without one. 175 live and paper orders sent within 10 s of a close, 1 lot: live worse than the backtest by ₹44 an order at 0, ₹13 at 3 s. Single orders still differ. Tests: `tests/test_order_delay.py`.
* Scanner routes: `_scan_date`, `_scan_cached`, `_no_token_reply`, `_error_reply`, `_job_progress`.
* `service/live_engine_common.py` (live rule engines), `algo/common.py` (algo threads), `Backtest/optimise_common.py` (sweeps). Each module
  imports them under its old private name (`_uvar`, `_now`, `_r`), which is what the tests patch, so keep the alias.

## Event blackouts — RBI policy days (2026-12-04)

`app/utils/event_blackout.py` + **tracked** `app/utils/event_blackouts.json`, edited from the /algo Active Trade
header's **📅 Events** button (`GET|POST /api/algo/event-blackouts`, `DELETE …/<id>`; routes +2). On an event day
**no new intraday entry, live or paper, from the open (09:00) until `resume_after` (30) min after the event ends** —
RBI 10:00-10:15 → trading from 10:45; `from_open` off blocks only start → end + resume. Exits and open positions
are never touched. Read per entry on the file's mtime: **no restart** to add or move a date. **Allow per algo group
(2026-12-04)**: the 📅 Events modal's switches (`allow` in the same JSON, `POST …/event-blackouts {"allow": {"tst": true}}`,
`eb.set_allow` / `allowed`; groups `eb.GROUPS` = the /algo tabs since 2026-12-08 night: tmf st ar1 bs1 hr1 straddle tg, `group_of(who)` maps each
caller's tag, `ST<n>` to its tab — `st` or its portfolio `ar1` / `bs1`, whatever the family; stale keys in the file — a family's, `sc`, `cpr` — are ignored) let a group trade through every window; default all blocked. Live only — the backtests still drop them. Fails open on an
unreadable file. Gated: Simple Trader chassis `StBbRsiAlgo._enter` (ST 1-61 → `missed`), TMF `_fire_entry` (`done` + reason), TG
`take_call` (`tg_call_skipped`), Straddle `_maybe_enter` (waits). EMA Confluence is not gated. `conftest.py`
points every test at an empty scratch file. Seeded: RBI 2026-12-04 and 2027-02-05 (RBI's FY27 MPC calendar).
**Backtests too (same day)**: `Backtest/event_blackout_filter.py` drops every trade whose ENTRY is inside a window
from the intraday option backtests AND their Find Best Params, reading the same file — which now also carries the
past RBI meetings 2018-2026 (times by era: 14:30 in 2018, 11:45 in 2019-Feb 2020, 10:00 since, Aug 2020 12:00, the
2022-05-04 off-cycle 14:00 — from memory, not RBI's pages; correct a row in 📅 Events). Where: `@excludes_events` on
`simulate()` of StBbRsiEngine (Simple Trader 1-7, ALL Indicators, ST-BB-RSI), Hull Suite, MA+HTF, Hilega Milega,
ST Touch Break, ST EMA RSI CCI and on `run()` of Candle Breakout / 30-Sec Option Breakout; their sweeps
(`optimise_second_candle`, `rank_combos`) filter each combo; 3 SuperTrend intraday skips in `_walk_intraday` (the slot
stays free, as live); OI Momentum in `run_all`. A post-filter elsewhere: a dropped trade may have kept a later one of
that day out. The dropped trades ride the answer as `event_excluded`, **priced on the option like the kept ones** (`_ebf.carry` puts them
through the route's own option pricing, `split` takes them out again by `event_blackout`; `rows` books ₹ = premium pts ×
lot × lots − `brokerage_for`; Option Breakout / OI Momentum are option-native, `native=True`), so the popup shows strike,
premiums, option points and net ₹ — a trade with no option candles shows index points marked INDEX; `static/js/backtest_event_blackout.js` watches
the page's /api/backtest fetches and fills the **📅 RBI · N excluded** button beside BACKTEST. Every 🧩 Combined popup
(`backtest_combined.js`, both the generic one and Candle Breakout's) has its own **📅 RBI · N** button: each
strategy's `event_excluded` is kept on its state, the ticked ones listed with a Strategy column (`BtRbi.show`); the
page button is muted (`BtRbi.quiet`) while a popup runs its backtests. Board caches carry
`_ev<fingerprint>` (Candle Breakout, Option Breakout). Not covered: daily / stock / selling backtests, the /cpr-logic
sheet, Expiry Breakout (multi-day).

Tests: `tests/test_event_blackout.py`.

## Order Placement

`/orderplacement` places **one order** at every broker carrying
`BROKER_N_OP_ACTIVE=true`, sized by `BROKER_N_OP_LOTS`, and walks away —
MARKET, LIMIT or SL-M. Every record is `strategy='op'`, which is what the
strip's price box, ✕, reconciliation sweep and Exit all key on.

The hand-armed **Signal mode** (a pasted tip → 3-lot SL/T1/T2 ladder) was
**removed on 2026-09-15** with its `/signal`, `/signal/parse`, `/signals`,
`/signals/<id>/cancel` routes, the `op_signal_start` / `op_signal_watchdog`
jobs and their tests. What remains of it is deliberately still there:
`op_signal_engine.py` is now only the helper library the Telegram-call
engine imports (`_place_stop_leg`, `_cancel_leg`, the session cache, the
`OP_SIGNAL_EXIT_HOUR/MINUTE` cutoff, `lot_chunks`), and `op_signal_store.py`
holds the stage constants and the atomic write. `BROKER_N_OP_SIGNAL_LOTS` in
the env files is dead. The automatic side of the page is the section below.

## Telegram calls (auto-trader)

`app/order_placement/tg_calls_listener.py` watches one Telegram channel and
`tg_call_engine.py` trades what it posts. The channel is a paid one the user
is only a member of, so the **bot cannot read it** — the listener is a
Telethon *user* session on the user's own account:

```
TG_CALLS_ACTIVE=true            # master switch; read per call, never cached
TG_API_ID / TG_API_HASH         # my.telegram.org
TG_CALLS_CHANNEL_ID=3942647299  # the number after '#-' on web.telegram.org/k
TG_ENTRY_LIMIT_PCT=1            # entry limit = trigger × (1 + pct/100), up to the tick
TG_TARGET_NEAR_PCT=2            # inside this % of a target the tick polls 1s and skips the sweep
TG_LEG_PLAN=1-3                 # single | 1-2 | 1-3 | 1-2-3 — the Legs dropdown on the page
TG_BREAKEVEN_AFTER_T1=true      # T1 banked → every other leg's stop lifts to its own entry fill
BROKER_N_TG_ACTIVE=true         # per slot, with BROKER_N_ACTIVE; zerodha/fyers ONLY
BROKER_N_TG_LOTS=1              # per slot, the size of EACH leg — the entry order is twice this
```

The one-time login is `PYTHONPATH=src ../.venv/bin/python scripts/tg_login.py`,
run **with the app booted out** (the SQLite session must not be shared). It
leaves `env/tg_calls.session` — a credential, gitignored, **back it up with
`Mine.env`**. `telethon` is in `pyproject.toml`; install it in the venv.

A message that `parse_signal` reads as a call (`NIFTY 23150 CE / BUY : 81 /
SL : 65 / Target : 95,101,110`) becomes, per broker, **one order that
becomes N legs** (legs since 2026-09-20, one order since 2026-09-23, the
count chosen on the page since 2026-10-06): a single **stop-limit BUY** for
`BROKER_N_TG_LOTS × legs` (trigger = BUY price, limit = +1 %) → on fill it
is **split into one leg of `BROKER_N_TG_LOTS` per plan entry**, and each
gets an **SL-M SELL for its own qty** and **its own target watched**;
touching it cancels that leg's stop and sells that leg alone at market. One
line at the broker and one row on the strip, not N orders competing for the
same strike — only the exchange's 27-lot freeze limit splits it further.

**The Legs dropdown** on /orderplacement (`TG_LEG_PLAN`, saved by
`POST /api/order-placement/tg-calls/leg-plan`, read at the moment a call is
taken so it needs no restart) picks the shape:

| Dropdown | `TG_LEG_PLAN` | Legs | Exits at |
|---|---|---|---|
| Single | `single` | 1 | T1 |
| Double 1 2 | `1-2` | 2 | T1, T2 |
| Double 1 3 | `1-3` (default) | 2 | T1, T3 |
| Thrice | `1-2-3` | 3 | T1, T2, T3 |

`resolve_leg_plan` settles it against the call that actually arrived: an
index **past the end rides to the last target the call lists** (so `1-3` on a
two-target call is T1+T2 — exactly what every call traded before the
dropdown existed), and **two indices landing on one level are one leg**, so a
one-target call is one leg under any plan rather than the same leg stacked at
three times the size. The label is the target's real position, so that far leg
is named `T2`, not `T3`. Slots are `brokers["N"]` (the first leg) and
`brokers["N:T2"]` / `brokers["N:T3"]`, sharing one `entry_record_id`; the
SL/EXIT records carry `tg_leg`, the shared entry carries `T1+T2+T3`. A call
already on the board keeps the plan it was taken under — a dropdown does not
place or un-place an order. Six things are load-bearing:

* **A leg's exit is capped at what that leg still owns.** The shared entry
  record's quantity is the *pair's*, so the net it produces is too big by
  the other leg's holding — and a leg whose stop has already filled still
  nets positive against it and would be sold a second time, which is a
  fresh short. So `_flatten` passes `exit_selected_records(max_qty=…)`:
  `open_qty` (the leg's share of the fill, `leg_share()` — T1 filled first
  on a part fill) less what `_sell_fills` says the leg has already sold.
  Nothing may infer a leg's size from the entry record.
* **Each stop covers the whole of its leg and targets rest nowhere.** A
  resting LIMIT at a target next to a full-size stop is twice the held
  quantity on the sell side — margined as a fresh short and fillable twice.
  So a target needs the app alive (the LaunchAgent sees to that); the stops
  do not. Two legs at one broker are two stops, never one for the sum: one
  stop for the pair would have to be re-sized the moment either leg exits,
  and a stop being modified is a stop that is briefly not there.
* **A target is watched on the session high, not only on the last price.**
  Until 2026-10-06 the tick compared one LTP sample against the level every
  ~3 s (longer when the quote path was loaded), so a spike through a target
  between two polls was invisible. NIFTY 22800 PE that day wicked through
  its 196 T1, every poll read below it, and both legs rode to the 167 stop.
  `option_quote` now carries the session high and low beside the last price
  — free, since every adapter's `ltp()` is `quote()` with the range thrown
  away — and `touched_above` takes a high **strictly above** the high
  recorded at the fill (`high_at_fill`) as proof of a trade since the fill.
  Strictly above, because the day's high may predate the entry. With no
  baseline the high is not consulted at all. `touched_below` is the mirror,
  on the low, for the stop-breach guard that runs when nothing is resting.
  Because that witness can only fire *late*, never falsely, the exit is at
  market as soon as it fires — so within `TG_TARGET_NEAR_PCT` (default 2 %)
  of a watched level the loop polls every second and skips the order sweep
  (`tick(light=True)`), with a full tick still running at the ordinary
  cadence underneath so a filled stop is still seen.
* **A new message is the only way in; edits and deletions follow a call
  already taken.** `NewMessage` takes a call; every id is written to
  `tg_calls.json` (`TgCallStore.mark_seen`) before it is acted on, and
  anything older than `TG_CALLS_MAX_AGE_SECS` (90 s) at receipt is dropped,
  so a reconnect's catch-up cannot re-fire one. `MessageDeleted` on a taken
  call **withdraws it** (`retract_call`: cancel a resting entry, square off a
  held position, booked as `message deleted`). `MessageEdited` on one
  **moves it** (`amend_call`): entry → the resting stop-limit's trigger and
  limit are modified (refused if the new entry is at/below LTP); stop → the
  SL-M trigger is modified, and the tick keeps re-trying a refused move and
  exits at market if the premium is already through the edited level; target
  → the watched level moves. A contract change while resting withdraws and
  re-takes; after a fill the position is kept on the new SL/T1 and alerted. A
  chat line edited *into* a call fires nothing. Follow-ups wait up to 20 s for
  a call whose entry is still being placed.
* **A stop moved by hand on the strip is that leg's level, and so is a
  target moved on the card.** The price box's PUT calls `note_manual_edit`,
  which finds the slot owning that SL record and writes `stop_level` on it;
  `slot_stop()` (hand-set level, else the call's `stop`) is what the tick
  re-places, retries and breach-guards against — it never moves the order
  back to the channel's number. A target is not an order, so it has no strip
  row: the card's own box PUTs `/tg-calls/<id>/target` →
  `note_manual_target` → `target_level` on that leg, which `slot_target()`
  prefers (refused if it is below the stop/entry or already through the
  market). Both are per leg — the other leg is untouched — and a later
  channel edit clears both overrides. Editing the resting ENTRY row moves
  the call's entry/limit the same way — and there is one such row per
  account, covering both legs, so a channel edit modifies it once.
* **T1 banked lifts every other leg to its own entry.**
  (`TG_BREAKEVEN_AFTER_T1`, default on.) Only the plan's *first* leg arms it
  — a later leg paying has nothing left behind it to protect — and it is
  armed on the CALL while the level each leg moves to is its own account's
  `entry_fill`, since fills differ per broker. `slot_stop` returns
  `max(call stop, entry_fill)`, so it is a floor and never moves a stop
  DOWN, and a level set by hand on the strip still outranks it. No order is
  sent by the breakeven path itself: the tick already reconciles a resting
  stop that is not at `slot_stop`, so the lift is a **modify**, not a cancel
  and re-place — a stop being replaced is a stop that is briefly not there.
  It is armed on the in-memory call too, so the legs still to be walked in
  that same tick move at once rather than waiting for the next one.
* **A call the market has run past is skipped, not chased.** A stop BUY
  must sit above the LTP; if it does not, nothing is placed and a
  `tg_call_skipped` alert says why. Same for SELL calls, non-index
  symbols, a back-month expiry, or no eligible broker.
* **Nothing cold on the call's path.** The first live call (2026-09-16
  09:49) was answered 12 s late — Fyers symbol-master download, strike-token
  cache and Kite instrument dump all cold — and skipped against a premium
  that had already moved. `tg_call_engine.prewarm` pays those costs when
  the listener connects and again from the 5-minute watchdog; a call then
  costs one live quote plus the orders, which go to every account in
  parallel. `[TgCall] … chain X s, quote Y s` and `… in Z s from receipt`
  in the log are the numbers to watch.
* **With `TG_CALLS_ACTIVE=false` the listener still runs** and raises
  `tg_call_skipped` for every call it would have taken — that is the dry run
  that proves the parse path on real messages before the first order.

**Exit all** (`stop_all_calls`) is handed `route_scoped_exit`'s own result,
and reads two things from it. A leg the broker **refused** to square off
(margin, on 2026-09-21) stays `LIVE` and keeps being managed — the page
cancelled its stop on the way out and the tick puts it back — because a
refusal means the position is still held; it alerts `tg_call_order_failed`
and the call is not stood down. For the legs that did exit, the market
orders the page sent are written back as `leg='EXIT'` records (split across
the legs, oldest first), so the sweep reads the fill and the ledger books a
real price instead of `None`.

Every leg is a `MineOrderStore` record with `strategy='op'`,
`source='telegram'`, `signal_id='tg-…'`, `leg` in `ENTRY|SL|EXIT`, so the
/orderplacement strip, ✕, reconcile and Exit all work on them unchanged;
the page shows calls as read-only `TG` cards (no arm route, no Stand down). Jobs:
`tg_calls_start` 09:10, `tg_calls_watchdog` every 5 min at :15; startup
recovery reconnects after a restart. Status: `GET /api/order-placement/tg-calls`.

**P&L ledger.** Every market exit gets its own `leg='EXIT'` record (from
`exit_selected_records`' new `exits` list), so the status sweep reads the
fill back; once a flat slot's own sells (`_sell_fills` reads only the ids in
the slot's `legs`, since both legs sell the same contract) cover its entry —
or 90 s have passed — `_book_slot` appends a row **per leg** to
`app/order_placement/tg_trades_history.json` (**tracked**, like the algos'
trade histories) with `leg` (`T1`/`T3`), `pnl_per_lot` (points × lot size)
beside `pnl` (× lots at that account). The engine keeps ticking
until every flat slot is booked (`TgCallStore.get_unbooked`). The 📒 Auto P&L
button on /orderplacement reads `GET /api/order-placement/tg-calls/history`.
Tests: `tests/test_tg_call_engine.py`, `test_tg_calls_listener.py`,
`test_tg_call_store.py`.

## Strategy brokers — the brokers decide paper or live (2026-12-08)

Every Simple Trader-chassis tab on /algo (Simple Trader 1-7, ST Touch Break, Hull Suite, 3 SuperTrend, ALL
Indicators = spec `n`) trades **LIVE at exactly the accounts carrying `BROKER_<i>_ST<n>_ACTIVE=true`** (zerodha /
fyers, `BROKER_<i>_ACTIVE` on) at their own `BROKER_<i>_ST<n>_LOTS`, and **PAPER when none does**
(`st_bb_rsi_algo.mode`). **`ST<n>_MODE` is not read any more**; the tab's Paper/Live toggle is gone and its settings
route answers 400 to `mode`. Read at each entry: adding or removing a broker needs no restart. An open position is
untouched: `_leave` sells every leg it holds, so a removed broker is still exited there, an added one joins from the
next entry. The user: "anytime I can change/update/add/remove brokers; no broker = paper".

* `service/strategy_brokers.py` (`overview` / `assign` / `unassign` / `resolve`), routes `GET /api/algo/strategy-brokers`
  and `POST …/strategy-brokers/<assign|remove|resolve>` (+2 rules). One atomic `save_user_vars` per change; removing
  sets `_ACTIVE=false` and keeps `_LOTS`. Only zerodha / fyers slots can be assigned; lots 1-27.
* Pages (`static/js/strategy_brokers.js` + `.css`): **🧾 Brokers** on the /algo Active Trade header — one card per
  account (its strategies, lots, today's ₹, ✕, + Add) and a 📝 Paper card; **broker chips** in each tab's Rule &
  Accounts card; **🚀 Deploy** beside Tick these on every group Combined popup's ⚡ Optimize grid — the set's rows →
  live specs (`d.live`: `{spec}` for Simple Trader / Touch Break, `{kind, symbol, tab}` for Hull / 3 SuperTrend /
  ALL Indicators, matched on the live tab name), one broker + lots, optional **Replace** (that broker runs only this
  set). **Backtest-only rows have no live spec and are listed, not deployed** — they need a spec first.
* **The one-time reset** `scripts/strategy_brokers_reset.py [--apply]` (after 15:45, before the restart that loads
  this): every `BROKER_<i>_ST<n>_ACTIVE=true` → false (lots kept), `ST<n>_MODE` lines commented; backup
  `scratch/Mine.env.bak-<date>-brokers`. Without it, every spec Broker 1 was flagged on while paper (19-40, 54-66)
  would go live at once. Everything then starts paper; the user assigns brokers.
* Not covered: per-broker loss caps / max open (the Combined popup's 🛡 book rules are backtest-only), Candle
  Breakout's own Combined popup (no 🚀), and the other algos (TMF, Straddle, EMA, TG keep their own mode flags).

Tests: `tests/test_strategy_brokers.py` (scratch env file; never env/Mine.env).

## 🏆 All-round #1 tab (2026-12-08)

The 🧩 All groups popup's ⚡ Optimize **🏆 All-round #1** set (37 rows) as its own /algo top tab, at the user's ask:
"don't edit the existing one, use a new tab and include all the strategies". **Specs 74-110** of the Simple Trader chassis
(`simple_trader_live_engine.AR1_TABS`, `PORTFOLIOS`, `ar1_serial`, `family`; page keys `ar1-<n>`, DOM `ar<n>`; flags
`ST74-110_*`, `BROKER_<i>_ST74-110_ACTIVE|LOTS`; routes `/api/algo/simple-trader-{74…110}/*` (+185, api 681); files
`simple_trader_<n>_*.json`). **Paper; no broker flags.** Serial order (1-37):

* 1-4 Simple Trader 2 3 5 7 (74-77) · 5-15 ST Touch Break NIFTY 3 7, BANKNIFTY 3 4 6 7 8 9, SENSEX 1 7 11 = specs 10 14 34 35
  37 38 39 40 19 25 29 (78-88) · 16-19 3 SuperTrend BANKNIFTY #29, SENSEX #31 #34 #40 = 66 57 58 60 (89-92) · 20-21 ALL
  Indicators 70 71 (93-94) · 22-37 the 16 backtest-only 🎓 ALL Indicators rows m3 c2 c5 b3 b4 d1 d3 e2 e3 e4 g1 s1 s2 s5 s6 w1
  (95-110: NIFTY ≈250, BANKNIFTY / SENSEX ≈500, each with its own premium SL / TSL — `_all_ind(..., symbol=, premium=,
  sl_pct=, tsl_x=, tsl_y=)`).
* **Each is a copy, not a link** (`_ar1_copy`: same engine, numbers, window, stops; `spec.source` names the original;
  `spec.portfolio = 'ar1'`). Own threads, books and brokers, so a broker on this tab never touches the original tab, and vice
  versa. The originals' `ST<n>_*` env overrides are not carried (there were none on 2026-12-08). Kind / group are the
  family's, so settings, the rule line, ⚖ Compare and the event-blackout groups are the family's. The original tabs (MINE /
  HULL / TST / SAI_TABS) exclude `portfolio` specs and are unchanged; the 16 🎓 rows stay `backtestOnly` on /backtest.
* **Shared reads** (`service/shared_market_reads.py`, all three portfolio tabs, rewritten 2026-12-11): the threads share one
  candle read per (feed chain, symbol, range), one build of the candles, and one Kite session for option prices — see "Orders
  late after the close" under ⚖ Compare. Simple Trader 1-7 read for themselves as before.
* Page: top tab 🏆 All-round #1 (`algo.html`, `ar1_tabs` from `pages.algo`); each sub-tab is `algo_simple.html` with its
  family's `group` and `pf='ar1'` (a family-labelled sub-tab row, 🧩 Combined `ar1CombinedOpen`, 🧾 Brokers). Only the
  open sub-tab polls (`solo`).
* **Brokers are set-level on this tab** (the user, 2026-12-08: "if I add one broker it should apply to all the strategies"):
  the tab's 🧾 Brokers (`StratBrokers.open('ar1')` → `openSet`) is one row per zerodha / fyers account — ▶ Trade all 37 here,
  Lots each (re-sizes all), Remove, today's ₹, "12 of 37" + Add to the rest when partial (e.g. after a 🚀 Deploy). Each
  sub-tab's broker chips act on all 37 too. The /algo header's 🧾 Brokers shows the tab as ONE line per account (lots, ✕)
  and one "+ Add" option. The server still stores per-spec flags (`assign` / `remove` with all 37 numbers).
* **The set bar** (`StratBrokers.setBar`, `#<p>SetBar` above every 🏆 sub-tab's header): the tab's PAPER / LIVE and where
  (account · lots), Running k/37, today's live and paper ₹, 🧾 Brokers, **▶ Start all / ■ Stop all** (`POST
  /api/algo/strategy-brokers/start|stop {specs}` → `strategy_brokers.set_running`: one env write of every `ST<n>_ENABLED`,
  then each thread started / stopped; no new route rule). A 🏆 sub-tab has no Start / Stop or broker chips of its own;
  its card is just the Rule. Stop does not square off an open position. Active Trade, ⚖ Compare and the
  all-algos Combined list them.
* **🚀 Deploy** (`strategy_brokers.resolve` → `portfolios`): the set maps to its own tabs (21 found, 16 backtest-only) AND to
  this tab (37 found); the dialog offers both and picks the one covering more. `assign(replace=True)` replaces within the
  set's own family only (portfolio tab or own tabs). 🎓 rows are sent with `own: false` when backtest-only.
* **Not checked**: the 16 new specs re-run against their board's trades and ₹ (fields are held equal to `SAI_ROWS`); a live
  2-minute candle; 37 extra threads' load on the server in market hours.

Tests: `tests/test_all_round_portfolio.py`.

## ⭐ Best score #1 tab (2026-12-08)

The same popup's ⚡ Optimize **⭐ Best score #1** set (29 rows) as a second portfolio tab, at the user's ask ("as like in
All-round #1"). **Specs 111-139** (`BS1_TABS`, `BS1_ROWS`; page keys `bs1-<n>`, DOM `bs<n>`; flags `ST111-139_*`; routes +145,
api 826). **Paper; no broker flags.** Serial order: 1-4 Simple Trader 2 3 5 7 · 5-11 ST Touch Break NIFTY 3, BANKNIFTY 3 6 8,
SENSEX 1 7 11 (= specs 10 34 37 39 19 25 29) · 12-14 3 SuperTrend BANKNIFTY #29, SENSEX #34 #40 (66 58 60) · 15-29 ALL
Indicators 70 71 + 🎓 rows c2 c3 b1 b3 d1 e2 e3 e4 g1 s2 s3 s5 s6 (c3 / b1 / s3 are new specs; the other ten are copies of
🏆's). Copies again (`_pf_copy`), so a spec on both 🏆 and ⭐ is two threads with two books.

The portfolio code is generic since this tab: `PORTFOLIOS` (title), `PF_TABS` (sub-tabs by id), `pf_serial(n)`; the page gets
`pf_sets` (`window.PF_SETS`), `algo_simple.html` takes `pf` / `pf_tabs` / `pf_title`, 🧩 Combined is `pfCombinedOpen(pf, title,
tabs)`. A third tab = a `PORTFOLIOS` entry, its rows, its `PF_TABS` line, and the `<id>-` page-key prefix in `algo.js`'s two
`startsWith` lists. Brokers, the set bar, ▶ Start all / ■ Stop all and 🚀 Deploy (which now lists both tabs) were already
per-portfolio. /algo is ~2 MB of HTML with the 66 portfolio panels. **Not checked**: the three new rows re-run against their board.

Tests: `tests/test_best_score_portfolio.py`.

**/backtest groups 🏆 All-round #1 / ⭐ Best score #1 (2026-12-09)**: two entries in the group box after 🎓 ALL Indicators ★
(`PF_SETS` in `backtest.js`, groups `pf_ar1` / `pf_bs1`), listing the 37 / 29 rows in the tab's serial order. Each option is a
CLONE of the backtest entry its copy came from (Simple Trader value, 🧲 `data-stb-row` = source spec, 🟢 `data-tst-row`, 🎓
`data-sai-row`) plus `data-pf`, so picking it fills the form as the original does. The lists are hand-kept: change them when
`AR1_SOURCES` / `_AR1_NEW` / `BS1_ROWS` change. Their 🧩 Combined (`pfGroup` in `backtest_combined.js`, prefix `bcp<id>`) lists the set's rows in order, sectioned by family, each the All groups popup's def for that entry (`window.BT_PF_SETS`); lazy, nothing runs on open. The ❌ Failure group was removed (it was empty).
**The ★ row groups left the group box the same day** (the user: "remove the 3 SuperTrend, Hull Suite, All Indicators group
and its strategy. ST Touch Break group … keep it as a strategy inside the Mine group … remove this group too"): the box is
Live · Simple Trader · ⛏️ Mine · 🏆 · ⭐ · Success · Testing. The 🧲 Touch Break rows are listed in ⛏️ Mine after its plain
entries (`STRATEGY_STATUS.mine` has `st_touch_break`, and `second_candle` (🕒 Candle Breakout) since its live algo went on 2026-12-10; the filter lets `data-stb-row` options through there), and 🧩 Combined
on one of them opens the Touch Break popup. The 🌀 / 🟢 / 🎓 ★ options are still BUILT (unlisted) because 🏆 / ⭐ clone them
and the Combined popups (All groups, 🔎 All Best Params, 🏆 / ⭐) read `HS_ROWS` / `TST_ROWS` / `SAI_ROWS`.
**…and ST Touch Break is ONE entry in ⛏️ Mine** (same day, "merge it all into single with options"): `🧲 ST Touch Break`
(`data-stb-one`, its `data-stb-row` = the row picked), and the form's first block **Row** (`#stbRowPick`, optgroups NIFTY ·
BANKNIFTY · SENSEX, from `MINE_LIVE_TABS`) picks the row → `stbApplyRow`. The per-row options are still built unlisted (🏆 / ⭐
clone them; a cloned row hides the Row box). Saved USE points the merged option at the saved row.

**Moved from ⛏️ Mine to ✅ Success (2026-12-17, the user)**: CPR Stack Reversal, ALL Indicators, ST Touch Break, 3 SuperTrend Touch, Hull
Suite (`STRATEGY_STATUS` in `backtest.js`; `STB_GROUP` is the group that lists the one ST Touch Break entry, and `isStb` in `backtest_combined.js` must
name the same one). ⛏️ Mine keeps Candle Breakout, OI Momentum, Index Contribution, RSI VWAP. The page opened on CPR Stack (✅ Success) until 2026-12-20, when Renko SuperTrend (🧪 Testing) became the default.

**🎓 Simple Trader in ⛏️ Mine (2026-12-31, the user: one strategy with all the options, "we dont need any strategy list")** = `st_all_indicators` under another name (option `data-st-one`)
plus every option of strategies 1-7 ALL Indicators lacks ("Add them"): Buy PE / Both (exact mirror), exit on RSI, Demark pivots, higher-timeframe trend, green candle, BB offset, NIFTY future candles.
**3 and 5 minutes only** (the user, same day; `sto.FULL_TIMEFRAMES`: dropdown, route, Find Best Params). ✅ Success still lists ALL Indicators, unchanged.

* The page sends `full: true`; only then do the route (`_simple_trader_full_run`) and `simple_trader_optimise._all_ind` build `Backtest/simple_trader_full_engine.py`. **`StAllIndicatorsEngine`, which the live algos build, is not
  touched.** The boxes show only when the server says it reads them (`st_full` from `pages.py` → `window.ST_FULL`).
* Each of strategies 1-7 is a setting of it, trade for trade on real candles Oct 2022 → Dec 2026 (strategy 6's "CPR not wide 0.35" = the narrow box at 0.35 with Demark). Strategy 2 alone differed on 2 days, each after a Diwali
  evening session, which its own engine keeps and the others drop.
* Find Best Params keeps those boxes as set; the RSI exit level is searched when the exit uses it. Every row carries the boxes (`stamp_full`), so USE and 🔖 Saved bring them back.
* **5-day side, profit lock, Score (same day, the user: "increase net, win %, PF, decrease avg loss, max DD, worst trade")**, none of them the seven's. Boxes **5-day average side** (`avg5` off | pe | both: a PE only while the candle
  closes under NIFTY's average close of the 5 sessions before) and **Lock when up % / at %** (`prem_be_pct` / `prem_lock_pct`); engine and route default off, the form opens on Both · PE only · 8 / 1. They show only with `window.ST_FULL` 2.
  Find Best Params keeps direction and the 5-day side as set, prices each row with `FULL_STOPS` (never looser than 12 %; the star row keeps the page's exit) and ranks on Score; Worst trade column. NIFTY 2020-01-01 → 2026-12-30, 1 lot, after
  brokerage, no slippage, #1 before → after: 3m 241 → 535 trades, ₹2.01 L → ₹3.47 L, win 54 → 52 %, PF 2.38 → 2.35, avg loss −₹1,307 → −₹1,176, DD ₹9.1 k → ₹11.4 k, worst −₹2.2 k both; 5m 710 → 812, ₹2.96 L → ₹3.46 L, 42.5 → 66.5 %, PF
  1.52 → 1.93, avg loss −₹1,396 → −₹1,746 (the lock removes the small losses), DD ₹21.5 k → ₹22.9 k, worst −₹3.0 k both.
  **On years the search had not seen** (middle of its 6 rows, old → new): chosen to 2023, read 2024-26: 3m ₹73 k → ₹1.38 L, net ÷ DD 4.0 → 6.3; 5m ₹79 k → ₹1.85 L, 2.5 → 7.0. Chosen to 2022, read 2023-26: 3m ₹87 k → ₹1.87 L, 4.8 → 8.4; 5m
  ₹1.37 L → ₹2.57 L but DD ₹27.5 k → ₹47 k and PF 1.53 → 1.22. The two ideas themselves were chosen with all years in view. DD in ₹ rises because there are about twice the trades.
  Tried on ten settings, no steady help: VIX level / rise / last 8 minutes, yesterday's and today's range, yesterday's high / low, 20-day average, day open, VWAP, gap, entry hours, a skipped weekday, and CE under the 5-day rule (`both`).
* **15 rows a board (same evening, the user; `FULL_ROWS`)**: rows that pass the gate, then those that miss only the win rate, then the rest (`_fill_rows`); every priced row stays, best Score first. Rows share the prices of trades they
  both have (`_shared_legs`, `full` only; same figures as before). The page works out Score / Worst trade / Capital needed itself when the server sends none.
* **NIFTY, BANKNIFTY, SENSEX only, and 🧩 Combined (same evening, the user)**: `sto.FULL_SYMBOLS` (symbol box, run, search; others 400); SENSEX runs and searches from 27 May 2024 (`option_priced_from`). The header's 🧩 Combined →
  `static/js/backtest_simple_combined.js` (`SimpleCombined`; no route): Find Best Params for the three indexes one after another, the 6 boards' best 15 rows (90) in the shared `BtGroupCombined` as `preset`s, its own list with ticks and USE, 💰, ⚡ Optimize, Run again.
  Kept per index in `BtCache` (`simplecomb|v1|<body>`; raise v1 when the same body means something else); opening runs only what is missing. The body has the swept boxes at their opening values (`window.SimpleTraderForm.payload`), so USE does not make it stale.
  Optimize takes at most one row per index and timeframe (new `cfg.optGroupOf`; tick box, on by default): a board's rows are near-copies. New `cfg.empty`. Saved prices, 2020-01-01 → 2026-12-30, 1 lot, after brokerage, no slippage, #1 rows: BANKNIFTY 3m ₹2.97 L, DD ₹15.2 k;
  5m ₹4.18 L, ₹15.4 k; SENSEX (from May 2024) 3m ₹1.70 L, ₹9.8 k; 5m ₹1.77 L, ₹12.5 k. In-sample, not checked on unseen years. Tests: `tests/test_simple_combined.py`.
* **Three rules that skip weaker trades (same night, the user: "reduce the number of trades")**, off in engine / route, on when the form opens (`window.ST_FULL` 3): **Stop after a win** (`stop_after_win`: no more trades that day once
  one made option points; `price_with_reentries` reads it off the engine), **Skip after a wide day ×** (`max_prev_range` 1.3: yesterday's range over the average of the 10 sessions ending yesterday), **Min distance from EMA 20** (`min_ema_atr` 1.75 ATR(14)).
  **Find Best Params picks its rows WITHOUT them and prices the rows with them** (`sto.SKIP_RULES`; index-only runs search with them): searched with them on, rows chosen on 2020-23 did worse on 2024-26 (NIFTY 5m Score 2.2 against 8.1). A board also drops rows with the same trades.
  Old #1 → new #1, 6 boards together, 1 lot, after brokerage, no slippage: 3,333 → 2,629 trades, ₹17.5 L → ₹16.7 L; PF up on all six, DD lower on five, win % up on three, average loss about the same, worst trade the same on five.
  Old picks with the rules, on years not used to pick them, middle Score: NIFTY 3m 6.9 → 11.8, 5m 8.5 → 11.0; BANKNIFTY 3m 0.4 → 0.8, 5m 0.05 → 0.4; SENSEX (2026) 3m 1.7 → 1.5, 5m 3.8 → 8.8. **BANKNIFTY rows barely earn on unseen years, with or without them.** The rules were chosen with all years in view.
  Tried, no steady help on all three: ADX, VIX level / rise, the other index's move, wicks, body, entry hours, weekday, gap, VWAP, day open, stop after losses.
* **Slippage counted, stricter entries, varied rows (same night, the user: "optimisation not match to those 7 strategy")**. Why Optimize was worse than strategies 1-7 at ₹300 a trade: the search never charged slippage, never reached their entries (RSI 78, CCI 250, %R −12, BB 3.3),
  and its best rows were near-copies. Now `slippage` (the Combined popups' box, `BtSlip()`; `full` only, BACKTEST ignores it) decides the stop and Score (`after_slippage`, row `slip_net` / `slip_dd` / `slip_win`; `net_rs` stays before it); `FULL_GRID` replaces the base grid; `_varied` picks 28 rows by four
  readings (none / half / all of a trade's cost off, and net) of different kinds to price, best 15 shown; `FULL_STOPS` has six exits. The popup's list, cards and Optimize are all after slippage; it opens on each board's #1, ticks ⭐ Best score first (`cfg.optScore`), and says when the box differs from the searched figure.
  1 lot, after brokerage and ₹300, 2020-01-01 → 2026-12-31: seven 1,219 trades, ₹6.98 L, capital ₹1.20 L (the user's screen; DD ₹40.5 k on its Gross basis); ⭐ #1 1,212 trades, 43.6 % win, ₹8.11 L, DD ₹30.0 k, capital ₹90 k, worst −₹3.3 k.
  **In-sample. On unseen years it is not better than the seven**: NIFTY + BANKNIFTY rows and set chosen to 2023, read 2024-26: ₹1.13-1.28 L, DD ₹64 k; the seven's five NIFTY ones there ₹1.70 L, DD ₹33 k (but those were picked with all years in view).
* **The search made fast (same night, the user: "takes lots of time … repetitive")**: ~17 min for the three indexes → 70 s measured (saved prices, two boards each), every compared board equal to the last digit. `service/simple_trader_search.py` runs each timeframe in a
  process of its own (`scripts/simple_trader_search.py`, nice 10, at most 6 at once); it reads SAVED option prices only and asks the app ("ask") for legs not saved or entered in the last 45 days, so logins, Zerodha and ICICI stay in the app. A process that fails is searched in the app (slow; the log says
  `process failed, searching here`). Repeats removed: `ebf.split` looked at the events file once a trade (every sweep gains), `attach_option_legs(each_stop=)` reads a leg's candles once for all exits, `trade_after` and `_mask` of the full engine. The popup runs the three indexes side by side.
  **`_signals` of the full engine now writes the entry rule itself** (the parents' was too slow): a change to a gate in `StBbRsiEngine.signals` must be made there too; `tests/test_simple_trader_search.py` fails otherwise.
* **🏅 Best on all six (same night, the user: "low capital, high Net P&L, less trades, high win rate, low max DD, low worst trade")**: this popup's ⚡ Optimize lists it first and ticks its #1 (`cfg.optSix`, `BtSixPoints`): sets earning ≥ 60 % of the highest net found, six ranks with equal
  weight, no month rule (🏆 All-round keeps only the sets with the most months positive, which are large). Against the 🗓 #1 the user had ticked, at ₹300: 2,518 → 1,462 trades, win 33.0 → 43.4 %, ₹9.28 L → ₹9.55 L, DD ₹86.2 k → ₹41.8 k, worst −₹3,279 → −₹3,276, months + 69 → 50 of 84.
  Capital here now counts slippage in its drawdown buffer (`cfg.capSlip`, this popup only): the old set's ₹1.12 L is ₹1.57 L that way, the new one's ₹1.27 L. **In-sample**: NIFTY + BANKNIFTY sets chosen on 2020-23 by this rule (middle of 5) made ₹1.50 L with DD ₹86.9 k in 2024-26, against ₹6.74 L / ₹25.6 k when chosen; no
  other pick did better on Score. Tighter premium stops (8-10 %) cut the worst trade by ₹0.3-1.2 k on most rows, but nearly always cost net and win %; the −₹3,276 is one trade sold through its stop.
* **🎯 Capital up to / Net at least (later that night, the user: "max capital below 1L and P&L above 10L")**: two boxes in this popup (₹1 L / ₹10 L, remembered), `cfg.targets` + `BtTargets`; ⚡ Optimize lists the sets that reach both first, best Score first, and ticks #1; when none does it says so, lists the highest net within
  the capital and ticks 🏅. No set of whole books reached both (best found ₹9.6 L at ₹99 k): what does it is a limit on trades open at once (tried none / 4 / 3 / 2), so such a set carries `maxOpen`, and ticking it sets the report's **Max open** box, which 💰 Capital now reads here too (`report.rows()`); this popup's rules are its own
  (`rulesKey`). These sets may hold several rows of one index and timeframe. Two trades in one minute with one place left: by row id, everywhere (`inBook`), else grid and cards differ. #1 on the test boards, 1 lot, after brokerage and ₹300: 6 rows, max 3 open, 1,756 trades, 42.9 %, ₹10.10 L, DD ₹35.5 k, worst −₹3.3 k, capital ₹88.5 k, months + 62 / 84.
  **In-sample**: NIFTY + BANKNIFTY sets chosen this way on 2020-23 (₹8.8 L, capital ₹73 k) made ₹2.8 L in 2024-26 with DD ₹97 k, needing ₹1.5 L. /algo has that limit for the Simple Trader tab since 2027-01-01 (below).
* **Last 3 yrs at least × (same night, the user: "Increase the Average return of the last 3 years to more than 2.0%", read as 2.0× = 200 % a year)**: third 🎯 box (`targets.ret`, default 2, 0 = none), on the grid's Return a year · last 3 yrs. #1 on the test boards: 7 rows, max 3 open, 1,456 trades, 44.6 %, ₹10.08 L, DD ₹38.8 k, worst −₹3.3 k,
  capital ₹91.8 k, 2.05×, months + 59 / 84. 2.5× was not found with the other two (closest 2.24×). **In-sample**: NIFTY + BANKNIFTY sets chosen this way on 2020-23 (2.8× there) made 0.4× a year in 2024-26 on ₹1.6 L capital; chosen on 2024-26 (1.83×), 1.77× in 2020-23.
* **🔭 Check on unseen years (31 Dec night, the user: "Add the check")**: under ⚡ Optimize's grid, started by every Optimize (or its own button); Years kept aside 1 / 2 (default) / 3. Find Best Params runs again for each index with `later_from`
  (`full` only): the search and its pricing get no candle from that day on (`sto.early_bars`), then `add_later` gives each chosen row its trades after it (`later`; equal to its BACKTEST there, checked on 9 real rows). The page (`SimpleCombinedRows.unseen`) makes
  ⚡ Optimize's picks from those rows and walks the same sets over the kept-aside years. Kept in `BtCache` (`simplecheck|v1`); ~50 s the first time. The strategy's rules, grids and exits were still written with all years in view.
  First run, chosen to 2024, read 2025-26 (SENSEX chosen on 7 months), ₹300 slippage: 🎯 1.89× a year → 0.47×, capital ₹85 k → ₹1.41 L, DD ₹20 k → ₹79 k; 🏅 1.43× → 0.51×; ⭐ 1.16× → 0. Rows that made money there: NIFTY 30 of 30, SENSEX 29, BANKNIFTY 20.
  Without BANKNIFTY the 🎯 set read 0.63× (₹94 k a year against ₹66 k) and 🏅 0.75×; but NIFTY + BANKNIFTY chosen to 2023 and read 2024-26: 🎯 0.63×, 🏅 0.30×, ⭐ 0.56×; NIFTY alone 0.35 / 0.27 / 0.27×. **So leaving BANKNIFTY out is no steady help.**
* Not in it: strategy 1's own RSI level for a PE (here always 100 − the CE's). 🔎 All Best Params does not run it.
* Tests: `tests/test_simple_trader_full.py`.

## 🎓 Simple Trader = the eight ticked rows (2027-01-01)

The user: "Ticked strategy should be updated or replaced in Simple Trader group and also with live algo Simple Trader". The 8 rows of the 🧩 Combined — Simple Trader popup's ⚡ Optimize
(🎯 #1, "8 · max 3 open") replaced strategies 1-7 on /algo's Simple Trader tab and in /backtest's 🎓 group. **Specs 168-175** (`_full_row`, `SIMPLE_TABS`, portfolio id `simple`, kind `st`, group
`stf`, engine `SimpleTraderFullEngine`; page keys `simple-<n>`, DOM `sim<n>`; routes +5 net, api 681, inventory 771). **Next free spec 200** (176-199: next section). 1-7 are in `RETIRED` (never reuse; they still template 🏆 / ⭐ copies, which are
unchanged) and their books `simple_trader_{1..7}_*.json`, real trades included, stay on disk but are on no page. Where this file says "Simple Trader 1-7" live, it is history.

* **Rows**: 168 BANKNIFTY 3m #7 · 169 BANKNIFTY 5m #7 (touch stop) · 170 BANKNIFTY 5m #9 · 171-174 NIFTY 3m #1 #11 #5 #7 · 175 SENSEX 3m #5 (signals to 14:30, out 15:00). Each buys CE and PE, with the popup's own rules (PE only under the
  5-day average, no trade after a wide day, distance from EMA 20, stop after a win). The specs are the only record. `/backtest`'s group is built from them (`OWN_PF`, `pages._pf_own_rows`).
* **Same account settings as before** (`BROKER_<i>_SIMPLE_*`, `ALGO_SIMPLE_SWITCH`): it was on Paper at the change and stays there; Broker 1 was taken off it on 2027-01-01 (its trades are mostly 🏆's too): no account, so paper whatever the switch says.
* **At most 3 trades open across the tab** (`sim.MAX_OPEN`, `ALGO_SIMPLE_MAX_OPEN`, 0 = none; read at each entry). `take_slot` holds a place until every leg is sold and buys nothing if a book cannot be read. A trade over the limit is
  `t['skipped']`: followed on paper only so its strategy goes on as in the backtest, no order, alert, history or ₹, shown as missed; ⚖ Compare leaves it out and counts it (`lvb.over_limit`). Live is first come, first served; the backtest
  settles trades of the same minute by row. Limits are for one tab only.
* **45 days of history** a strategy (`STF_WARMUP_DAYS`): EMA 200, the 10-session range and the 5-day average need it; earlier days are read once a day (`_long_rows`).
* **After a touch stop the next candle may trade again** (`stop_min`): live judged the stop by the time it was SOLD, a second or two into the next candle, and lost that candle's signal. This also applies to every other `st` spec with a touch stop.
* 🧪 Backtest, 🧩 Combined and 💰 Capital apply the limit (Max open 3, a box in the first two). Checked on a stand-in with the board's own trades: 1,936 trades, 42.8 %, ₹11,11,553 after brokerage and ₹300 slippage, DD ₹39,243, capital ₹92,186,
  63 of 84 months positive: the popup's figures. 💰 reads ₹85,687, before slippage, as for every tab.
* Replayed on stored candles (8 specs × 19 days, 123 trades): every entry the backtest's. **The live order path was only tested with fakes.**
* **In-sample**: sets chosen this way up to 2024 made 0.47× a year in 2025-26 against 1.89× when chosen, with capital ₹1.41 L and DD ₹79 k.

Tests: `tests/test_simple_trader_eight.py`.

## 🏆 / ⭐ / 📈 took the same eight, with a limit each (2027-01-01)

The user, shown the options, chose "the 8 new strategies, and a limit": the old Simple Trader rows left these tabs (74-77, 111-114, 150-152: **never reuse**; books stay on
disk, on no page) and copies of 168-175 head each: **176-183 🏆, 184-191 ⭐, 192-199 📈** (`_PF_SIMPLE_FIRST`; `_tabs` puts them first). Now 41 / 33 / 23 strategies; every other spec kept its number, not its serial.
Older sections below still say 37 / 29 / 18. Routes +65 (api 746, inventory 836).

* **At most 5 / 6 / 4 trades open** (🏆 was 6 until that afternoon) on 🏆 / ⭐ / 📈 (`sim.MAX_OPEN`, `ALGO_<AR1|BS1|HR1>_MAX_OPEN`, 0 = none), every family, by the Simple Trader tab's rules above. 🧪, 💰 and /backtest's 🧩 use the same.
* 1 lot, 2020-26, after brokerage and ₹300 slippage, net on capital: 🏆 ₹33.2 L on ₹3.32 L → ₹35.7 L on ₹2.04 L; ⭐ ₹28.1 L on ₹2.67 L → ₹32.8 L on ₹1.90 L; 📈 ₹17.3 L on ₹1.39 L → ₹24.4 L on ₹1.52 L. The limit cuts the
  capital, the swap adds the net. In-sample. The new rows earn less a trade (₹617 against ₹725) and trade more.
* **The same trade is now on up to four tabs**: an account on two of them buys it twice (Broker 1 was on 🏆 and Simple Trader until 2027-01-01), and the limits are per tab.
* /backtest: `_pf_own_rows` sends these rows and the limit for 🏆 / ⭐ too, so backtest.js's hand-kept lists no longer hold Simple Trader.
* **Looked for more the same day, nothing kept** (chosen on earlier years, read on later): dropping the weakest 15-60 % of strategies (by net, net a trade or net on capital) mostly earned less per rupee on unseen years; one trade an index and side,
  one an option, a daily loss stop, no entries after 13:00 / 14:00, no CE beside a PE: worse, or good in some years only. A lower limit does trade profit for capital in nearly every period: 🏆 max 4 ₹4.10 L a year on ₹1.52 L against ₹5.10 L on ₹2.05 L; ⭐ ₹3.79 L / ₹1.46 L against ₹4.69 L / ₹1.90 L.
  **88 % of the Simple Trader tab's trades are also bought by 🏆 at the same account (Broker 1)**: without that tab the account needs ₹2.05 L, not ₹2.94 L, and earns ₹5.10 L a year, not ₹6.74 L.
* **Second look (same day): 20 entry filters on the older strategies, none kept** (after a wide day, 5 / 20-day side, distance from EMA 20, VIX up / level, the day's range, side of the open / previous close / previous high-low, stop after a win or 1-2 losses): each lowered net, or helped in some years only.
  What did hold in nearly every period is Overnight Momentum SHARING an account with one of these tabs (it trades at other times): 🏆 max 6 ₹5.10 L a year on ₹2.05 L (249 %) → max 5 + Overnight ₹5.58 L on ₹2.07 L (269 %); max 4 + Overnight ₹5.00 L on ₹1.84 L (272 %).
  **Applied that afternoon (the user)**: 🏆 max 5, and `BROKER_1_OVN_ACTIVE` / `LOTS=1` beside Broker 2 (Overnight stays on paper). Overnight is Zerodha only, so not at Saranya (Fyers), and its own rows were chosen on these years.
* The copies share their work: `_SharedRunIn` (45 days read once per index, not per thread) and `sim._read` (one reading for the very same candles and numbers). All 32 decide in ~0.3 s, alone ~2.0 s. Not seen in market hours.

## 📈 Highest return #1 tab (2026-12-10)

The 18 rows the user ticked on /backtest → 🔎 All Best Params → Combined (2020-01-01 → 2026-12-09, 1 lot, net of brokerage, 4,020
trades) as a third portfolio tab. **Specs 150-167** (`HR1_TABS`, id `hr1`; page keys `hr1-<n>`, DOM `hr<n>`; flags `ST150-167_*`,
`BROKER_<i>_HR1_ACTIVE|LOTS`, `ALGO_HR1_SWITCH`; routes +90, api 641, inventory 731). **Paper; no broker flags.**
The first set (10 rows, specs 140-149) ran on paper for one afternoon and was replaced the same day: **do not reuse 140-149**, their
paper books (`simple_trader_14x_*.json`) stay on disk unread.

* **Rows**: 1-3 Simple Trader 2 NIFTY, 5 NIFTY (on the future, `data='fut'`), 7 SENSEX · 4-13 ST Touch Break NIFTY BUY #3 (3m) #17 (5m),
  SELL #4 (3m); BANKNIFTY Both #7 (15m), BUY #1 (15m), SELL #1 (3m, VWAP) #13 (5m, VWAP); SENSEX Both #13 (15m), BUY #1 (3m), SELL
  #20 (15m) · 14 Hull Suite SENSEX 15m #1 · 15-18 ALL Indicators BANKNIFTY 2m #1, 3m #3, SENSEX 1m #2 #3. Find Best Params rows with
  **numbers of their own**, not copies (`source` None): the specs are the only record. `_hull` takes `symbol` / `premium` for row 14.
  Names end `· 10 Dec` because 🚀 Deploy finds a row by name and 🏆 / ⭐ hold older rows of the same board place.
* **How they were recovered**: the sweeps lived in the user's browser; each board was re-run offline (disk candles + option cache) and
  matched on the ticked chips' trade counts (each row within 0-4 trades; the short ones are the running December contracts, which
  Breeze serves only after expiry). BANKNIFTY BUY #1 sat under a tooltip in the screenshot. Merged: 4,007 trades, ₹27,62,277, 44.6 %
  win, DD ₹23,832, worst −₹4,989, 76 / 84 months +. In-sample.
* **/backtest group** 📈 (`pf_hr1`): built from the specs (`pages._pf_own_rows` → `window.PF_OWN`, every id in `sim.OWN_PF`), so no list to keep
  by hand. Options carry `data-own`; `pfOwnSelected` / `pfOwnApplySt` / `hsApplyRow` fill the forms (Simple Trader 1 / 2 / 5 / 7 only:
  `PF_OWN_ST`), `ownDef` builds its 🧩 Combined, which re-runs to the boards' rows (4,007 trades, ₹27,62,298, DD ₹23,828).
* `algo.js` reads the portfolio prefixes from `PF_SETS` (`_pfPrefix`): a new tab needs no edit there. Blackout group `hr1` added.
* **Live vs backtest**, replayed on the last 40 sessions: every entry at the backtest's minute except row 7. **Gap fixed 2026-12-14 (every
  Touch Break spec)**: `st_touch_break_live_engine.on_bar` returned after an exit, so a candle that closes a trade AND is a new touch
  armed nothing live, while the backtest trades it (its `free_from = exit_k + 1` is the BREAK candle) — row 7: 19 of 299 trades, +₹12 k
  in 7 years; it cost row 7 its 10:32 sell on 2026-12-14. It now falls through to arming after an exit, and reads the NEWEST open trade
  (a restart's catch-up books exits only at the end).

Tests: `tests/test_highest_return_portfolio.py`.

## ATM Straddle live algo

The Backtest page's ⚖️ straddle run live — the **ATM Straddle** tab on /algo (`templates/algo_straddle.html`,
`static/js/algo_straddle.js`), the thread `algo/straddle/straddle_algo.py`, the brain
`service/straddle_live_engine.py`, routes `/api/algo/straddle/{status,settings,history,start,stop,square-off}`, jobs
`straddle_start` 09:05 + `straddle_watchdog` (and startup recovery). Added 2026-11-04, **paper by default; the live
order path has never been exercised**. The tab's boxes are the Backtest form's, defaulting to the row it was chosen on
(weekly · Monday · 15:15 · T50/S25 · re-centre 200 ×2 · lock 40→30 · compounding ₹2.5 L / ₹2.5 L). The boxes are locked
until the Settings card's Enable button is clicked, and lock again on every page load (page-side only; the route does not check it).

```
STR_MODE=paper              # live = real orders; the tab's toggle, read at each ENTRY
STR_ENABLED=true            # the tab's Start/Stop — new entries only, never an open position
STR_CADENCE STR_ENTRY_DAY STR_SKIP_ONE_NIGHT STR_ENTRY_TIME STR_TARGET_PCT STR_STOP_PCT STR_ADJUST STR_ADJUST_PTS
STR_MAX_ADJUST STR_WINGS STR_LOCK_AT STR_LOCK_TO STR_LOTS STR_COMPOUNDING STR_START_CAPITAL STR_PER_LOT
BROKER_N_STR_ACTIVE=true    # per account, with BROKER_N_ACTIVE; zerodha ONLY
BROKER_N_STR_LOTS=1         # per account, when compounding is off; an account without it is refused, never guessed
```

Load-bearing:

* **One rule, two drivers.** `adjust_action`, `lots_for_capital`, `entry_days`, `weekly_expiry` and `contract_expiry` are
  the backtest's own; a test holds every adjustment type booking the backtest's points and every entry rule picking its
  dates. An expiry the exchange does not list moves to the listed one in its week or is refused (Tue 2026-11-10 is a
  holiday: Mon the 9th sells the 17th).
* **Where live must differ** (the engine's docstring): target/stop/lock read on every 5 s poll and exit at market, so a
  spike between two closes can trip it where the backtest's closes would not; the 5-minute "close" is the first poll after
  the boundary; the expiry exit is 15:25, not settlement; one position at a time (a monthly still open is not doubled).
* **It does not go through `_dispatch_order_to_brokers` or `MineOrderStore`.** The dispatcher picks the nearest expiry; every
  order here is NRML on a named tradingsymbol, and the Order Placement strip's Exit (written for bought options) must not
  reach a short. So it is not on that strip: the tab's **Square off** is the way out, or the broker.
* **Nothing rests at the broker.** A position is only managed while the app runs and Kite is logged in (the token dies every
  morning); no quotes on an open position raises `straddle_order_failed`. An overnight gap cannot be stopped: 2026-02-03.
* **The leg decides, not the flag.** `held` per account is what is managed; Stop, a Paper toggle or a cleared flag never orphan
  it, and `ensure_running` starts the thread for an open position whatever `STR_ENABLED` says.
* **Buys first**, then sells. A short refused at entry (Kite accepts, then rejects on margin — fills are read back) unwinds
  that account; a failed buy-back stops that account's new short. **An exit is retried every poll until flat**, capped at the
  broker's NRML net (unreadable positions hold the exit rather than send blind); `_reconcile` compares each minute.
* **Compounding is per book:** each account (and paper) on its own start + booked P&L. The history row carries each account's
  gross and net; net uses the backtest's ₹100 per leg so the two compare, not Zerodha's real charges.

Tests: `tests/test_straddle_live.py` (a fake broker; nothing there can reach a real one). Contract lookup was checked read-only
against real Kite on 2026-11-04; live quotes and positions were not (no login yet that morning).

## ST Touch Break live algo (Mine → NIFTY)

The Backtest page's **ST Touch Break** (Mine group) run live on NIFTY options — the **Mine** tab on
/algo with one sub-tab, **NIFTY - Both - 3m** (renamed 2026-10-28; `templates/algo_simple.html` with `group='mine'`, `static/js/algo_stbb.js`
config `'mine-nifty'`). Added 2026-10-27, **paper by default**. It is *strategy 8 of the Simple Trader
chassis* (`algo/simple_trader/simple_trader_algo.py`, `PROFILES[8]`, flags `ST8_*`, routes
`/api/algo/simple-trader-8/{status,settings,history,start,stop}`, state `simple_trader_8_*.json`), not a
copy of it: thread, paper/live legs, broker fills, history and alerts are the Simple Trader ones. The
Simple Trader tab and its Combined view are still 1-7.

```
ST8_MODE=paper              # live = real orders; the tab's toggle, read at each ENTRY
ST8_ENABLED=true            # the tab's Start/Stop (scheduler honours it, job simple_trader_start)
ST8_DIRECTION=both          # both (the default since 2026-10-28) | long (BUY, CE) | short (PE); the tab's Direction box
ST8_ST_PERIOD=7  ST8_ST_MULT=1.5  ST8_STOP_TOUCH=1  ST8_MIN_WICK_PCT=40  ST8_TOUCH_TOL_PCT=0   # the Backtest form of 2026-10-28
ST8_MIN_BODY_PCT=50         # break candle's body share of its range, closing the way it broke (0 = off)
ST8_OUTSIDE_BAR=close       # close = an outside break candle goes the side it closes on | first = side crossed first
ST8_PREMIUM=250  ST8_MAX_TRADES=5  ST8_SL_PCT=0  ST8_TSL_X=0  ST8_TSL_Y=0     # premium stop off, as the backtest
BROKER_N_ST8_ACTIVE=true    # per account, with BROKER_N_ACTIVE; zerodha/fyers ONLY
BROKER_N_ST8_LOTS=1         # per account; an account without it is refused, never guessed
```

Load-bearing:

* **The rule is the backtest's, and only what can be known live.** `service/st_touch_break_live_engine.py`
  builds `StTouchBreakEngine` on the closed candles and reads its own `indicators()` / `touches()` — never a
  copy. A touch candle that has just closed **arms** the next candle (nothing is ordered); the order goes out
  the moment the index trades through the touch candle's high (low for a short) inside that candle; if the
  candle closes without it the setup is `expired`. **With `ST8_MIN_BODY_PCT` above 0 or `ST8_OUTSIDE_BAR=close`
  (both are the defaults since 2026-10-28) the break is judged at the break candle's CLOSE instead** — both read
  that close — and the order goes out then, at the close, not at the level: a later fill than the backtest's,
  which fills at the level with the close already known, so the backtest is this setting's ceiling. Entries
  from 10:00 (`Spec.entry_start`). A close a restart is catching up on is `missed`, not chased. Exit is the index **trading through** the previous
  candle's SuperTrend line (`ST8_STOP_TOUCH=1`, the default; not on the entry candle) or, with
  `ST8_STOP_TOUCH=0`, a candle **closing** past it — or 15:14.
  Tab 8 is Bounce only; 9-15 may take Through setups (below).
* **A touch stop the 5 s poll missed is caught at the close** (since 2026-10-30). The backtest exits on any
  candle whose low (high) trades through the previous candle's line, even if it closes back; a spike that
  reverses between two polls is invisible live, so `on_bar` also checks the closed candle's low/high against
  `stop_line` and exits at that close (`SuperTrend stop`) — same decision as the backtest, a few seconds late.
* **…and at the close of the MINUTE, both sides, since 2026-11-16.** That day (tab 1, line 25,215.41) minute
  11:46 dipped to 25,215.15 and closed 25,216.0; the 1 s poll never saw it, live sold at 11:47:05 (243.5 quote,
  244.35 fill) while the backtest had sold at the line at 11:46 (249.55). Live now reads each closed 1-minute bar
  while a touch-stop trade is open (`_minute_events` → `tb.on_minute`, today's minutes from the candles' own
  provider, only the forming candle's) and sells after a minute whose low/high crossed the line. The backtest
  books a crossing minute that **closes back** on the trade's side (`_wick_close`) at that minute's close,
  stamped a minute later and priced as a close exit (246.7 that day); a minute that closes through the line is
  still the level fill, mid-minute.
* **Price is read only while something waits on it** — an armed setup's break candle, or an open trade
  under a `touch` stop (`_price_events`, polled at the chassis's 5 s). The chassis gained two hooks for
  this, `_price_events` and `_signal_text`, both no-ops for the other seven.
* **A level the index has already run past is not chased.** If the first read is more than
  `MAX_CHASE_RISK_FRAC` (0.5) × the setup's risk (level to the SuperTrend line) beyond the level, the
  setup is `missed` and nothing is sent. A restart catching up the morning arms old candles whose break
  windows are long gone: they can never fill (`on_price` keys on the clock) and expire on the next candle.
* **Order path = Simple Trader's `_enter_live`** (`strategy='st8'` in `_dispatch_order_to_brokers`, which
  routes on `BROKER_N_ST8_ACTIVE`, takes no automatic `entry − 20` stop and refuses to size itself —
  `_STBB_FLAGS` was widened to 1-8). With `ST8_SL_PCT` above 0 an SL-M rests at the broker at the initial
  stop; the trail and the SuperTrend exit are managed here, so with SL 0 the **only** protection if this
  app is down is the Order Placement strip. **The live order path has never been exercised**: run paper for
  a day first and read the log lines (`touch candle … waiting for the index to trade above …`).
* The sweep behind the Backtest page's Find Best Params does not reach here: the tab's boxes are the
  numbers it searches (SuperTrend length/factor, direction, stop, min wick) plus min body and the outside-bar side, set by hand.

**Mine sub-tabs 9-15 (2026-10-30, paper; replaced the 2026-10-29 rows 9-16).** The Backtest page's ★ Saved
rows (the eighth, `Both ★ Default`, is 8) are strategies 9-15 of the same chassis, one sub-tab, thread,
`ST<n>_*` flag set, `BROKER_N_ST<n>_*` and `simple_trader_<n>_*.json` each: `_touch_break()` in
`simple_trader_live_engine.py` builds them from the saved row's numbers (timeframe · ST len/factor · setups ·
stop · wick/tol/body · outside bar · from/until · square-off · trades a day), `MINE_TABS` lists 8-15 for the
page. Tab names end in the saved row's label: `NIFTY - Sell - 5m - #15` (9), `- Sell - 5m - #9` (10),
`- Sell - 5m - #8` (11), `- Sell - 3m - #6` (12), `- Sell - 3m - #2` (13), `- Buy - 3m - #8` (14),
`- Buy - 5m - #2` (15). They briefly lived at 17-23 the same evening. The old rows' `ST9-16_MODE` (all
`live`) / `BROKER_1_ST9-16_*` flags were deleted first and their `simple_trader_9-16_*.json` renamed
`*.removed-20261030.json` (the 10/12/13/15 histories hold that day's real trades), so the new rows start
paper with empty books (env backups `scratch/Mine.env.bak-20261030-*`). Candles, window, square-off and
setups are fixed in the spec (`fixed['modes'|'entry_end'|'exit_cutoff']`), not settings.
* **Through setups trade live since 2026-10-30** (9, 14; 12/13 take Bounce + Through on the SELL side). A
  Through breaks THROUGH the line (uptrend touch → short under the touch low); it needs no SuperTrend flip to
  enter — if the break candle closes with the trend still against it, it is out at that close, as the
  backtest's `SuperTrend flip`. One side is armed per touch unless the row is Both direction + Bounce and Through (BANKNIFTY #2 / #4), which arms both. The
  chase guard measures a Through against the touch candle's range, since its level sits on the line.
* **An intrabar row only ever watches the side it can trade** (since 2026-11-13). With the break judged
  intrabar (body 0, outside bar `first`), `simulate` drops a side the row's direction / setups rule out
  *before* the outside-bar "crossed first" tie-break (`_side_ok`), as live arms only that side. Until then
  an outside bar that crossed the wrong side first was read as that side and thrown away: live's tab 2
  short of 2026-11-12 11:25 (over the touch high at 11:25, under the low at 11:26) was missing from the
  backtest. Close-judged rows are unchanged (live's `_confirm` uses the same close rule).
* **An intrabar option leg is read where the index crossed, not mid-minute** (since 2026-11-13,
  `attach_option_legs` → `_cross_frac` → `legs_at`'s `entry_frac` / `exit_frac`; every Simple Trader-style
  backtest that prices options shares it). When the level lies between the index minute's open and close,
  the option is read that share of the way from its own open to close; otherwise (a wick) it stays the
  open/close mid. **Superseded 2026-11-26**: every intrabar leg is now read on the minute's PATH (open → first
  extreme → second extreme → close, `second_candle_options._path_point` → `cpr_option_service._path_read`, the
  Candle Breakout's reading), wick fills included — Touch Break 2's 09:45 entry that day was a dip to the level:
  mid-minute 247.93, path 257.18, live 256.6. Boards / saved rows priced before then read wick fills mid-minute. Tab 3's 2026-11-13 14:31 stop: index 25,092.95 → 25,104 against a 25,101.48 line, PE
  254.65 → 243.50 — mid 249.6, now 246.3, live filled 244.75. What is left between a backtest row and live
  is the 1-minute data against the 5 s poll, and fills (Kite slippage); a day the app was down (11-09) has
  a backtest trade and no live one.
* **The backtest fills a close-judged break at the close** (`StTouchBreakEngine.confirm_at_close`: body > 0
  or outside bar `close`), as live does. Until 2026-10-30 it filled at the level with the close known —
  look-ahead worth half to two-thirds of every such row's points; boards and saved rows from before then
  overstate them.
**ST Touch Break → NIFTY / SENSEX (2026-11-29, paper).** The /algo top tab now has an index row: NIFTY holds 1-8
(specs 8-15) and SENSEX 1-13 = **specs 19-31** (replaced 2026-12-06, below: 1-14 = 19-31 + 69), the 13 rows ticked on a SENSEX sweep's 🧩 Combined — Best Params popup
(Both #1 #2 #3 #5 #7 #8 #9 #10 #12 #18, BUY #1, SELL #1 #2), ≈500 premium, BFO, flags `ST19-31_*` /
`BROKER_N_ST19-31_ACTIVE|LOTS` (none set: all paper, no account). `_sensex()` rows in `simple_trader_live_engine`;
`MINE_TABS` is NIFTY then SENSEX, and **each index numbers its own** (`mine_serial`) — tab labels, alerts, Active
Trade, ⚖ Compare and the /backtest 🧲 group all read it. Picking a SENSEX 🧲 row sets SENSEX, premium 500, lot 20.
Three rows are 15-minute (20, 23, 25) — the first 15m Touch Break rows live.
**SENSEX replaced (2026-12-06): specs 19-31 + 69**, the 14 rows ticked on a newer SENSEX sweep's Combined popup (≈500,
priced from 2024-05-27, Score-ranked, exits polished on the option): Both #1 (5m) #6 #9 (15m), BUY #6 (3m) #16 (5m), SELL
#3 #4 #13 #21 #22 (15m) #5 (3m, VWAP) #11 #12 #23 (5m). Most carry breakeven → lock and a premium SL (`_sensex(..., vwap_side=,
breakeven_rr=, lock_to_rr=, sl_pct=)`). 19-31 reuse the numbers and keep their `BROKER_1_ST19-31_ACTIVE|LOTS` flags (no MODE,
so paper; **a tab switched to Live orders at Broker 1**); **69 is new with no broker flag** (SENSEX serial 14; routes 559 →
564). Old paper books archived `simple_trader_19-31_*.removed-20261206.json`. Each row re-run (cache-priced, from 2024-05-27)
within 1-4 trades and ~2 % ₹ of its chip (BUY #16 ₹99.7 k vs ₹1.06 L). `OPTION_DATA_FROM['SENSEX']` is now 2024-05-27, the
Combined popup's `SENSEX_OPTIONS_FROM`. Next free spec 74 (70-73 = ALL Indicators).
**Find Best Params read intrabar fills mid-minute (fixed the same day)**: `verify_on_option` never passed `index_minutes`
to `attach_option_legs`, so every intrabar leg on a Touch Break board was read mid-minute while BACKTEST and live read it
on the minute's path. The 14 ticked SENSEX rows' Combined read ₹15.74 L / 40.3 % / DD ₹39 k on the board and ₹12.49 L /
36.6 % / DD ₹82.7 k in the 🧲 group's BACKTEST (Both #1 alone ₹2.07 L → ₹1.46 L, 47 → 40 % win). The board now prices
as BACKTEST does (test `test_the_board_prices_on_the_index_path_as_backtest_does`); boards built before this overstate.
Re-swept path-priced, a greedy 14-row Combined of the new SENSEX boards reads ₹15.45 L / 39.4 % / DD ₹44 k (cache-priced).
Hilega Milega and MA + HTF's boards also omit `index_minutes` — not checked (Simple Trader's / ALL Indicators' fixed 2026-12-07).
**SENSEX replaced again that afternoon (the user: "Yes, replace them")**: specs 19-31 + 69 are now that greedy 14-row set
(Both 5m #3 #5 #7; BUY 3m #2 #6, 5m #7; SELL 5m #1 #2 #3 #13 #14, 3m #4 #6 #16 — "#n" = rank on the path-priced board, not
the page's). Each spec, sent as the 🧲 group sends it, re-runs to its board row to the rupee (Σ ₹15,44,996). The morning's
14 rows' books are archived `*.removed-20261206b.json` if any were written. BACKTEST (`run()`) also drops RBI-day entries,
so the 🧲 Combined reads a little under the board. Flags unchanged (19-31 Broker 1, 69 none), paper.
**BANKNIFTY (same evening): specs 32-53**, the 22 rows ticked on a BANKNIFTY sweep's Combined popup (Both #2 #4 #7 #17,
BUY #7 #8 #9 #10 #12 #14-#18 #20-#22, SELL #1 #7 #10 #13 #16), ≈500, lot 30, monthly contract (nearest listed), `_banknifty()`.
Page order NIFTY → BANKNIFTY → SENSEX. Both #2 / #4 are Both direction + Bounce AND Through, so **a touch now arms both
sides** when a row allows both (`st_touch_break_live_engine.on_bar`); at the close `_confirm` leaves at most one, intrabar
the first crossed enters and the other expires. Before, live armed the bounce side alone. The api blueprint is at 450 rules (489 since the 3 SuperTrend live algo's 35 on 2026-12-02).
**BANKNIFTY replaced (2026-12-06): specs 32-40**, the 9 rows ticked on a newer BANKNIFTY sweep's Combined popup (Score-ranked,
VWAP side / breakeven / lock swept, premium SL fitted per row): Both #1 (3m) #7 (5m), BUY #1 #2 #3 (15m, BE 1.5 R → lock
0.25 R, premium SL 25 %) #10 (3m, VWAP, SL 30 %) #13 (5m), SELL #1 #2 (3m, VWAP) — all outside bar `close`, so close-confirmed.
Decoded from the chip label = `SWEPT` order + `sl_pct` (timeframe · len · factor · setups · stop · wick · tol · body · outside
· from · until · sq-off · /day · vwap · BE · lock · SL %). 41-53 are gone (routes 624 → 559) with their `BROKER_1_ST41-53_*`
flags (backup `scratch/Mine.env.bak-20261206-stb-bn`); 32-40 keep `BROKER_1_ST32-40_ACTIVE|LOTS`, no MODE, so paper — **a tab
switched to Live orders at Broker 1**. Old books `simple_trader_32-53_*.removed-20261206.json`. **The live Touch Break engine
now reads VWAP side, breakeven and lock** (`_touch_break(..., vwap_side=, breakeven_rr=, lock_to_rr=, sl_pct=)`): a side is
armed only when the touch candle closed on its side of the session VWAP; R = entry (level, or the close when confirmed) to the
touch candle's line; a closed candle after the entry candle reaching `breakeven_rr` R arms a stop at `entry ± min(lock, BE) × R`
from the next candle (`lock` event), watched like the touch stop (poll, each closed minute, the candle) — the tighter of the
two is the stop. Premium SL is the chassis's `ST<n>_SL_PCT`. The 🧲 rows / Combined / ⚖ Compare carry the same settings.
Not checked: each row re-run against its board's trades and ₹ (needs a restart to serve; use ⚖ vs Live rows).

**The 🧲 ST Touch Break group on /backtest (2026-11-05)** lists those eight rows (`MINE_LIVE_TABS` from
`pages._mine_live_tabs`, so a new `MINE_TABS` row appears by itself). Every option's value is `st_touch_break`, told apart
by `data-stb-row`, so the form, Find Best Params and the run are the one strategy's; picking one fills the form (still
editable) with NIFTY, premium 250, no premium stop, start date 2026-11-01. It is the strategy's only entry: the plain `ST Touch Break (SuperTrend wick + break)` option in the Mine group was removed on 2026-11-06 (form-level only; engine, routes and sweep stay, since the rows and the live algos use them), and a Saved Touch Break row's USE now lands here on its saved start date. **The top tab on /algo reads ST Touch
Break too, and both lists show the same serial, 1-8** (the row's place in `MINE_TABS`, so 1 = spec 8 … 8 = spec 15). That is
display only: flags, routes, files and page keys keep the spec number (`ST8_*`, `mine-nifty`). Bell and Telegram alerts carry the same title (`ST Touch Break · 1. NIFTY - Both - 3m`).
The api blueprint is at 274 rules (`tests/route_inventory.txt`; 289 since the Hull Suite live algo's 15 on 2026-11-26): `/algo/compare-today/<key>` (the Active Trade tab's ⚖ Compare, below) added one, the ATM Straddle live algo added six (above), the Bi-weekly Iron Condor backtest three, the Monthly RSI Breakout four, the Smart Wheel four and the Sunshine Straddle three (all four backtests removed 2026-11-27, 275 since); the Value screener three (below).

**ST Touch Break backtest — Score ranking, trend filter, exits in R (2026-12-05, the user: "high P&L and win rate, then
less max DD and worst trade")**. The Find Best Params boards (Both / BUY / SELL) rank on Hull Suite's Score =
(net ÷ max DD) × (win % ÷ 50) after costs (`score_of` in `st_bb_rsi_engine`, `rank_quality(by='score')`; the index sweep
charges `COST_PTS` 2.5 a trade), with Score and Worst trade (`worst_rs`) columns. New engine options, all off by default
(so the live algos and saved rows are unchanged — **the live Touch Break engine does not read them**): VWAP side + Min ADX on
the touch candle, and Target / Breakeven / Lock in R / ATR trail (R = entry to the touch candle's line). The sweep walks
`vwap_side`, `breakeven_rr` (0/1/1.5) and `lock_to_rr` (0/0.25/0.5). Option-priced 2020-26 on each board's leaders: SELL
5m 14/2 bounce, BE 1 R + lock 0.5 R → score 10.9 → 16.3, win 35 → 46 %, DD ₹17.8 k → ₹13.6 k, net ₹2.78 L → ₹2.40 L;
BUY 3m 14/3 through, VWAP side → score 9.2 → 10.6, DD ₹20 k → ₹12.4 k, net ₹1.94 L → ₹1.29 L. Not swept (lost on every
board): a target in R (2 R: net ₹1.77 L → ₹31 k on Both), ATR trail, ADX 20. Premium SL 30 % cuts the worst trade
−₹6.25 k → −₹5.15 k at the same net on Both (25 % → −₹4.3 k, but hurts BUY net) — the page's premium SL box, not swept.
**Worst trade inside a budget, in Find Best Params itself (that evening; the user: "worst trade −₹12 k, keep it below
5 k")**: `verify_on_option` prices each shortlisted row with the page's Stop-loss box and, if its worst trade (at the
page's lots) loses more than **Max loss / trade ₹** (`stbMaxLoss` → `max_loss`, default `MAX_LOSS` 5,000, 0 = off),
re-prices it at the loosest of `SL_TRIES` (30/25/20/15 %) that fits; the row carries `sl_pct` (column Prem SL %, added
to `swept`, so USE sets the box) and its book is priced with it. ★ Default keeps the page's own. Both board 2020-26
(cache-priced): every row's worst ≤ −₹4,698, all at 25 %. A trailing premium stop (TSL X/Y) on top lowered score and net in
all seven settings tried on 15 leading rows (25 % alone 8.46 → 6.5-8.1) and never the worst trade — not tried. A gap
past the stop still fills at the open. The 🧲 live rows and their Combined are unchanged (no premium stop, as /algo).

**SENSEX boards were not one backtest (2026-12-06, the user: "not proper backtest logic" on a SENSEX 2020 → 2026 board)**:
Breeze has no SENSEX option candles before mid-2024, so a 2020-26 run priced 0 of ~2,350 earlier trades and dropped them
silently. The index search and its "recent 30 %" ran on 2020-26 while every ₹ column covered only 2024-26 trades.
`cpr_option_service.OPTION_DATA_FROM` (`SENSEX` 2024-06-01) + `option_priced_from()`: priced on the option, the Touch Break run
AND its Find Best Params start there (the run's warning and the board's meta line say so, `option_from` / `asked_start`).
**Option-priced exit polish** (`POLISH_SL` 0/20/25/30/35 %, `POLISH_EXITS` VWAP side on/off, BE 1.5 → lock 0.5, BE 2 → lock 1,
BE 1 → lock 0.25): each shortlisted row then tries these on the OPTION and keeps the best Score that stays on the board's gate
(win %, 150 trades) with its worst trade inside Max loss / trade; a looser stop (worse worst trade) needs ≥ 5 % more Score
(`POLISH_WORSE_GAIN`). The index walk had judged VWAP / BE / lock on index points, and the stop was the loosest that fit
₹5 k. SENSEX 2024-06-01 → 2026-12-04, ≈500, 1 lot, cache-priced, board #1 before → after: Both 43.2 → 47.0 % win, ₹1.67 L →
₹1.57 L, DD ₹11.0 k → ₹10.6 k, worst −₹3,278 → −₹2,800; BUY 35.5 → 42.9 %, ₹61 k → ₹65 k, DD ₹10.1 k → ₹8.4 k, worst −₹4,065 →
−₹2,243; SELL 34.8 → 48.6 %, ₹1.49 L → ₹1.28 L, DD ₹8.8 k → ₹6.6 k, worst −₹3,336 → −₹2,802 (Score 4.3 → 6.7 / 11.8 → 18.8).
In-sample. The live Touch Break specs 19-31 (SENSEX) were picked on the old boards and are unchanged.
**Indicator filters tried and NOT kept (same day, the user: "check online or use any indicators")**: the usual SuperTrend
add-ons (TradingView scripts / broker blogs — rules of thumb, none with published results) on the touch candle, priced on the
option on the top 3 rows of each SENSEX board: EMA 50 / 200 side, RSI(14) side of 50, Choppiness(14) < 61.8 / 55, the 15m /
60m SuperTrend(10, 3) agreeing, the day-open side, ADX > 20 / 25. On 8 of 9 rows every one lowered Score and net (BUY #1:
EMA 50 → net −₹1 k; SELL #1 best was ADX 20, 18.8 → 13.3); the 9th (Both, VWAP off) rose with EMA 50 / RSI 50 (13.6 →
19.2, DD ₹11 k → ₹7 k) but fell to 134 trades and is VWAP side by another name, which the polish already tries. Code removed.

**⚖ vs Live rows (2026-12-05, the user: "compare the new Find Best Params rows with the existing ones … all data")**: a
button on the 🧩 Combined — Best Params popup (Touch Break, Hull Suite and 3 SuperTrend boards) that opens its own popup,
**⚖ Existing vs New**. `window.BtLiveRows(strategy, symbol)` → the group popup's `fetchRows` backtests that group's live rows
for the board's index on the board's dates (as live: no premium stop) and they are added to Best Params as one more board
(`liveBoard`, no 🔖), so ⚡ Optimize can search old and new together. Existing = all live rows or their ⚡ best set; New = the
rows ticked in Best Params, the new rows' ⚡ best set or the live + new ⚡ best set (`candidates` + `BtCombSearch` + `pickFrom`
under Win % / Pick / Max DD; a set needs ≥ 30 trades, or a quarter of the rows' trades when they have under 120 — a one-trade
row with no drawdown once read as "best" at ∞). Every Combined-report card plus worst day / month, positive days / months /
years and 💰 Capital needed, side by side with the change and ✓ better side; verdict on Score; both equity curves; Existing /
New / change by year and month. Checked headless on fake boards (`node`), not yet in the page.

**⚡ Optimize counts positive months (2026-12-07, the user: "find the best score that contains max month should be in
positive")**: `BtCombSearch` (every 🧩 Combined — Best Params popup) reads each combination's months — those with a trade,
positive when their net > 0, as the Month by month table — and keeps `up` / `mo` / `upPct` on it. The front is now
non-dominated on four aims (net, DD, win %, positive months); the beam keeps a quarter by each of score, net, win % and
positive months. Pick gained **Most months positive** (highest share, ties by Score) and **Balanced** averages all four
aims; the result table has a Months + column and a 🗓 most months + mark. Checked in `node`: every front row's count equals
a brute recount, none dominated. Not yet seen in the page.
**…and the group Combined popups' ⚡ Optimize lists the best 5 of each pick (same night, the user: "display best of 5 for all
option like Lowest DD, best score")**: the generic popup in `backtest_combined.js` (🧩 All groups, 🎓 Simple Trader, 🧲 / 🌀 / 🟢
group popups) dropped its greedy `BtCombinedOptimize` for `BtCombSearch` over every profitable strategy (on the P&L box's
basis) and a grid (`${P}Opt`, `paintOpt`) of the front's best 5 by 🎯 Balanced, ⭐ Score, 💰 Net, 🗓 Months + (🛡 Lowest DD / 🏹 Win % dropped 12-08),
with Rows (count, names on hover), Capital ₹ (`BtCombinedCapitalNeed` = 💰 panel's total) and Tick these; 🎯 Balanced #1 is
ticked. Candle Breakout's own Combined popup still uses `BtCombinedOptimize`. Checked headless in `node` on fake books.
**🏆 All-round (2026-12-08)** heads that grid and its #1 is ticked: sets with EVERY month positive (else the most), cut to
250 on the cheap aims, then ranked on seven equal aims by rank percentile — net ↑, capital ↓, max DD ↓, avg return a year ↑
(`BtYearReturn`), worst trade ↓, win % ↑, trades at/under the median (`pickAllRound`). Columns Worst trade and Avg return a year.
Column **Return a year · last 3 yrs** (both Optimize grids): net of trades entered in `BtLast3Years` (today − 3 yrs → today, inside From → To) ÷ those years ÷ the set's full Capital ₹.
The same figure is a card on every 💰 Capital needed panel beside Avg return a year (2026-12-10, `BtLast3YearsCard`; the stock panel has both too); both cards read the book's net after slippage, as Optimize's columns do. Same day: **Net ÷ DD · Score · Months + · Balance** cards too
(`BtBookScore`, `BtScoreCards`). Balance is relative to a search (`BtBalance`, the one scale both Optimize grids and the card use): "—" until ⚡ Optimize
has run on the popup's dates, P&L basis and slippage, clamped to 0-100 for a hand-ticked set; Candle Breakout's popup has no Balance card.
The same popups fold each strategy's data note (unpriced signals, last day not loaded) into one collapsed ⓘ line (2026-12-08); errors stay in view.
**Slippage ₹/trade** (2026-12-08): a box beside P&L on every Combined popup (group, All groups, Candle Breakout, Best Params; `BtSlip` / `BtSlipBox` / `BtSlipWire`, localStorage `bt_combined_slip_v1`, one figure for all, default 0) — taken off every trade's ₹ on either basis, so cards (a Slippage card), equity, DD, 💰 capital, ⚡ Optimize and the CSV read after it.

Tests: `tests/test_st_touch_break_live.py` (engine, paper thread, settings, that every candle the
backtest trades is armed live, and the same per row for 9-16).

## One broker set per /algo tab (2026-12-08 evening)

The user: "Keep single active and lot flag for the Algo group … Start all and Stop all … Add broker also its common for
the group". Every chassis tab left on /algo — **Simple Trader (168-175 since 2027-01-01, then 1-7), 🏆 All-round #1 (74-110), ⭐ Best score #1 (111-139)** —
is ONE broker set with one pair of flags, `sim.broker_key(spec)` = `SIMPLE` | `AR1` | `BS1` | `HR1`:

```
BROKER_<i>_SIMPLE_ACTIVE=true   BROKER_<i>_SIMPLE_LOTS=1      # every Simple Trader strategy trades at account i
BROKER_<i>_AR1_ACTIVE / _LOTS   BROKER_<i>_BS1_ACTIVE / _LOTS
```

Read in three places, all through that key: the thread (`Profile.bpfx` → `st_bb_rsi_algo.accounts` / `mode`), the order
dispatcher (`api._STBB_FLAGS['st<n>']`) and `service/strategy_brokers` (`assign` / `unassign` take spec numbers and write
their sets' flags; `overview` rows carry `set` / `set_title`; `replace` is a no-op). **`BROKER_<i>_ST<n>_*` is not read any
more** — the 162 such lines (no ACTIVE was true) were removed from `env/Mine.env` (backup `scratch/Mine.env.bak-20261208-group`),
so every tab starts PAPER. Page: the Simple Trader tab has ▶ Start all / ■ Stop all in the header and one Brokers block
("for all 7"), as the portfolio tabs; the 🚀 Deploy dialog says a broker is common to the whole tab (no Replace box).
Per-strategy settings (`ST<n>_*`) and Start/Stop flags (`ST<n>_ENABLED`, written all at once) are unchanged.

**Live / Paper toggle per tab (same night).** `ALGO_<SIMPLE|AR1|BS1>_SWITCH` = live | paper (unset = live), the Live / Paper
buttons in each chassis strategy header (`[data-agx-sw]`, drawn by `StratBrokers.setBar`), saved by `POST
/api/algo/strategy-brokers/mode {specs, mode}` (no new rule) → `strategy_brokers.set_switch`. `st_bb_rsi_algo.mode` = paper when
the switch is paper, else live when a usable broker is assigned. The brokers stay assigned on Paper; an open live leg is still
sold at its broker. Read at each entry, no restart. Tests: `test_strategy_brokers.py` (toggle section).

## Retired from /algo: Hull Suite, 3 SuperTrend, ALL Indicators, ST Touch Break (2026-12-08)

**ST Touch Break followed the same evening** ("Remove ST Touch Break also"): specs 8-15, 19-40, 69 → `RETIRED` too (−155 more
rules; api 561, inventory 651), books `*.removed-20261208b.json`. `MINE_TABS` / `mine_serial` still list them, because
/backtest's 🧲 group reads them (`pages._mine_live_tabs`); /algo passes `mine_tabs=[]`. 🚀 Deploy of a `{spec: n}` row whose
own tab was retired still finds its 🏆 / ⭐ copy (`resolve`'s `source`). /backtest no longer marks the 🧲 / 🌀 / 🟢 / 🎓 rows
⚡ LA. Only Simple Trader kept an own tab.


At the user's ask ("remove the Hull Suite, 3 SuperTrend, All Indicator and its all data. Remove only in the Algo route
not in the backtest") their own /algo top tabs are gone: specs **16-18, 67-68 (Hull), 54-66 (3 SuperTrend), 70-73 (ALL
Indicators)** are popped from `SPECS` into `simple_trader_live_engine.RETIRED` after the portfolio copies are built, so no
thread, no `/api/algo/simple-trader-<n>/*` routes (−110 rules, inventory 806), no tab, no ⚖ Compare / Brokers entry, and
`HULL_TABS` / `TST_TABS` / `SAI_TABS` are `[]` (the page JS guards stay). **The 🏆 / ⭐ portfolio copies of them are
unchanged** — `RETIRED` is their template; 🚀 Deploy still finds a {kind, tab} row's copy by tab name and reports the own
tab as missing. Books archived `simple_trader_<n>_*.removed-20261208.json`; the `BROKER_1_ST54-66_*` lines (all false)
removed from `env/Mine.env` (backup `scratch/Mine.env.bak-20261208-retire`). Backtests, the /backtest ★ groups and their
Combined popups are untouched. The three sections below describe them as they ran live; their engine tests still hold
live = backtest on `RETIRED` (an autouse fixture puts the specs back for those files). Do not reuse these spec numbers.
Tests: `test_simple_trader_live.py::test_hull_3_supertrend_and_all_indicators_are_off_algo_but_their_copies_stay`.

## Hull Suite live algo (/algo Hull Suite tab, 2026-11-26) — retired 2026-12-08, above

**/backtest marks what runs on /algo** (2026-11-26): `ON_ALGO` in `backtest.js` (plus every 🧲 / 🌀 ★ row) appends
`⚡ LA` (Live Algo) to the option and names the tab in its tooltip; the 🧲 and 🌀 groups get `⚡`. A new live algo whose
backtest has its own option must be added to `ON_ALGO` by hand.

The /backtest 🌀 Hull Suite ★ group's rows run live on NIFTY options — the **Hull Suite** top tab on /algo,
one sub-tab each, like ST Touch Break. **Paper by default; the live order path has never been exercised.** They are
**strategies 16-18 and 67-68 of the Simple Trader chassis** (`simple_trader_live_engine._hull`, kind `'hs'`, `HULL_TABS`; flags
`ST16-18_*` / `ST67-68_*`, `BROKER_N_ST<n>_ACTIVE|LOTS` (none set); routes `/api/algo/simple-trader-{16,17,18,67,68}/*`; files
`simple_trader_{16,17,18,67,68}_*.json`).

**Since 2026-12-05 they are the five rows the user ticked on the Hull Suite Find Best Params 🧩 Combined popup** (#11 #16 #21
#22 #23; NIFTY 2020-01-01 → 2026-12-05, ≈250, premium SL 25 %, 1 lot, net of brokerage — each re-run equal to the board's trades
and ₹ to the rupee). They replaced the 2026-11-26 rows #14 / #21 / #29 on 16-18, whose paper books were archived
`simple_trader_1{6,7,8}_*.removed-20261205.json`; the /backtest 🌀 ★ group's 14T / 21T / 29T exit re-tunes went with them.
The popup's chip label is the swept keys in order (timeframe, slow, medium, fast, pullback bars, wait, rr, slope, slow agrees,
near %, stop, buffer, max risk, BE, lock, trail, direction, from, until, sq-off, /day).

```
spec tab                       tf  med wait slope near  stop    buf BE    lock  until sq-off /day   board
16   NIFTY - Both - 5m - #11   5m  100  5   2    0.05  two_bar 15  0.75  0.25  12:30 15:15  3      656 · ₹2,97,136
17   NIFTY - Both - 5m - #16   5m  100  3   2    0.05  two_bar 15  1.5   0     12:30 14:30  2      629 · ₹3,29,364
18   NIFTY - Both - 15m - #21  15m 50   5   1    0.2   signal  10  1     0.5   14:30 14:30  2      575 · ₹3,11,601
67   NIFTY - Both - 15m - #22  15m 50   3   1    0.1   signal  10  1.5   0.5   13:30 14:30  2      429 · ₹2,94,848
68   NIFTY - Both - 15m - #23  15m 50   5   1    0.2   signal  10  1.5   0.5   13:30 14:30  2      456 · ₹2,91,913
all: slow 300, fast 20, pullback 12, slow agrees, no target, 4 × ATR trail, premium SL 25 %, both, from 09:45, ≈250
```

* **Lock, ATR trail and premium SL are live too (2026-12-05).** `hull_suite_live_engine` arms the breakeven stop at
  `fill + min(lock_to_rr, breakeven_rr) × risk` (`cost_px`, reason `Profit lock` / `Breakeven`) and, with `trail_atr`, moves it
  each read to `max(best price of the EARLIER reads since arming − trail_atr × ATR(14) of the signal candle, cost_px)` (reason
  `ATR trail`) — the backtest's `simulate`, read for read. The premium stop is the chassis's `ST<n>_SL_PCT` (25), and for the
  intrabar kinds (`_INTRA`) it is now measured **from the fill and walked from the minute after the entry minute**, as the
  backtest's `legs_at` measures it from the path-read entry (the other kinds keep the minute-before close). Its SL-M rests at
  the broker at that level when live. A trade entered on a closed minute is judged on that minute's own range at once (the
  backtest's entry-bar stop). Replayed on real Fyers NIFTY minutes 2026-10-01 → 12-04: every trade of all five rows enters
  and leaves at the backtest's minute for its reason (one busy day each set aside, below).
* **The rule is the backtest's** (`service/hull_suite_live_engine.py`): `HullSuiteEngine.signals()` on the closed
  candles arms a stop at the signal candle's high (low); entered the moment the index trades through it inside
  `max_wait` candles (poll 1-5 s, 1 s near a level), `invalidated` if the stop goes first, `missed` if the read is
  > 0.5 R past the level. Exits on the INDEX: stop, target (`rr` R from the fill), stop to cost at `breakeven_rr` R,
  15:15 — sold at market. Nothing rests at the broker (SL % 0).
* **Every closed 1-minute bar is read** while armed / open (`on_minute`, the very minutes the backtest walks), and the
  candle's last minute BEFORE the candle (`SimpleTraderAlgo._decide`); a candle is walked whole only when its minutes
  were not (`on_bar`, marks them read). A minute opening past an armed level fills at that open, as the backtest.
* **History**: HMA 300 on 15m is ~13 sessions of run-in — `warmup_days` of 1-minute bars, the days before today
  fetched once a day (`_hull_rows`). HMA is finite-window, so the lines are the backtest's exactly.
* **Replayed on Fyers 1-minute NIFTY** (poll at the level) the old rows matched 262/262 and 266/266; where they can part is
  a day two setups waited at once, where the backtest books them in signal order (hindsight) and live takes the one that
  breaks first.
* In ⚖ Compare (`live_vs_backtest.backtest_simple`'s `hs` branch: the live engine's construction + the 1-minute walk).

Tests: `tests/test_hull_suite_live.py` (live = backtest on synthetic minutes for each row and for lock + trail, each decision,
the paper thread end to end). Routes 614 → 624 (+10 for 67-68).

## 3 SuperTrend live algo (/algo 3 SuperTrend tab, 2026-12-02) — retired 2026-12-08

The seven rows ticked on the /backtest 3 SuperTrend Touch Find Best Params 🧩 Combined popup (SENSEX, 2020-01-01 →
2026-12-02, intraday, 1 lot) run live on SENSEX options — the **3 SuperTrend** top tab on /algo, one sub-tab each, and the
/backtest **🟢 3 SuperTrend ★** group (`TST_ROWS` in `backtest.js`, options value `triple_st` told apart by `data-tst-row`;
picking one sets 5 min, SENSEX, 2020-01-01, the row's boxes). **Paper by default; the live order path has never been
exercised.** They are **strategies 54-60 of the Simple Trader chassis** (`simple_trader_live_engine._triple_st`, kind
`'tst'`, `TST_TABS`; flags `ST54-60_*`; routes `/api/algo/simple-trader-{54…60}/*`; files `simple_trader_5{4…9}_*.json`,
`_60_`). `env/Mine.env` carries `BROKER_1_ST54-60_ACTIVE=true` / `_LOTS=1` (backup `scratch/Mine.env.bak-20261202-tst`), so
**a tab switched to Live orders at Broker 1 (zerodha) at once**.

```
       board row  dir   tol  wick colour conf break buffer target       (all 5-minute — every row re-run equal to the
54 #2   641 tr    both  0.1  0    match  1    1     0.02   none          board's trades and ₹; on 3 / 15 minutes they
55 #21  130       both  0    0    match  0    2     0.05   3 R           are nothing like it)
56 #24  156       both  0    40   any    0    2     0.05   3 R
57 #31   87       sell  0    0    match  0    2     0      none
58 #34   79       sell  0    0    match  0    1     0      none
59 #37   70       sell  0    0    match  0    2     0.05   3 R
60 #40   80       sell  0    0    match  0    1     0      3 R          ≈500 premium, entries < 15:00, square-off 15:15
```

* **The rule is the backtest's** (`service/triple_supertrend_live_engine.py`): `triple_supertrend_engine.signals()` and
  `_lines()` on the closed candles; a signal candle that has just closed ARMS its high × (1 + buffer) (low × (1 − b));
  entered the moment the index trades STRICTLY through it within `break_days` candles (poll 1-5 s, each closed minute,
  the candle as the net); a break candle opening past the level is a gap and skipped, one closing beyond the (10,4) line
  ends the wait. Exits: the entry candle closing beyond ANY line (`Invalid (same day)`), the target from the next candle
  (rr × (fill − the signal candle's (10,4) line), sold at market), a later close beyond the (10,4) line (`ST stop`),
  15:15. One at a time (`busy_until` = the exit candle). Nothing rests at the broker (SL % 0).
* **Replayed on real SENSEX minutes** (Fyers store, 14-day window as live reads) the trades are the backtest's; where they
  can part is a day two setups wait at once (backtest: signal order; live: the first to break) and a poll inside a break
  candle's first minute that the backtest would call a gap.
* In ⚖ Compare (`live_vs_backtest.backtest_simple`'s `tst` branch: `run_intraday` with the live settings).

* **NIFTY row, spec 61 (2026-12-03, paper, no broker flags)**: the NIFTY board's (2020-01-01 → 2026-12-03, ≈250) row #2 —
  `NIFTY - Both - 3m - #2`: both · tol 0.1 · wick 0 · match · confirm 0 · break 2 · buffer 0.02 · 3 R, **3-minute with VWAP
  side + ADX > 20** (re-run = its 1,855 trades; 2,980 with the filters off, so they are part of the row). The live engine
  now applies the backtest's `trend_filter` to the signal candle (spec `fixed['vwap_side'|'min_adx']`, env
  `ST<n>_VWAP_SIDE` / `ST<n>_MIN_ADX`; the SENSEX rows keep them off, as priced). The /algo tab has an index row like ST
  Touch Break's (SENSEX 1-7, NIFTY 1; `tst_serial`, per-index 🧩 Combined); /backtest's 🟢 group carries it as `n: 'N2'`
  (`symbol` / `timeframe` / filters per row, `tstSerial`). Routes 489 → 494.
* **BANKNIFTY rows, specs 62-66 (2026-12-04, paper; `BROKER_1_ST62-66_ACTIVE=true` / `_LOTS=1` since that night, backup `scratch/Mine.env.bak-20261204-tst-bn`, so a tab switched to Live orders at Broker 1 (zerodha) at once)**: the five rows ticked on the BANKNIFTY board's
  🧩 Combined popup (2020-01-01 → 2026-12-04, ≈500 monthly, lot 30, VWAP side + ADX > 20, **square-off 14:15** — the page's
  BANKNIFTY default), **all 3-minute**: `#12` both · tol 0.1 · wick 0 · match · confirm 2 · break 1 · 0.02 · 3 R; `#25` / `#26`
  / `#27` / `#29` SELL · tol 0.1 · wick 40/40/25/40 · any · confirm 2/1/1/2 · break 1 · 0.05 · 3/3/3/2 R. The popup hides
  timeframe, filters AND square-off: re-run, they gave 1,220 / 430 / 429 / 433 / 442 index trades vs the board's 1,214 / 425 /
  424 / 428 / 437 priced. **Re-run with `direction='sell'`, never the live spec's `'short'`** — the engine reads an unknown
  direction as both; that put #25-#29 on 5m at first (the Combined popup then read ~232 trades and ₹6.2 L vs the board's
  ₹17 L). `_triple_st(..., square_off=)` sets `exit_cutoff` and `entry_end = min(15:00, square_off)`, which the chassis
  (`_window`), the tab's rule line and ⚖ Compare already read; 54-61 keep 15:15. /algo index row SENSEX · NIFTY ·
  BANKNIFTY (1-5); /backtest 🟢 rows `n: 'B12' …` carry `square_off`, which `tstApplyRow` and the Combined popup's
  build now pass. Routes 614 rules (+25).

Tests: `tests/test_triple_supertrend_live.py` (live = backtest on synthetic minutes, each decision, the specs/flags, the
paper thread end to end).

## ALL Indicators live algo (/algo ALL Indicators tab, 2026-12-06) — retired 2026-12-08

The four intraday rows ticked on the /backtest ALL Indicators (`st_all_indicators`) Find Best Params board (NIFTY
2020-01-01 → 2026-12-06, ≈250 CE, premium SL 15 % + trail 15 / 10, 1 lot) are the /backtest **🎓 ALL Indicators ★** group
(`SAI_ROWS` in `backtest.js`, option value `st_all_indicators` told apart by `data-sai-row`; picking one fills the form). Each
was re-run offline (store minutes + option cache) equal to the board's trades and ₹ to the rupee. The chip label is
`timeframe / gates / then the swept numbers of the gates that are ON` / cpr_narrow / stop / from / until / per day /
square-off; lengths not swept are the page's (RSI 14, %R 14, CCI 20, EMA 200, cap 85).

```
spec tab                     tf  gates                          ST     BB     RSI %R   CCI CPR  stop   until  board
70   NIFTY - Buy - 1m - #1   1m  ST+RSI+BB+%R+CCI+PP+CPR        7/1.5  20/3   70  -30  0   0.2  close  13:00  206 · ₹82,655
71   NIFTY - Buy - 1m - #2   1m  ST+RSI+BB+%R+CCI+EMA+PP+CPR    7/1.5  20/3   70  -30  0   0.2  close  15:14  297 · ₹1,20,303
72   NIFTY - Buy - 3m - #1   3m  ST+BB+%R+PP+CPR                7/2    15/3   –   -40  –   0.2  touch  15:14  251 · ₹2,17,022
73   NIFTY - Buy - 3m - #3   3m  ST+BB+%R+PP+CPR                7/2    15/3   –   -40  –   0.2  close  15:14  248 · ₹2,08,043
from 09:15, 5 a day, square-off 15:14, long only
```

* **13 more 🎓 rows, backtest only (2026-12-07, the user ticked 15 rows on the re-built board: 1m #1-#5, 3m #1-#6, 5m #1,
  15m #1 #4 #5)**: 1m #1 / #2 are the live m1 / m2 already in the group, so `SAI_ROWS` gained 13 rows marked `backtestOnly`
  (no ⚡ LA, no /algo tab; the group's ⚡ is dropped while any row is backtest-only), each with its own `sl_pct` / `tsl_x` /
  `tsl_y` (the board's fitted stop: 1m 15 / 15-10, 3m and 5m 12 / 10-5, 15m #1 #4 10 / 10-5, 15m #5 15 / 10-5), which
  `saiApplyRow` and `saiDefs` (All groups popup) now send. Labels end `· SL <n>` where the same rule already sits in the
  group with another stop (3m #2 = t3's rule, 3m #5 = t1's). Board (trades · net ₹): 1m #3 296 · ₹1,20,179; #4 298 ·
  ₹1,19,446; #5 297 · ₹1,19,322; 3m #1 242 · ₹2,04,895; #2 248 · ₹2,07,517; #3 245 · ₹2,06,256; #4 239 · ₹2,03,634; #5 251 ·
  ₹1,88,301; #6 248 · ₹1,81,278; 5m #1 712 · ₹2,99,290; 15m #1 697 · ₹2,36,337; #4 580 · ₹2,02,124; #5 749 · ₹2,21,574 — each
  re-run offline (store minutes + option cache, priced as BACKTEST) equal to its board figure.
* **14 BANKNIFTY 🎓 rows, backtest only (2026-12-07 evening, the user ticked 1m #1-#5, 2m #1 #3, 3m #1-#5 + ★ Default, 15m #1
  on a BANKNIFTY board — 2020-01-01 → 2026-12-07, ≈500 monthly, lot 30)**: `SAI_ROWS` rows `b1-b5 d1 d3 e1-e5 es g1`, tabs
  `BANKNIFTY - Buy - <tf> - #n`, `backtestOnly`. Rows now carry `symbol` / `premium` / `lot` (default NIFTY / 250 / the
  symbol's lot), which `saiApplyRow` (sets the symbol, lot value, premium) and `saiDefs` (All groups popup) read. Each re-run
  offline on BANKNIFTY equal to its board's trades and ₹ (e.g. 2m #1 513 · ₹3,39,701; 3m ★ 585 · ₹2,67,449).
* **16 SENSEX 🎓 rows, backtest only (2026-12-07 night; 1m #1-#6, 2m #1 #3 #5, 3m #1 #3 #6 + ★ Default, 5m #1 #3 #5;
  ≈500, lot 20, 2020-01-01 → 2026-12-07)**: rows `s1-s6 w1 w3 w5 u1 u3 u6 us v1 v3 v5` (a row id must be unique — the live
  NIFTY rows hold `t1` / `t3`). ALL Indicators' Find Best Params does NOT move a SENSEX start to 2024-05-27 (only Touch
  Break's does), so the board ran 2020-26 with every pre-mid-2024 trade unpriced and dropped: 46-114 trades a row (★ 295).
  Each re-run offline equal to its board figure.
* **Live = specs 70-73 of the Simple Trader chassis**, kind `'st'` with `Spec.group = 'sai'` (`_all_ind` in
  `simple_trader_live_engine`, `SAI_TABS`, page keys `sai-<n>`, DOM `sa<n>`, flags `ST70-73_*`, routes
  `/api/algo/simple-trader-{70…73}/*` — +20 rules, files `simple_trader_7{0…3}_*.json`). **Paper; no broker flags; the live
  order path has never been exercised.** The engine is `StAllIndicatorsEngine` itself (`signals()` on the closed candles);
  the row's gates are `use_*` in `fixed`, its window rides `fixed['entry_end'|'exit_cutoff']`, which `engine_kwargs` now
  falls back to (the other kinds keep 15:14).
* **The touch stop (spec 72)** is ST Touch Break's machinery: the thread polls / reads each closed minute
  (`tb.on_price` / `tb.on_minute` on `t['stop_line']`, `s['stop_touch']`) from the candle after the entry candle, and
  `on_bar` also catches a candle whose low went through the previous line (the backtest's `k_touch`, which wins over a
  flip). After a touch stop the candle it happened in cannot re-enter (the backtest's `i ≥ exit_k + 1`). `sim.touch_stop(spec)`.
* **1 Hour / 1 Day (positional) REMOVED (2026-12-07, the user: "remove the timeframe positional like 1 hour and 1 day")**:
  the board's four carried rows (1h #1 #4 #6, 1d #1) ran live as paper specs 74-77 on their own carry thread for a few
  hours that day and were deleted with it (`sai_positional_algo.py`, `sai_positional_live_engine.py`, their tests, routes
  604 → 584). ALL Indicators is now intraday only: the BACKTEST route and Find Best Params answer 400 to `60minute` / `day`
  / `positional`; `simple_trader_optimise.TIMEFRAMES` is the five intraday frames; `StAllIndicatorsEngine` no longer forces a
  carried window; the Roll / Min sessions boxes and the 1 Hour / 1 Day options went from the form. Kept (other strategies
  use them): `StBbRsiEngine`'s `positional`, `attach_positional_legs`, the optimiser's positional floors and its
  `sbrOptPosBoard`. The paper books `simple_trader_7{4…7}_state.json` stay on disk, unread.
* **🧩 All groups popup** (2026-12-07): `backtest_combined.js`'s `saiDefs()` adds the rows as the `🎓 ALL Indicators ★`
  section (and to `BtAllGroupRows`, the Best Params popup's 🧩 + All groups), each POSTed to `/backtest/st-all-indicators`
  with what `saiApplyRow` + BACKTEST send (the row's gates and numbers, ≈250, SL 15 / TSL 15-10). Checked offline: each
  payload's engine = its live spec's, trade for trade (210 / 301 / 255 / 252 index trades 2020 → 2026-12-05). The group has
  no Combined popup of its own.
* Event blackout group `sai` (ALL Indicators) — `group_of` reads `Spec.group` before the kind.
* **Find Best Params board ≠ BACKTEST, fixed (2026-12-07, the user: 15m #1 "max DD 38,570 on the board, 40,135 in
  Backtest")**: `simple_trader_optimise.verify_on_option` never handed `attach_option_legs` the index's 1-minute bars, so
  every intrabar leg on the board was read mid-minute while BACKTEST read it on the minute's path — the same miss fixed on
  Touch Break's board the day before. It now passes `index_minutes` (the timeframe boards' `data['_minutes']`, the single
  board's route minutes), for EVERY Simple Trader-style board (ST EMA RSI CCI, ST RSI PP BB (+ fut), CPR SX, ALL
  Indicators …). Re-priced offline: 15m #1 old pricing = the board's ₹2,33,450 / DD ₹38,570 exactly, new = BACKTEST's
  ₹2,19,818 / ₹40,135 / 43.5 % exactly. Boards built before read kinder.
* **Premium stop fitted per row on the option (same day, the user: "reduce the max DD")**: each priced ALL Indicators row is
  re-priced at `POLISH_STOPS` (SL % / TSL X / Y = 10 / 10 / 5, 12 / 10 / 5, 15 / 10 / 5) and keeps the best net ÷ max DD (the
  board's rank) if it beats the page's SL / TSL by `POLISH_GAIN` 3 %; the row carries `sl_pct` / `tsl_x` / `tsl_y` (columns
  Prem SL % / TSL X % / TSL Y %, appended to `swept`), so USE sets the page's boxes and its book is priced with them. The ★
  page row is not polished. 15m #1: DD ₹40,135 → ₹25,623, net ₹2.20 L → ₹2.08 L (halves' DD ₹21.6 k / ₹40.1 k → ₹25.6 k /
  ₹20.5 k — the first half got worse); a 3m row ₹14.6 k → ₹12.1 k. In-sample. +~6 s per setting per row when the cache is
  warm. The 🎓 ★ rows and live specs 70-73 keep 15 % / 15-10.

Tests: `tests/test_all_indicators_live.py` (the four specs, live replay = the backtest's entries, the touch stop between
candles and at the close, no same-candle re-entry, settings / flags / labels, blackout group).

## Index Contributors page (/index-contributors, 🧮 Index in the nav, 2026-12-04)

stockmojo.in's Index Contributors, read-only, no broker order path: points per stock (positive / negative tables,
butterfly) and the points-over-the-day chart, for 25 indices. Modes Prev (vs previous close) · Intraday (vs today's
open) · 1m/3m/5m/15m/1h (rolling window); Live / Historical (date); Replay scrubs the day. The Advance Decline,
Index Weightage and Sector Rotation (RRG) tabs built the same day were removed that morning at the user's ask (with
the `/rrg` route). `service/index_contrib.py`, blueprint `app/routes/index_contrib_api.py` at
`/api/index-contrib/{indices,day/<key>}`, `templates/index_contrib.html`, `static/js/index_contrib.js`,
`static/css/index_contrib.css`. Routes 497 → 500 (+2 api, +1 page).

* **Laid out after stockmojo's page** (the user's screenshot of 2026-12-04 9:35): list | chart on top, positive | butterfly |
  negative below; Replay switch, "Last updated", a 20 s refresh ring; last-value tags on both axes, a crosshair with a date tag;
  the live x-axis runs to the next half hour after last minute + 10. Logos are letter discs (no third-party images).
* **Intraday = since the 09:15 candle's CLOSE**, as stockmojo (its lines start at 0 at 9:15; NIFTY +0.07 % at 25,617.25 on
  2026-12-04 = vs 25,598.25, Kite's 09:15 close). That day at 09:35 the page read +47.93 / −27.33 against stockmojo's +47.00 /
  −28.00 (index 25,617.25 both); the rest is fitted vs official weights.
* **Data = Zerodha Kite ONLY** (the first zerodha slot that passes `_kite_serves_history`). No Fyers / ICICI fallback, by
  the user's choice (2026-12-04): the live algos run on Fyers and fall back to ICICI quotes, so without Kite the page says
  "Log in to Zerodha" rather than borrow their budgets (a test holds it). Kite bars go to `minutes_kite/` / `daily_kite/` / `fits/kite_<KEY>.json`, never
  mixed with Fyers'. Tokens from Kite's own NSE dump once a day (`kite_nse_tokens.json`) — the app's instrument cache keys
  bare tradingsymbols across exchanges ('INFY' there is BSE's 128053508). Paced on the app's shared Kite limiter.
  **Kite's equity minutes end at 15:14** (indices run to 15:29), every day checked: the fit now uses only minutes ≥ 80 % of
  the stocks have a bar (Kite R² 0.85 → 0.986), but a settled Kite day's last 15 minutes carry each stock flat.
  Kite's index quote `ohlc.open` is the previous close, so no index open is used anywhere.
* **The server reads Kite, not the page** (2026-12-04 evening, the user's ask): four scheduler jobs —
  `index_contrib_prewarm` 09:05 / 09:12 (token dump, every constituent list, every index's fit), `index_contrib_collect`
  every 20 s 09:15-15:30 (one quote read of all 25 indices + every constituent, ~2 Kite requests; its "Running job" log
  lines are filtered out), `index_contrib_history` every 15 min (today's exact 1-minute bars, re-read if older than 10
  min) and `index_contrib_eod` 15:40 (`MinuteStore.settle`: Kite's bars + the collector's own 15:15-15:29 reads, to disk;
  the day is then never re-read as today). Bulk reads are spaced `GENTLE_SECS` (0.5 s) on top of the shared limiter,
  which Kite's orders also wait on. While the collector is fresh (`collector_fresh`, ≤ 45 s) a page request reads only
  memory and disk — its quotes, `today_ttl` = never; with it down the page reads Kite itself as before. The ⓘ panel says
  which (`collector` in the day payload).
* **The live poll splices the tail** where the answer starts and reloads on any mismatch; a missing price counts 0 points.
* **k is rescaled to the index's previous close only when every fitted stock has bars**; a stock still missing would
  otherwise push its weight onto the rest. A refused / empty read of today waits `RETRY_SECS` (60) before it is retried
  — the page polls every 5 s on the Fyers budget the algos share.
* **Weights are fitted, not downloaded** — NSE's weight API refuses scripts (and scraping it was refused here), the
  archive CSVs carry no weights. An index is Σ k·P, so `fit_multipliers` solves ΔI = Σ k ΔP by NNLS on the 4 settled
  sessions before the day (1-minute bars). NIFTY 26-29 Oct: R² 0.989; on 30 Oct (out of sample) Σ points +87.8 vs the
  index's +88.6. A stock no longer in the index fits ≈ 0. The page prints R² and "index ±x" beside Σ points — the gap is
  the fit's error, not hidden. k is rescaled so Σ k·prev close = the index's prev close.
* **SENSEX** has no NSE list: candidates = NIFTY 50 ∪ `SENSEX_EXTRA`, unlisted ones under 0.1 % weight pruned.
* Constituents: NSE archive CSVs (`INDICES` table; MIDCAP = Midcap Select, `ind_niftymidcapselect_list`), cached 24 h
  in `data/index_contrib/constituents.json`. Index symbols are Fyers' (`NSE:NIFTYCAPITALMKT-INDEX` …).
* One minute-range request per symbol; settled days cached forever in `data/index_contrib/minutes_kite/<date>.pkl`; today
  re-read every 15 min per symbol, the minutes between from batched quotes (one Kite quote request per 20 s refresh).
  **An empty answer is never cached**, and a failed read of today waits 60 s. First open of an index ≈ 50 requests, then
  the fit's 4 sessions ≈ 50 more, paced at the app's shared 3 req/s Kite limiter.
* Before 09:15, weekends, and a session with no NIFTY bar by 09:30 show the last session (`session_for`).

Tests: `tests/test_index_contrib.py` (fake provider building an index as Σ k·P: fit recovery, points add up, tail,
cache, pre-market fallback).

## Value screener (/scanners Value tab, 2026-11-19)

`service/value_screen.py`, routes `/api/scanners/value{,/refresh,/status/<id>}`, JS `static/js/value_screen.js`,
tab markup in `templates/cpr_filter.html`. **A snapshot, not a strategy**: the sources serve only today's fundamentals,
so it cannot be backtested. No broker call — safe in market hours.

* **Source = Screener.in first, Yahoo fallback** (since the evening of 2026-11-19; `service/screener_in.py`, one company
  page per stock, consolidated else standalone, paced 1.1 s across threads, robots.txt allows `/company/`). Yahoo's
  `Ticker.info` is the REPORTED TTM, one-offs included — Crompton's ₹700 Cr write-off read as a loss (no P/E), Dalmia P/E
  59.8 vs 29.9 — and left ~35 of NIFTY 500 without ROE / growth. Screener's P/E is on profit before exceptional items (EPS
  = price ÷ P/E), peers are NSE's basic industry ("Private Sector Bank", "NBFC"), own P/E comes from its 12 years of
  split-adjusted EPS (`eps_steps`: annual from FY end + 60 d, quarterly trailing-four from quarter end + 45 d; a year more
  than 5× the recent level — a pre-merger shell, Dalmia FY17 8,800 — is dropped), EV/EBITDA = (mcap + borrowings) ÷ TTM
  operating profit (no cash line, so cash-rich names read slightly dear), growth = 3-year compounded profit growth.
  Each row carries `source`. `start_refresh` resolves `fetch_one` at call time (a bound default once let a route test reach Yahoo).

* **GET never fetches**; it scores the `value_fundamentals` cache (`oi_data.db`, 24 h). **💎 Fetch** (POST /refresh) runs one
  background task at a time over the stale part (shift-click = all); F&O ≈ 220 stocks × ~3 Yahoo calls, a few minutes cold.
* **Score** = mean percentile (100 = cheapest of the stocks shown) of up to six readings, needing 3: P/E vs peers, P/E vs its
  own ~4-yr median, EV/EBITDA vs peers, FCF yield, PEG; financials (Yahoo sector "Financial Services") take P/B vs peers instead
  of EV/EBITDA and FCF. **Peers = the Yahoo industry when it has 3 stocks, else the sector** — the sector alone put PSU banks
  (P/E ~6) against insurers (40+) and every bank read as deep value.
* **Quality gates** (page boxes ROE / D/E; cash ≥ 0.8 × profit; earnings growth > 0) are shown per row, pass = every gate it
  has data for and at least two. Financials skip D/E and cash conversion.
* **Own P/E** = median of daily close (`data/stocks/*.pkl`, split-adjusted; the files mix 00:00/05:30 stamps, deduped) over the
  TTM EPS in force (`watchlist_service._eps_steps`, which drops a series that disagrees with today's EPS); needs a year of days.
* **Yahoo units** (fallback only): `debtToEquity` is %, `dividendYield` already %. **INFY / HCLTECH file in USD** while quoted in INR, so Yahoo's
  EV/EBITDA (916) and FCF ÷ market cap are nonsense: dropped when `financialCurrency != currency`.
* **Fair value = EPS × the lower of peer P/E and own P/E**; **Buy below** = fair × (1 − Margin box, default 20 %, `mos`); green
  when the price is at/under it (`in_buy_zone`, the "Buy zone only" box). Price is Yahoo's as of the fetch, not live.
* **Ranking** (`rate`, 2026-11-19 evening): Very Best = score ≥ 70 + passes quality + price ≤ Buy below + 4+ readings;
  Good = score ≥ 60 + quality + price ≤ fair; Expensive = score < 30 or 20 %+ over fair; Avoid = loss-maker or 2+ failed
  gates; Not rated = < 3 readings; else Fair. Upside > 150 % is capped at Fair (one-off profit / bad data). `rank` = tier,
  then score; `rating_why` lists why it is not a tier higher. The 🔍 box filters symbol or company name client-side. The ₹ Price below box (`valueMaxPrice`) keeps rows whose price is under it (empty = any).
* **Strength** (2026-11-19 night, at the user's ask — "strong fundamentals with YoY and growth" instead of a 200-day
  average): `strength()` = six pass/fail checks from Screener's page (`screener_in.growth_record`): sales and profit 3-yr
  CAGR ≥ 10 %, 3-yr ROE ≥ 15 %, latest quarter sales and profit up on the same quarter a year before (`yoy`), and no loss
  in 5 fiscal years with profit up in 3 of the last 5. Strong = ≤ 1 fail and ≥ 4 pass; Weak = under half; needs 4 readable
  (a Yahoo row has only the two quarter readings, so it is never Strong). **Very Best needs Strong; Weak caps at Fair.**
  Why: on the first full fetch 32 of the 36 Very Best stocks were under their 200-day average (median −22 % on the year) —
  cheap because shrinking. Columns Strength / Sales 3y / Qtr sales / Qtr profit / ROE 3y / 1y return (`_returns`, from the
  daily file, 3-yr CAGR on hover); the "Strong only" box. No forecasts: free sources have none, so "future growth" is the
  latest quarters, not an estimate. A consolidated page with blank top ratios (BANDHANBNK) now falls back to standalone
  rather than to Yahoo. The grid is `max(400px, 100vh − 230px)` tall.
* Graham number / margin of safety are shown, not scored (22.5 = P/E 15 × P/B 1.5, far under Indian multiples).

* **Universes: F&O · NIFTY 500 · All NSE** (All NSE is the page default) (`all` = `stock_list_store.EQUITY_LIST_FILE`, 2,657). Fundamentals cached **7 days** (`CACHE_TTL`);
  `screen` re-prices every row from the local daily file (`latest_close`, memoised on mtime → `reprice`: P/E, P/B, mcap,
  EV/EBITDA, yield follow the close; a close older than the fetch is ignored). All cold ≈ 2 h at Screener's pace.
Tests: `tests/test_value_screen.py` (pure scorer, scratch sqlite, fake fetcher, routes on the bare route app),
`tests/test_screener_in.py` (a synthetic page laid out like Screener's).

## 3 SuperTrend scanner (/scanners 🟢 tab, 2026-11-30)

The Narrow CPR and W CPR Open tabs were removed from /scanners the same day (markup only: their
routes, scanner modules and the null-guarded JS stay, and the Weekly CPR Breakout backtest shares
W CPR Open's rule). `filters/triple_supertrend_scanner.py`, route `/api/cpr-filter/triple-supertrend`,
JS at the end of `static/js/cpr_filter.js`. F&O futures stocks + indices on **daily** candles against
SuperTrend (10,3) (10,3.5) (10,4) — the app's one `st_bb_rsi_engine.supertrend`, ~300 days of history.

* **Touch**: all three green, the day's low reaches a line (± the Touch tolerance), close above all
  three; Down mirrors it on red lines. The line is the bar's OWN value, as the chart plots it.
* **Break** (its own grid under the touches since 2026-11-30 — the page asks the cached scan for both): EACH of the three turned that colour within the last 1/2/3/5 sessions (1 = the selected day) — the oldest turn counts, not the one that completed the set (ENRIN 11-30: 10,3 / 10,3.5 turned 11 / 10 sessions earlier, so not a break)
  and still are. (`mode=both`, touch AND break, is still on the route but not on the page.)
* Fyers, a background job per date like W CPR Open's; today's bar is built from 30-minute bars when the
  daily series lacks it, so a market-hours scan reads the day so far (cached 5 min). Mode / side / days /
  tolerance re-filter the cached readings without re-reading Fyers.

Tests: `tests/test_triple_supertrend_scanner.py`.

## 3 SuperTrend Touch backtest (/backtest default 2026-11-30 → 12-09)

`Backtest/triple_supertrend_engine.py`, routes `/api/backtest/triple-supertrend{,/status/<id>}`, option
`triple_st` (⛏️ Mine group; the two `selected` options in `templates/backtest.html` are now Mine +
it, replacing 🧪 Testing → Hilega Milega), params row `#tripleStParamsRow` (`tst*` ids), JS `runTripleSt`,
results through Weekly CPR Breakout's multi-symbol ₹ view (`isWcb` includes it). Daily bars from WCB's
Fyers disk store (`fyers__<SYM>`); ALL STOCKS = F&O stocks (NIFTYNXT50 excluded: no Fyers `-EQ`) + NIFTY /
BANKNIFTY / FINNIFTY / MIDCPNIFTY.

* **Signal = the scanner's touch**, through `triple_supertrend_scanner.touch` / `rejection_wick_pct` (never a
  copy), so a test holds every signal equal to the scanner's reading that day.
* **The candle is a rejection**: line-side wick ≥ 25 % of the range (`DEFAULT_WICK`, the scanner's Wick box and
  the backtest's). From the user's eight LUPIN samples (2019-08-23, 2022-12-20, 2023-12-21, 2024-09-23,
  2025-02-07, 2025-04-24, 2025-08-14, 2026-04-02): wicks 28-86 %, colour and close position vary. Touch
  tolerance defaults to 0.1 % because 2024-09-23's low stopped 0.05 short. `tests/fixtures/lupin_daily_fyers.csv`
  holds those bars; all eight are signals.
* Entry next open (skipped if it opens beyond the (10,4) line) or signal close; exit on a daily CLOSE beyond the
  (10,4) line (trails), or the R:R target filled at the level / gap open; one position per symbol.
* **First run (2018-01-01 → 2026-11-30, 216 symbols, 1 lot, ₹300 a trade, 70 s cold-ish)**: trail exit 3,770
  trades, 27.7 % win, PF 1.18, +₹1.28 Cr, avg +2.8 % a trade — but 2020 (+14 %) and 2023 (+11.7 %) carry it and
  five of nine years are negative; BUY avg +7.1 %, SELL −1.8 %. 1:2 target: PF 1.03, +0.37 %.

* **⚡ Find Best Params** (`/api/backtest/triple-supertrend/optimise`, polled on the backtest's status route;
  `sweep_symbol` / `score_combos`, panel `#tripleStOptimisePanel`, JS `runTstOptimise`): direction × touch tol
  (0/0.1/0.25/0.5) × min wick (0/25/40/60) × entry × target (trail, 1/1.5/2/3) = 480 combos, ≥ 30 trades,
  ranked by net ₹. Lines once per symbol, candidates once at the loosest touch, each (signal, entry, target)
  trade once, then the backtest's own `_walk` per combo — a test holds all 480 equal to `run_symbol` on LUPIN.
  ~11 s for 215 symbols 2018-26 warm. First board: **Buy only + trail** tops every ranking (best net: wick any,
  signal close, ₹3.02 Cr, PF 1.78; best net ÷ DD: wick ≥ 40 %, PF 1.88) vs the page default (Buy & Sell)
  ₹1.28 Cr, PF 1.18 — the SELL side loses. In-sample; not yet checked out of sample.
* **₹ sizing (default since the evening of 2026-11-30)**: Investment / Trade box (`tstCapital`, `capital`,
  default 10,000) — ⌊capital ÷ entry⌋ shares, NSE delivery charges (`delivery_charges`, ~₹37 a ₹10k round trip),
  a share dearer than the capital is not traded (`unaffordable`; 164 of the default's trades 2018-26). 0 = the
  old F&O-lot sizing at ₹300. Backtest and sweep both go through `size_trade`. A SELL is booked as a short,
  which cash delivery cannot hold overnight. Page default at ₹10k: 3,606 trades, PF 1.60, +₹9.0 L, DD ₹91 k —
  summed over every stock, so many ₹10k positions are open at once.
* **Entry = break of the signal candle (default since the evening of 2026-11-30)**: a later session within
  `break_days` (1, the next one) trades above the signal high (BUY) / below its low (SELL); filled at that level, or
  the open on a gap; a close beyond the (10,4) line first = no trade. Why: COCHINSHIP 2026-11-20 (red candle on the
  green line) was bought at its close and stopped the next day, which never broke its high. All 8 LUPIN samples
  broke the next session. Next open / signal close stay as choices. **Candle Colour** `match` (green BUY / red SELL,
  default `any`): 3 of the 8 samples fail it. Sweep is now 2,400 combos (colour × 5 entries), ~30 s. At ₹10k the
  new default reads 2,285 trades, PF 1.61, +₹6.4 L (old next-open default 3,606, PF 1.60, +₹9.0 L); Buy-only rows
  still lead, and the board's top net row is a signal-close entry, not a break.
* **Touch → signal candle → break (the night of 2026-11-30, from the user's RELIANCE charts)**: the touch (any
  shape) arms it; the signal candle is the touch candle if strong the trade's way (closes red SELL / green BUY, or
  line-side wick ≥ Min Wick), else the next such candle within `confirm_days` (default 1) still closing beyond all
  three; the break is of that candle. RELIANCE 2026-03-09 (strong green into the red line) → 03-10 signal → 03-11
  SELL under 1,400.6; 07-20 → 07-21 under 1,314.9. `overlap` (default on): every signal trades, even inside an open
  trade (07-20 fell inside a SELL held 06-23 → 11-02) — it stacks positions (RELIANCE: five March SELLs stopped
  together 05-04). Fixture `tests/fixtures/reliance_daily_fyers.csv`. Sweep 5,760 combos (confirm × overlap added;
  wick 0 + any colour skips confirm > 0, same trades), ~2.5 min for 215 symbols; the board keeps the best 300 by
  net + 150 by net ÷ DD. At ₹10k, 2018-26: default (Buy & Sell) 4,785 trades, PF 1.70, +₹15.5 L, DD ₹1.41 L;
  Buy only 2,632, PF 3.06, +₹21.8 L, DD ₹81 k; one-at-a-time Buy & Sell 2,736, PF 1.59, +₹7.5 L.
* **Entry only at the break level (later that night)**: the page's one entry is the break, filled AT the signal
  candle's high/low; a session opening past it is skipped (`gap='skip'`, default) or filled at the open
  (`gap='open'`, the previous behaviour). Next open / signal close left the form and the sweep (still in the engine).
  At ₹10k, 2018-26: Buy & Sell 3,801 trades, PF 1.54, +₹9.5 L (at open: 4,785, PF 1.70, +₹15.5 L); Buy only 1,952,
  PF 2.86, +₹14.6 L, DD ₹55 k (at open: 2,632, PF 3.06, +₹21.8 L) — the gap fills were a quarter of the trades and
  profitable on balance.
* **One trade per stock at a time is the rule (later still that night, the user's ask)**: `overlap=False` is the
  default; the Positions box and the sweep's overlap dimension are gone (sweep 2,880 combos). At ₹10k, 2018-26:
  Buy & Sell 2,345 trades, PF 1.58, +₹6.3 L, DD ₹65 k; Buy only 1,226, PF 2.79, +₹9.0 L, DD ₹47 k.
* **Breakout buffer + same-day invalid (later that night)**: the break must clear the signal high/low by
  `buffer_pct` (default 0.5 %, a box, swept 0/0.25/0.5/1) and fills at that buffered level; an entry day that closes
  beyond ANY of the three lines (or one turns colour) is closed at that close, `Invalid (same day)` (closed, not
  dropped — dropping it would use the close before it happened). CDSL 2026-09-15 (cleared 1,360 by 0.1 %, closed
  1,311, two lines red) was held to 09-28; ICICIGI 10-28 / 11-02 cleared by 0.26 %. Fixture
  `tests/fixtures/cdsl_daily_fyers.csv`. Gap fills at the open left the sweep (5,760 combos). At ₹10k 2018-26,
  default: Buy & Sell 2,085 trades, PF 1.60, +₹6.0 L, DD ₹79 k (102 same-day invalids); Buy only 1,130, PF 2.83,
  +₹8.6 L, DD ₹56 k. Buffer 0 → 0.5 % kept net, raised win rate, cut invalids 173 → 102.
* **Touch tolerance capped at 0.1 % (`MAX_TOL`, scanner + backtest + sweep)**: the Find Best Params top rows used
  0.5 %, under which HDFCBANK 2025-11-07 (low 974.75, 4.25 above the 970.5 line) read as a touch and entered 11-10.
  The route clamps `tol_pct` to 0.1; the sweep tries 0 / 0.05 / 0.1; the scanner's dropdown is exact / 0.05 / 0.1.
  Fixture `tests/fixtures/hdfcbank_daily_fyers.csv`.
* **🧩 New Combined on the 3 SuperTrend board (the same night)**: `wireSbrCombined` reads `#tstOptGrid._board`
  (slot `tripleStOptimisePanel` / `tstOptTitle`; the button follows either panel). The leading rows (`_TST_BOOK_NET`
  20 by net + `_TST_BOOK_NET_DD` 10 by net ÷ DD) carry `book`: the route re-walks just those keys with
  `trades_for` from the bars it kept, each entry `[entry, exit, side, None, ep, xp, qty, reason, gross, net, symbol]`
  (field 10 = the stock; the popup reads it), so the popup's trade list, P&L by stock and ⚡ Optimize work; 💰 capital
  uses `cost_mult` 1 (shares) and its own panel (`stockCapitalHtml`): positions open at the peak (`peakN`), most open
  at once, each ≤ the ₹ per trade — the option panel's "1 position open" counted ROWS. Row #1 of the 2018-26 board
  held 83 stocks at once on 2021-01-21 (₹8.03 L at ≤ ₹10k each). Saved-row USE has a `triple_st` branch. Chip labels:
  `TST_COMB_LABEL`.
* **Max Open Positions (`max_open`, default 20, 0 = none; the same night)**: across all stocks, trades in entry order
  (same-day ties by symbol name) and a new one is skipped while `max_open` are open (an exit holds its slot through
  that day's close). Per-stock trades are decided first, so a skipped trade does not free its stock early.
  `cap_mask` / `apply_cap`; `ComboRows` carries exit keys + symbol ids so the sweep scores under the page's cap and
  books are capped the same way. At ₹10k 2018-26 (peak money in stocks ≈ cap × ₹10k): Buy & Sell cap 20 = 964
  trades, PF 1.17, +₹0.8 L (uncapped 2,085, PF 1.60, +₹6.0 L, peak ₹7.5 L); Buy only cap 20 = 699, PF 2.46, +₹4.6 L,
  DD ₹45 k; cap 30 = +₹6.2 L; cap 50 = +₹7.9 L; uncapped +₹8.6 L at ₹7.2 L peak.
* **Intraday 3 / 5 / 15 min (the night of 2026-11-30; Timeframe box `tstTimeframe`, default 5 min, NIFTY)**:
  `run_intraday` — the same touch → signal candle → break on the index's 09:15-anchored candles (`_sbr_load_bars`,
  the 1-minute store), the break filled AT the level at the 1-minute bar that crossed it (`intrabar_entry`), out on a
  candle close beyond the (10,4) line, the entry candle closing beyond any line, the target (from the next candle),
  or 15:15; no break from 15:00; one trade at a time; Confirm / Break count CANDLES. Route `_tst_intraday` prices
  the CE (BUY) / PE (SELL) nearest `_tst_premium` — NIFTY ≈₹250, BANKNIFTY / SENSEX ≈₹500, every other index
  and F&O stock the ATM strike (premium None; intraday accepts a stock, `_tst_intraday_symbol_ok`) — with
  `attach_option_legs` (5m 2025-26, 1 lot: NIFTY 452 trades PF 1.35 +₹2.39 L; BANKNIFTY monthly, lot 30, 414 PF 1.01
  +₹0.06 L; SENSEX lot 20, 458 PF 1.31 +₹1.83 L; median entry premiums 251 / 505 / 502) (ICICI cache first; no session → index points),
  ₹ = premium pts × lots × lot − `brokerage_for(lots)`. Intraday defaults Buy & Sell + buffer 0.05 % (0.5 % ≈ 130
  NIFTY points: a whole year had no trade); the form flips them (and hides ₹ per trade / Max Open / grow) by
  timeframe. **Find Best Params on intraday (same night)**: `sweep_intraday` (5,760 combos: the daily grid with
  buffers 0 / 0.02 / 0.05 / 0.1 % and break 1-2 candles; `_IntradayPrep` / `_sim_intraday` / `_walk_intraday`,
  which `run_intraday` also uses, so a test holds sweep = direct run) returns ONE trade table + per-combo id arrays;
  `_tst_intraday_optimise` prices each unique trade once (5m 2025-26: ~33k; 3m: ~61k) in 3,000-leg calls
  (`MAX_OPTION_LEGS`), cache first (~17 s per 3,000), then ICICI for the rest outside 09:00-15:45 (in market hours
  they are left out and the board says so), scores with `score_arrays`, books on the top rows. "Recent" = last year.
  **The timeframe is swept too**: an intraday Find Best Params runs 3m, 5m and 15m in turn (each its own sweep +
  pricing, freed before the next), tags every row `timeframe`, merges into one board (best 300 by net + 150 by
  net ÷ DD), keeps books for the merged leaders; Use sets the Timeframe box (`applyTstTimeframe(false)` keeps the
  dates) then the row's settings. 2025-01-01 → 2026-11-30, 1 lot: 3m 701 trades 41.9 % PF 1.18
  +₹1.71 L DD ₹65 k; **5m 452, 46.2 %, PF 1.35, +₹2.39 L, DD ₹39 k**; 15m 159, 49.1 %, PF 1.06, +₹0.19 L. In index
  points 2024-26 both sides earn (unlike daily stocks).
* **Positions grow with profit (default on; Max Open Positions now 10; the night of 2026-11-30)**: `cap_mask(nets=,
  unit=)` — the account starts at max_open × ₹ per trade (₹1,00,000) and before each entry the slots are ⌊(start +
  net ₹ of trades already exited) ÷ ₹ per trade⌋; each position stays ₹10k. Box `tstCompound`, route `compound`
  (`_tst_unit`), sweep / books / backtest all through the same `cap_mask`. Summary: start/end equity, fewest/most/
  end slots. 2018-26 default: 800 trades, 35.9 % win, PF 2.37, +₹4.55 L, DD ₹47 k; ₹1.00 L → ₹5.55 L, slots 10 → 55
  (fewest 7) — ~21 %/yr. Fixed 10: 404 trades, +₹3.03 L; fixed 20: 730, +₹5.01 L (but ₹2 L from the start).
* **Defaults Buy only + break within 2 days (the night of 2026-11-30, "increase win % and net")**: researched on
  2018-22 and kept only what also held on 2023-26 (Buy, ₹10k, cap 20). Break 2d raised win % and net in both halves;
  SELL lost in both (PF 0.56 / 0.38). Default now: 730 trades, 35.6 % win, PF 2.58, +₹5.01 L, DD ₹46 k (was Buy & Sell
  next-day: 964, 28.6 %, +₹0.83 L). Tried and NOT kept: NIFTY-green / 200-DMA / RS / RSI / volume / ATR filters (win %
  up to ~42 % but net down, fewer trades), tighter trail on (10,3) or (10,3.5) (worse in both halves), ranking the
  capped slots by strength (helped alone, not combined), confirm 2 / colour match (no gain). 1 % buffer: win % up
  both halves, net mixed — left as a box. Engine function defaults stay Buy & Sell (tests rely on them); the page
  and route use `DEFAULT_DIRECTION`.
* **Intraday trend filters (2026-12-03, the user's "reduce the drawdown")**: VWAP Side (`tstVwap`, `vwap_side`) and Min ADX
  (`tstMinAdx`, `min_adx`, default 20) — `trend_filter` drops a signal candle on the wrong side of the session VWAP or
  with ADX(14) ≤ the box. Page and route default ON for intraday; engine functions default OFF (tests rely on them);
  the SENSEX ★ rows set them off (priced without; the NIFTY ★ row, spec 61, carries them live). Not swept: Find Best Params runs under the page's
  filters and tags each row (`vwap_side`/`min_adx`); USE sets the boxes from the row, a row without them → off.
  **VWAP is equal-weight** (session average typical price): the NIFTY store's volume is 0 through 2024 and partly
  filled from 2025. Why: on the NIFTY 3m board's top row (2020-01-01 → 2026-12-03, cache-priced ≈₹250 options)
  every rupee came from trades held to 15:15 while 1,903 ST-stop exits lost ₹22 L, and the whole ₹1.19 L DD was
  Mar–Nov 2022. Filters on: 2,876 → 1,794 trades, win 39.7 → 42.9 %, PF 1.20 → 1.38, net ₹6.96 L → ₹7.50 L, DD
  ₹1.19 L → ₹40 k, every year positive (2022 −₹10.6 k → +₹41 k); both halves (2020 – Jun 2023 / after) improve;
  ADX 18 / 20 / 22 read alike. Index-point proxy: DD falls on NIFTY 5m and SENSEX 5m (₹2.13 L → ₹36 k) too, but 15m
  and BANKNIFTY stay unprofitable. Tried, not kept: ADX 25, day-open side, prior close, daily ST / EMA20, 15m / 60m
  3-ST agreement, stop after 1-2 losses a day.
* **Square-off box (2026-12-04, the user's "increase win % and net, then decrease Max DD" on the BANKNIFTY 3m board)**:
  `tstSquareOff` / `square_off` (14:00 … 15:15, `SQUARE_OFF_CHOICES`), entries stop there too (`entry_end = min(15:00,
  square_off)`), exit reason `Square-off <time>`; run, sweep and books all take it (`_tst_trend_filters`), board rows carry
  it, USE sets it. **Picking BANKNIFTY sets 14:15** (`applyTstSquareOffForSymbol`), every other symbol and the ★ rows 15:15;
  the live algos keep 15:15. BANKNIFTY 3m board row #1 (2020-01-01 → 2026-12-04, cache-priced ≈500, 1 lot, VWAP + ADX 20):
  15:15 = 1,695 trades, 38.3 % win, ₹3.93 L, DD ₹64.8 k → 14:15 = 1,487, 42.9 %, ₹4.41 L, DD ₹40.7 k, both halves up, every
  year positive; 14:00-14:30 read alike, rows #5 / #11 the same (#5: DD ₹48 k → ₹34 k). The money lost was trades held into
  the last hour: ST stops lost ₹10.3 L, 15:15 exits made ₹14.5 L. NIFTY 3m spec 61 (₹7.28 L → ₹5.56 L) and SENSEX 5m lose
  net at 14:15, so not for them. Tried on BANKNIFTY and NOT kept: ADX 25/30, ADX rising, time windows, risk / range vs ATR,
  day-open / prev-close side, 15m 3-ST agreement, VWAP distance, R:R 1-4, (10,3)/(10,3.5) trail, breakeven, a loser time
  stop, a daily loss stop — none raised win %, net and cut DD together; with 14:15 nothing stacked further.
* **Sweep memory**: per-combo trades are `ComboRows` (typed `array` buffers) scored by `score_arrays` (numpy, equal to
  `summarize_trades` — a test holds it), and the route POPS each future from its dict — holding them kept every
  stock's ~5 MB sweep alive: 1.58 GB peak in-process → 632 MB (app baseline 230 MB). ~100 s for 215 symbols.

Tests: `tests/test_triple_supertrend_engine.py`.

## 🔎 All Best Params popup on /backtest (2026-12-08)

The user: "list the backtest group with checkbox … hit the Find Best Params logic for all the groups … NIFTY, BANK NIFTY and
Sensex … run backtest for all the rows … keep optimize". A header button beside 🧩 All groups (`static/js/backtest_all_bestparams.js`,
no new route). Tick groups (🧲 ST Touch Break, 🌀 Hull Suite, 🟢 3 SuperTrend, 🎓 ALL Indicators — all on) and indices (all on),
⚡ Find Best Params runs each (group, index) sweep **one after another** through the page's own optimise routes, the payload read off
that strategy's boxes with the index's premium (≈250 / ≈500) and lot (65 / 30 / 20), 3 SuperTrend BANKNIFTY at 14:15. Each board's
best N rows (Rows / board 3 · 5 · 10 · All; only rows that carry `book`) are listed with trades, win %, net, DD, worst, Score from
their book; losing rows unticked. ▶ Backtest rows / ⚡ Optimize open the ticked rows in a `groupCombined` popup (`window.BtGroupCombined`,
exported from `backtest_combined.js`): each def carries `preset` = its board's trades, so it is `done` for From → To at once (report,
⚡ Optimize); its ▶ Backtest all rows re-BACKTESTs every ticked row with the row's swept keys over the page's boxes. Nothing persists
across a reload. Checked on a stubbed harness (fake boards / backtests), not yet against a real sweep.
**🎓 Simple Trader added (2026-12-09, the user: "include Simple Trader group also")**: first in the group list, with its own
strategy row (1-7, all ticked). Each ticked strategy × index is one sweep on `/api/backtest/st-bb-rsi/optimise` — strategy 1
`mode: 'simple'`, 2-7 `strategy: <id>` — its payload the 🧩 Combined popup's for that strategy (`window.BtSimpleDefs`, exported from
`backtest_combined.js`) with the index's premium / lot; rows BACKTEST on the strategy's own route. Strategy 1's board has no
`swept`, so its seven keys (`SIMPLE1_KEYS`) are named here. 4 / 5 on NIFTY read the continuous future, as their runs. Stub-checked only.
**Compact row list (same day)**: its Combined popup passes `compact: true` (`.bc-compact` in `backtest_combined.css`: smaller chips side by
side) and each def a short `chip` label (`Both #3`, `2 · 3m #1`) — group and index are the section headers; the full name and settings are the chip's tooltip.
**Laid out as the group box (2026-12-09, after the ★ groups left it)**: two pickers — 🎓 SIMPLE TRADER (an **All** box =
`data-g="st"`, then 1-7) and ⛏️ MINE (🧲 ST Touch Break, 〰️ Hull Suite, 🟢 3 SuperTrend Touch, 🎓 ALL Indicators) — then INDEX.
Same sweeps and keys as before; only labels and layout moved.
**Cached in the browser, 🔄 Recalculate (2026-12-09 night, the user: "cache the whole data … keep a recalculate button")** — replaces
"nothing persists" above; no new route. `window.BtCache` (top of `backtest_combined.js`) = IndexedDB `bt_results_cache`, one JSON record
per input key with the time it was made; records not rewritten for 60 days are dropped; per browser and per address (127.0.0.1 ≠
localhost). Four kinds: `sweep|v1|…` one Find Best Params (key = the whole body it POSTs: index, dates, lots, that strategy's page
boxes), saved as each sweep finishes with every row that has a book, so Rows / board is only a view; `ticks|…` hand-set ticks on it;
`bt|v1|<ep>|…` one Combined row's BACKTEST (key = its full payload); `opt|v1|…` the ⚡ Optimize search (key = a hash of every
candidate's trades). Raise `v1` when the stored shape, or what the same body means, changes. The popup's own boxes are in localStorage
(`bt_all_bestparams_ui_v1`) and restored, **To included**: it opens on the last result and says the date it ends on. Opening it or
changing a box shows what is cached for those inputs; ⚡ runs only the missing sweeps, ▶ Backtest rows only the missing rows;
**🔄 Recalculate** (both popups) runs all that is ticked and overwrites one by one, and a stopped or failed one leaves the earlier
result standing, labelled. 💾 lines show the age. **The key does not see changed engine code, RBI dates or option candles fetched
since** — press 🔄 (a sweep with unpriced trades, or made before 15:45 of its last day, says so). Never cached: a sweep with
`option_error`, a backtest with no option premiums, an error. The other Combined popups do not cache (`cfg.cache` is this one's).
Checked on a stubbed harness, not against a real sweep.
**⚡ Optimize made fast (2026-12-10, the user: "15 min for 1 %", 628 rows / 312k trades)**: `BtCombSearch` (every Combined popup's search)
replayed every trade for every set — ~94,000 sets a step, ~628 steps. Now `BtCombCore` in up to 8 Web Workers (cores − 2; in-page without
them): a set of ≤ `exactTrades` trades (12,000; 4,000 past 200 rows) is walked trade for trade, a bigger one is screened on daily closes and
only the leaders are replayed; past 64 rows a step adds size ÷ 32 rows at once (so big sets are walked more coarsely). Every figure kept or
shown is still the exact trade-by-trade one. Against the old search on synthetic books: 12 / 30 / 59 rows the same front size and bests, 90
rows the same bests; 628 rows / 345k trades ~55 s in the browser (was hours). The Capital ₹ column is `BtCapitalNeeder` (events sorted once;
replaced `BtCombinedCapitalNeed`, same ₹). `BtCombinedReport` counts drawdown days once and groups trades by strategy once: a repaint of
628 rows 4 s → 0.8 s. Cached `opt|v1` answers stay valid. Not yet timed on the user's real boards.
**Min return a year, this popup ONLY (2026-12-10, the user: "Return a year should be more than 2.5" … "only in Combined — All Find Best
Params")**: `cfg.minReturn: 2.5` from `backtest_all_bestparams.js` draws the **Min return a year ×** box (localStorage
`bt_all_bestparams_minret_v1`, 0 = none); read as 2.5× = 250 %, on **Avg return a year** (net a year ÷ Capital ₹), not the last-3-years column.
It is a rule of the search, not a filter after it: `BtCombSearch({minRet, yrs})` reads each set's most premium open at once (trades carry exit and
premium ₹), the beam climbs on return until it clears the bar, then grows the usual aims among sets that do. Every pick lists only such sets and
a **📈 Highest return a year** pick is added; when none reaches it only the 5 highest are listed and the note says "NO set found earns …".
Cache key `opt|v2|min<x>`. The other Combined popups pass no `minReturn`: same search, same answers. Checked on synthetic books (12 rows =
brute force; 628 rows ~110 s); whether the real rows can reach 2.5× is not known (the old picks read 0.27-0.77×).

## 🧪 Backtest popup on every live strategy (2026-12-10)

The user: "instead of backtest button link, if we click it open the popup with combined popup and display the data as per that live
algo". Each chassis strategy's header (Simple Trader 1-7, 🏆, ⭐, 📈) and the ATM Straddle's has a **🧪 Backtest** button in place of
the `Backtest ↗` link: `algoBacktestOpen(set)` (`static/js/algo_backtest_popup.js`) opens the Backtest page's 🧩 Combined popup on
/algo with **every strategy of the tab ticked** and runs them one after another at once, 2020-01-01 → today, **1 lot**, net of
brokerage (the same evening, the user: "start run the Run logic for all 18"; it first opened on the one strategy alone). The 💰 capital
panel is always on show instead of behind its button (`cfg.capital`; its reasoning folds), not for the straddle (margin). Reopening
mid-run lets the run go on, and what has run is kept until the page reloads, the day changes or a setting does. "Choose strategies"
unfolds the ticks. 30-Min Fakeout and EMA Confluence never had a Backtest link and have no button.

* **What is sent = the live settings** (`service/live_backtest_defs.py`, pure; `GET /api/algo/backtest-defs/<simple|ar1|bs1|hr1|straddle>`,
  read-only, +1 rule, inventory 732): the spec under its `ST<n>_*` / `STR_*` env values, read at each click. A test posts every row to
  its route and holds the engine arguments equal to what ⚖ Compare builds for live (`tests/test_live_backtest_defs.py`), so **a new
  spec field must be added to `spec_def` too**. An edited setting is named under the title (ⓘ), and so is one the route cannot take:
  3 SuperTrend has no premium / SL boxes and fixed R:R / break / confirm choices, Hull Suite has no premium trail. The straddle
  reads 1-minute closes where live polls.
* `backtest_combined.js` on /algo: its page button is missing there, so only `window.BtGroupCombined` is exported. New `cfg` options
  `selected`, `picks`, `about`, `hide`, `deploy`, `capital`, `loading` (the spinner line: k of n finished, the strategy running); def options `adapt`, `native`, `warnOf`; `openOn(ids)` and `remove()`. **/backtest's
  own group popups take the same layout** (`likeAlgo`, the same evening, the user: "in all group also should be like Backtest popup
  from algo"): 🧩 All groups (103 rows, ~7 min on a warm cache), Simple Trader, ST Touch Break, Hull, 3 SuperTrend, 🏆 / ⭐ / 📈 run
  every row on their FIRST opening (`autoRun`; reopening keeps the ticks and starts nothing), spinner line, rows folded, 💰 always on.
  🔎 All Best Params and Candle Breakout's popup are unchanged. A run in which every row failed no longer leaves "Running the strategies…" up (all group popups).
* Checked on a stand-in server (disk caches, no broker): 📈's 18 rows read the same trade counts, ₹ and drawdown as /backtest's own
  📈 Combined under the same cache; the straddle's ₹ and drawdown equal its route's summary. Needs ICICI logged in for the NIFTY-future
  rows and the straddle, as on /backtest.

## 💰 Capital popup on /algo (2026-12-10)

The user: "one button near the Events … calculate all the live algo strategies … how much capital need to run this … like backtest popup, list
everything". Button **💰 Capital** before 📅 Events → `algoCapitalOpen()` (`static/js/algo_capital.js` + `.css`): the 🧩 Combined popup
(`BtGroupCombined`) over every chassis tab's live settings (`/api/algo/backtest-defs/<set>`), 2020-01-01 → today. No new route. Opens on what is
**live now** and runs it; "Every tab · 91" or a tab's Calculate adds the rest. Runs are cached per row (`cfg.cache`; 🔄 Recalculate re-runs).

* **Capital = ① most premium open at once + ② max drawdown** (after brokerage and the Slippage box since 2027-01-01, as 🧪; before that the box came off the profit only: 🏆 read ₹1.50 L, now ≈ ₹2.05 L), **per broker account at its
  own lots, then added up**: money at one account cannot cover another. Strategies with no account are one separate book at 1 lot. A row runs at 1 lot
  and is booked at each account's lots (`def.sizes`), brokerage re-read from `BtBrokerage` (a test holds it to `brokerage_for`).
* **Return a year · last 3 yrs** (2027-01-01, the user) beside Return a year, and **Profit a year · last 3 yrs** (2027-01-02) beside Profit a year, in all three tables and on the top card: `BtLast3Years` / `BtYearReturn` on the same capital, as 🧪's card.
* Tabs do not add: By tab / Every strategy rows are each one's capital **if it ran alone**; only the headline is for the ticked set together.
* A failed or unpriced strategy is named above the tables and is NOT in the figure, so the need reads low until it runs (Simple Trader 4 / 5 need
  the NIFTY future, so ICICI logged in). Not counted at all: 30-Min Fakeout, ATM Straddle, EMA Confluence, Swing Momentum (share value or margin).
* **Every Option algo is in it by itself (2026-12-25, the user)**: the tabs are read off the tab bar (`data-grp="option"`, `data-tb`), not off the Simple Trader broker sets, which had left
  🌙 Overnight Momentum out. A new Option algo needs its key in `live_backtest_defs` (1-lot rows; outside a Simple Trader set also `book` = live / enabled / accounts); until then the popup
  names it under "Missing from these figures" and `tests/test_algo_capital.py` fails. Row defs are `algoBacktestDef` (algo_backtest_popup.js), shared with 🧪.
* New `BtGroupCombined` options: `cfg.top` (own panel above the report), `cfg.twins` (the same strategy on two tabs runs once), `def.sizes`.
* Checked on a stand-in server with cached candles (no ICICI): Simple Trader × 1 lot = ₹74,850 without strategies 4 and 5, equal to the 🧪 popup's 💰
  panel. Not yet seen on the real app.
* **🧾 Brokers is one table (same night, the user OK'd the mockup)**: `StratBrokers.open()` = tabs down, accounts across, lots in the cell (type to
  re-size, ✕ removes, + adds; add and remove confirm). It replaced one card per account + a Paper card, whose per-strategy lists were dead: every spec
  belongs to a tab's broker set. Filled cell = real orders go there; dashed = assigned but the tab is on Paper or the account is off. The old card counted
  assigned-but-paper strategies as live (44 for 7). Today's live and paper ₹ are never added together. The Live / Paper switch stays on the tab.
  Checked on a stand-in with an in-memory env file (add, re-size, refused 99 lots, remove), ocean and dark themes, phone width.

## 📊 Dashboard tab on /algo (2026-12-24)

The user: "add the new tab like Dashboard … explain visually … today, History, trade done today and still active". First top tab
(`#dashboard`; /algo still opens on Active trades), over every group. `templates/algo_dashboard.html`, `static/js/algo_dashboard.js` + `.css`; no route.

* **Simplified the same day (the user: "looks complicated")**: All (default, the user) | Real money | Paper, today's total (All also shows each part, and tags real-money rows `Real`), and ONE list at a time (Still open ·
  Finished today · History), rows under their algo's name and total. The first version's day line, per-algo bars and time bars were removed.
  Then compact: one strip on top, one ~27 px line a trade (two or three on a phone).
* **Algo cards (same day, the user's pick of four mockups)** replaced the Still open / Finished lists: Today = one card per algo (`cardsHtml`: total, open, won / lost,
  `Real` tag, "N near stop"), in the page's own order, after an **All** card that is picked by default; the
  picked card's open and finished trades are listed below. Each trade has a BUY / SELL tag = the Active trades tab's direction (BUY → CE, SELL → PE bought).
  The trades below the cards (and a picked History day's) are the Active trades tab's OWN two grids, `_activeOpenGrid` / `_activeDoneGrid` in algo.js (the user: "grid
  design should be same"), so a column changed there changes here; `#adbGrids` sits outside the `.adb` text styles. A custom table was tried first and dropped. `nearStop` = at or past the stop, or within a tenth of the
  way from stop to target (no target: stop to entry). History is the second view.
* **Top and History redone (same day, the user's pick)**: the top is one total and one sentence; groups are buttons, and an unticked one that traded today shows its ₹ on
  its own button (no "Not counted" line; since 24 Dec every group button always shows its ₹ and a tick box, so ticking moves nothing). History = running total over each day's bar on the left (`dayChart`), each algo's bar on the right; one column under 820 px.
* **Group ticks** Option · Stock · Selling · Stock Option (`algo_dash_groups`, this browser): **Stock is off by default**. An unticked group that traded
  today still shows its ₹, so real money there is never hidden.
* Rows are the Active trades tab's own (`_ACTIVE_SOURCES` readers); the ATM Straddle's two readers are in the dashboard file. Finished = after charges, on the
  day it was SOLD; open = before charges, from its own entry. Swing Momentum is not in it; a retired spec's history is not read.
* Light on the server: `StratBrokers.load` says which specs traded today, so a spec's `/history` is read once and again only when its trades change, and
  `/status` only while it holds a trade. Every 15 s while the tab is open. A failed read keeps its last known figures and is tried again after 5 s; the page says so only when it has no figures for it (the group's button then reads …) or it has failed for 40 s.
* `_algoDash` (algo.js) unlights the groups and hides their row while it is open.

Tests: `tests/test_algo_dashboard.py` (the page's own code under node).

## All strategies view on the chassis tabs (2026-12-24)

Simple Trader, 🏆, ⭐ and 📈 open on **All strategies** (`_stbbShowAll`, `algo_stbb.js`): every strategy's trades today and full history with a Strategy
column, in the first strategy's panel (`.agx-all`). They opened on strategy 1 alone before, empty beside a total of all 37. A list row or ‹ › shows one
strategy (`_stbbShowOne`); the total box goes back. Setups that only armed or expired are on the strategy's own view. Reads every day and history on opening, then only
what changed (all days once a minute). With no trade on, a strategy's Today says `Last closed candle HH:MM`. Page only. Tests: `tests/test_algo_all_strategies.py`.

## Active Trade tab — All / Live / Paper and ⚖ Compare (2026-11-17)

The Active Trade tab on /algo reads every intraday algo: 30-Min Fakeout,
Simple Trader 1-7 and the portfolio tabs, each through its own `open` / `done` reader in `static/js/algo.js`
(`_ACTIVE_SOURCES`). The All / Live / Paper filter and the ⚖ Compare button are added from JS, not the template.

**Capital and grouping (2026-12-17)**: a Capital column there and on Stock Option's Open positions, the cards **Capital Needed Now** and **Highest
Capital Today** (`_capPeak`: most open at one moment, carried-in positions from the start of the day), and both tables grouped by sub-tab (`row.tab`,
DataGrid's `group`). Entry price × quantity for bought options, share value ÷ 5 for 30-Min Fakeout, **≈ 20 % of the contract for EMA Confluence
futures (a guess, not the broker's margin)**. They follow All / Live / Paper. Each Stock Option
tab has its own strip above Open positions: capital now, highest today, highest on any day and **Day by day** (`_soCapDays`, open positions + trade history,
the tab's own book only; a day with no buy or sell is not listed). Page only. Test: `tests/test_algo_active_capital.py`.

**⚖ Compare** calls `GET /api/algo/compare-today/<key>` (`tmf`, `st<n>`)
per algo, four at a time. **30-Min Fakeout is replayed on the feed live reads** (`ALGO_TMF_DATA_PROVIDER`, context
`('algo_tmf', 'backtest')`, since 2026-11-26): on ICICI candles HDFCAMC's 09:15 low read 2,662.3 vs Fyers' 2,657.4 and
its 11:06 SELL showed "live only". After both fixes, 26 Nov: TMF 2/2, Touch Break 2 match; what is left is fills —
a close-confirmed entry bought 1 s after the close into a running option (259.2 close → 261.6-262.15 filled), fast exits ±3.
`service/live_vs_backtest.py` replays today through the algo's OWN backtest engine with the live settings —
Simple Trader: `spec.cls(**engine_kwargs)`; ST Touch Break: `engine_for`'s numbers plus the 1-minute frame;
option legs by `attach_option_legs` / `price_with_reentries` — on the
/backtest loaders' candles (`_sbr_load_bars`, or the continuous NIFTY future for specs 4/5), and pairs trades by
side within 15 min (`match`). Under 1 min / 3 index pts / 2 premium pts is "the same"; a pair apart only on
the option's price is `fill` (execution: the backtest books the candle's close, live's market order fills seconds
later), not a logic difference. **30-Min Fakeout since 2026-11-19**: `tmf` runs
`ThirtyMinFakeoutEngine` per stock in `tmf_state.json` with its `TMF_SYMBOL_DEFAULTS` combo and the live
`TMF_EXIT_*` cutoff, with **`target_rule='to_entry'`** — the live target (session extreme before the entry minute,
clamped past the entry, else none), new on the engine, default `'session'` so the Backtest page is unchanged. TMF
rows pair by symbol too, read prices against 0.1 % of the stock's own price (`px_tol`), and total in ₹ at each
leg's own qty (`basis: 'equity'`). First run (2026-11-19): TMF 4 of 6 match; HCLTECH / TECHM differ on entry — the
backtest takes the 10:45 bar, live's scan only sees the setup at 10:46 and fills 2-3 pts worse. First run (2026-11-17, index only): the four live trades (ST 1, 3, Touch Break 5, 6) all
matched, no backtest-only trades.
**What its first real run found (2026-11-17)** — live candles now keep only 09:15-15:29
(`StBbRsiAlgo._bars`, every Simple Trader / ST Touch Break thread): Zerodha and Fyers serve the NIFTY future's
15:30-15:39 closing-session minutes, which made the 16th's close 25,321 (backtest: 25,300 at 15:29), put R1 14 pts
higher, and ST4/ST5 missed the 09:15 BUY their backtests took. ST1/ST3's entry (251.55 vs 245.65: the CE ran
238 → 252 inside the 11:56 minute) and Touch Break 6's exit (its 5 s polls missed a 1-pt touch tab 5 caught at
13:50:46; the minute check sold at 13:51:03 into a falling PE) are fills, not logic.
**Every Simple Trader-chassis tab is replayed on its own live feed since 2026-12-03** (index specs: ST 1-3/6/7, Touch
Break, Hull Suite, 3 SuperTrend): `_compare_simple_minutes(context='algo_st<n>')` re-reads TODAY through that algo's
`ALGO_<KEY>_DATA_PROVIDER` chain (`_compare_live_feed_today`, 09:15-15:29) over the store's run-in. The store's tail
comes Zerodha-first, and Kite opens an index minute at the previous close: Touch Break 1's 14:33 break candle read a 43 %
body on Kite and 66 % on Fyers (50 % asked), so live's 14:36 short showed "live only". Also: a premium `Stop Loss` hit at
the same minute is `fill` whatever the index (ST6 SENSEX, 41 pts), another strike of the same type is `fill` (a quote
pick), and the route returns `lot` (SENSEX 20, BANKNIFTY 30) for the ₹ totals. That day: 10 trades, 1 match, 9 fill.
**Compare reads like Executed Trades (2026-12-09)**: the header adds **after
charges** on each algo's own rule (row `charges` — the Simple Trader chassis' flat `brokerage_for(1)` ₹103 — else
`ZerodhaCharges`), which is the Executed table's Net P&L (Bro) basis. 9 Dec: live −₹14,738 → −₹17,910 gross, −₹19,301 net.
Each algo's own Live / Backtest figure is shown after charges too (gross − charges on hover), so a block reads the
same ₹ as its Executed row (⭐ 13 · #34: −₹473 gross → −₹576).
**10 Dec 2026's "4 logic differs, 1 live only, 2 backtest only" was one real bug and labels.** Labels: an index gap at the
same minute is now `fill` when live's price is inside what the index traded in that very minute (`attach_minute_ranges`,
`_in_range`; the 0.03 % rule stays for rows without minutes) — Simple Trader 6 bought 6 s into a 73-point SENSEX minute
(84,774 vs the 09:29 close 84,732; the CE opened that minute at 523.75 and ran to 579.80, filled 564.6). A setup live found
only while catching up after a start (`NOT_WATCHING` in its error), and a backtest trade from before the day state's
`watch_from` (the first tick of the day, new), are **Not running**, not a difference — the 📈 tab went in at 15:23 that day.
A missed setup pairs anywhere in its break window (Hull Suite fills up to `break_end`, past the 15-minute tolerance).
* **The bug: a catch-up blocked later setups** (`StBbRsiAlgo.tick`, every chassis algo). `_drop_round_trips` ran after the whole
  replay, so a trade entered AND exited inside it stayed `open` to the end and the engines (one at a time) armed nothing after
  it: spec 161's 09:45 round trip hid the 12:24 touch. It now runs candle by candle. Consequence for the candle-signal
  algos (Simple Trader 1-7, real money): after a mid-day start a LATER signal whose trend is still intact is now found and
  entered late, as the first one always was.
* **30-Min Fakeout voids a setup whose SL traded before the entry, from the 1-minute bars** (`tmf_algo._sl_traded_before_entry`,
  read once as the trigger is crossed, 10:45 → now). The poll alone missed BAJAJHLDNG's 11,856 spike (SL 11,850) in the 10:59
  minute and sold at 10:59:44 (−₹3,402 paper, "live only"). It reads `fresh=True`: `get_minute_history` re-reads today only
  every 15 min (`_TAIL_REFRESH_TTL_SEC`), so the store's copy predated the spike. Unreadable candles leave the entry as before.
  Since 1 Sep 2026 the same miss was in 7 of 175 trades (5 losers, 2 winners, net −₹7.2 k).
* **Orders late after the close (2026-12-11, the user's "compare … data difference": 16 trades, all `fill`, live ₹3,670 worse).** Every
  decision was the backtest's; live bought 4-8 s after the close it books (BANKNIFTY ran 22 points in the first seconds of 14:06, the
  option 500 → 512-515). The portfolio tabs' 84 threads queued behind each other at the brokers. Four causes, in
  `service/shared_market_reads.py` (portfolio specs only): a shared candle read that lacked the last minute was served again for 3 s, so
  retries got the same short answer (now 0.9 s; a complete one 3 s; never one begun in an earlier minute); today's minutes were read per
  thread (`_feed`); each thread asked Kite for its own option price, and Kite refused 228 between 14:09 and 14:30, so the strike was often
  settled without its minute close (`SharedKite`: at most one quote request a second, which refreshes every price watched in the last 12 s;
  a refused one answers from a price ≤ 3 s old, else raises); each thread resampled the same rows (`_SharedCandles`, Hull Suite excluded).
  **No order goes through it.** Offline replay of that 14:06 close with 86 threads on ASSUMED broker speeds and limits: orders at
  6-13 s → 2.7-4.1 s, refused quotes 128-141 → 0. Not measured live: the log now says `bought X s after the HH:MM close (decided at Y s)`,
  and ⚖ Compare's What-differs starts `Order X s after the close` on a close-decided entry (`entry_lag`). A gap of a few points stays:
  no order can fill at a close that has already passed. The page's own polling (~1,450 requests a minute) is ~0.5 ms each — not a cause.
  **First session on it (2026-12-14): 2.4-2.6 s** (decided at 1.5-2.3 s), every candle-close entry; Compare 11 fill, 0 logic.
* **2026-12-14's two real differences**: (1) 3 SuperTrend #29 BANKNIFTY bought another strike (63500 PE ₹500 live, 63600 PE ₹514.5
  backtest): `triple_supertrend_engine._sim_intraday` set `intrabar_entry = entry_ts != idx[k]`, so a break inside the candle's FIRST
  minute (09:18:27 here) read as a close entry and its option was priced on the minute before, ahead of the break. Now `not gapped`;
  re-run, the backtest takes 63500 PE at 501.66. Every 3 SuperTrend board / book priced before this read those trades a minute early.
  (2) 📈 #7 BANKNIFTY's 10:32 "backtest only": the Touch Break exit-candle gap above, now fixed.

* **2026-12-15: 7 fill, 0 logic; ₹1,523 worse over 7. Premium stops were read every 5 s.** 📈 5's option went through its 185.6 stop between
  two polls and was sold at 178.95 (minute 12:41 ran 197.4 → 174.45); 🏆 32 / ⭐ 25 were 3 points past theirs. `SimpleTraderAlgo._poll_wait`
  now polls every second while a held leg is within `_PREMIUM_NEAR_PCT` (3 %) of its premium stop, every chassis spec. Measured on stored
  1-second option prices (14,554 stops hit, 2024-26): price read past the stop 0.81 % → 0.48 % on average (≈ 1.6 points of a ₹500 option);
  5 / 8 % no better. Kite answers about one quote request a second, so Simple Trader 1-7 read prices through `SharedKite` while they HOLD a
  leg (`_holding`); their entries still read for themselves. Candle-close entries that day: 2.1-3.9 s paper, 4.8 s for Simple Trader 6
  (real; it includes placing the broker stop).
* **2026-12-16: 2 match, 7 fill, 0 logic; ₹1,433 worse over 9 (paper).** Candle-close orders left 2.2-5.0 s after the close. The 14:10 one was
  decided at 1.6 s and bought at 5.0 s: `StBbRsiAlgo.tick` read the 1-minute bars (`_price_events`) before acting on what the candle had decided,
  and that Fyers read lost its connection and slept 2.5 s as if rate-limited. Now decided orders go out (and the state is saved) BEFORE any
  further read, and the Fyers adapter tries a dropped connection (code −99) once at once before the rate-limit waits. The rest is the feed
  (SENSEX decided at 2.8-4.0 s) and the option moving after the close. The app was restarted five times inside that session; after
  the 13:34 one the threads first read a candle at 13:36:54 (cold caches, four positions open).

* **The algos' candles go first in the Fyers queue (2026-12-16 evening).** `historical_data` hard-coded the charts' lane, so a busy chart or backtest
  minute held up live decisions (8 Dec: Simple Trader 1 bought at 10:19:03 what Simple Trader 3 bought at 10:18:02, the lane full). `FlagChainHistory` now asks
  for `PRIORITY_CRITICAL` for every `algo_st<n>` (not `algo_so`: one read per stock would use up the algos' 20 a minute), with its own 4 request places and no
  single-flight wait on a `use_cache=False` read. In the limiter a chart / sweep call no longer books its turn ahead, so an algo's call goes next. ⚖ Compare
  passes `priority=1` (it is a page). Not measured live. Tests: `tests/test_algo_fyers_priority.py`.

* **Zerodha's price stream, WATCH ONLY (2026-12-16 night)**: `service/kite_stream_watch.py`, one daemon thread started from `_run_startup_catchup`. 09:00-15:31 it
  keeps its own Kite socket (slot 1's key; Kite allows 3) on the three indices + the front NIFTY future, builds 1-minute candles in
  `data/kite_stream/<date>.jsonl` (gitignored) with `ready` = seconds after the close at which the next tick proved it complete. After 15:50 every distinct
  chassis strategy's own engine runs on the candles live reads and again with the stream's (`report_<date>.json`, ~8 s CPU, no option priced).
  Read: `PYTHONPATH=src ../.venv/bin/python scripts/stream_watch_report.py [date]`. **No algo reads it, it sends no order** (a test holds both). Off:
  `KITE_STREAM_WATCH=false`. Kite's stream needs the morning login; a minute cut by a restart or gap is `partial` and the live feed's stands in.
  Plan: 3-5 sessions, then the paper tabs, real money only on the user's yes. Tests: `tests/test_kite_stream_watch.py`.

* **Entry prices in one request, accounts together, sell first (2026-12-16 night; every chassis spec, real orders included)**: an entry asked Kite
  three times in a row (index, strike ladder, the two nearest strikes for their tokens) and Kite allows about one quote request a second.
  `SimpleTraderAlgo._entry_prices` reads index + ladder (± `_LADDER_MARGIN` 5 strikes) once and answers the entry's own reads from it until the strike is
  chosen; anything missing is asked for as before. **The strike rule is unchanged** (the minute BEFORE the entry still settles it, so it cannot be fixed
  before the close). `_enter_live` / `_leave` run one thread per account; one account breaking off keeps the others' legs and is not re-bought. `_leave` sells
  BEFORE reading the index and premium, which are only for the record. `_warm` loads the contract list, step and lot size when a thread starts.
  The log line gained `strike at Z s`. Not measured live. Tests: `tests/test_simple_trader_fast_orders.py` (fake brokers).

* **Algo prices go straight to Zerodha, orders stay on the static-IP proxy (2026-12-17 evening; the user: "Yes, prices only")**: `service/price_kite.py`.
  Prices went through the proxy with the 30 s wait an order needs: that day one read held ST121's entry ~8 s (cause not proven) and the proxy dropped nine
  others. `PriceKite.of(login)` in `StBbRsiAlgo._kite` and Stock Option's `_ltps` / `_quote`: direct with 1.5 s + 2.5 s, else once through the proxy (3 + 5 s),
  which is then asked first for 30 s. It refuses every order call; orders use `get_kite`'s sessions, untouched. Reads ≥ 1.5 s and failures are logged as
  `[PriceKite]`. Off: `ALGO_PRICE_DIRECT=false` + restart. Not measured in market hours. Tests: `tests/test_price_kite.py`.

* **Evening check (2026-12-17, the user: "Build it")**: `service/evening_check.py`, job `evening_check` at 16:05 on trading days (17:05-20:05 only when that one was
  missed or could not read some algos). Runs ⚖ Compare for every algo that has a replay (`api._compare_today`, now shared by the route and the check; no
  request context) and sends ONE message, bell + Telegram: one-sided trades, differing entries / exits, refused orders, orders ≥ 8 s after the close (Stock
  Option ≥ 20 s), an algo switched on that never ran; real money first. `fill` rows are fine. ₹ = 1 lot, before charges. Saved in `data/evening_check/`. Off:
  `EVENING_CHECK=false`. Not covered: ATM Straddle, EMA Confluence, Swing Momentum, Telegram calls, Option Selling. First run on 17 Dec, 41 s, found the same 6
  trades as the check by hand. Tests: `tests/test_evening_check.py`.

* **2026-12-22: two between-poll faults (paper), 0 real trades.** (1) 3 SuperTrend SENSEX #31 / #34 / #40 (5 rows on 🏆 / ⭐) sold at 09:20:02: the candle had OPENED
  83,005 under the 83,019 level, a gap the backtest skips. A first poll past the level now waits for the candle's open (`tsl.needs_open`, `_candle_open`: the
  forming 1-minute bar, at the latest the closed one). (2) 30-Min Fakeout MUTHOOTFIN: the 11:23 minute touched the stop between polls and paper held to
  12:20. A paper leg within 0.5 % of a level now has its closed minutes read (`_paper_minutes`); live legs have orders resting at the broker.

* **2026-12-31: prices were asked of a login that may not read them.** Zerodha gives prices only to an API key with paid data: here broker 1, not 2 or 7. Put on 📈 (and Overnight), broker 2 also became the price source and every
  read was refused (`PermissionException`). `price_kite.choose` / `can_read` now take the first login Kite answers (asked once; a refused one again after 10 min), for the chassis, Stock Option, Overnight, 1-Min Scalping and the Straddle; `ltp_for`
  does it for the two order paths that need a price. **An account can take orders without being able to read prices: never read a price from the order's own login directly.** Same day: a Touch Break bought at its level (no close
  confirmation) had its premium stop off the minute-before close, now off the fill as the backtest (`_intrabar`; spec 160: 348.80 → 382.40). The evening check skips market holidays. Stock Option Compare no longer explains a carried trade by today's CPR reading.
  30 Dec's two mismatches were the Mac asleep with its lid closed on battery: the app ran a few seconds every 15 minutes. Nothing in the app can prevent that.

* **2027-01-01: all trades matched (paper).** One fault in the record only: a strategy without trades did not save `watch_from`, so after a mid-day restart a trade it had missed earlier would read "Not running" on ⚖ Compare
  instead of a mismatch. Saved at the first tick now (`tick`; not over a state file that cannot be read). Broker 2 had no Zerodha login all day: its prices came from broker 1, but live orders there would have failed.
  Same evening (the user: "Yes, add it"): a price read that the proxy fails too is asked direct once more, unless direct was the slow one in that read (`price_kite._Pair.read`), and the next read starts direct.
  At 11:21 one dropped connection had sent every read to the proxy for 30 s, and the proxy timed out. Orders untouched. Look for `asking direct once more` in the log.

Tests: `tests/test_shared_market_reads.py`, `tests/test_live_vs_backtest.py` (TMF too), `test_simple_trader_live.py::test_the_futures_closing_session_is_not_part_of_the_day`,
`test_st_touch_break_live.py::test_a_restart_past_a_finished_trade_still_arms_the_touch_candle_that_just_closed`, `test_tmf_algo.py` (last section).

## 🧮 Index Contribution Top 5 backtest (`index_contrib`, ⛏️ Mine, 2026-12-09)

The user: "At 9:30 check the graph — green line on top → positive side, red → negative side; the top 5 stocks; first 5-min
candle broken on the next candle → entry; target / SL 1 : 2 % or a strong-body opposite candle; entry on the stock options."
`Backtest/index_contrib_engine.py` (pure), route `POST /api/backtest/index-contrib` (background task on `_tst_tasks`, polled on
`/backtest/triple-supertrend/status/<id>`; +1 rule, inventory 652), params row `#indexContribParamsRow` (`ict*` ids), JS
`runIndexContrib`, results through the multi-symbol ₹ view (`isWcb` includes it). **Backtest only.** **The /backtest default selection since the same day** (the `selected` option in `templates/backtest.html`, replacing 3 SuperTrend Touch).

* **Points** = k × (price − the 09:15 candle's close), the /index-contributors Intraday mode; k fitted by NNLS on 4 sessions
  before each month (`refit`, weekly a choice) on the **Fyers 1-minute store** (`fyers_<SYM>.pkl`, disk only, no fetch — the
  page itself reads Kite). Fit R² 0.93-0.99 over 2025-26. Constituents = TODAY's NIFTY 50 (survivorship).
* **Side at 09:20** (the user corrected 09:30 → 09:20 the same day) on the bars closed by then (the 09:19 close); `min_lead`
  points needed. Top N of that side by points.
* **Entry**: each stock's first 5-minute candle, 09:15-09:19 (`ref='open'`; `'after'` = the first candle from Decide at), must be
  broken STRICTLY by the next candle, 09:20-09:24 (`break_bars`), filled at the level on the crossing minute (its open on a gap).
* **Exit** on the stock: SL `sl_pct` 0.5 % / target 1 % touched on 1-minute bars (stop first), a strong opposite candle (body ≥ 60 %
  of range and ≥ 0.1 % of price) at its close, 15:15. Booked on the stock's ATM CE / PE via `attach_option_legs(premium=None)`,
  cache-only 09:00-15:45 (it still reads a few ICICI stock-history calls for the strike), else stock points × lot.
* **2025-01-01 → 2026-12-08, stock points, no costs, 09:20 defaults**: 1,383 trades, 39.8 % win, avg +0.007 % a trade — flat
  (strong candle 877 exits, stop 324, target 182). Strong exit off: +0.016 %; off + 1 % / 2 %: 47.8 %, +0.031 %; break within 2:
  +0.014 %. (The first 09:30 / first-candle-after version: 993 trades, −0.007 %.) Option ₹ not yet run
  (needs after-hours Breeze).

* **⚡ Find Best Params** (same day, `POST /api/backtest/index-contrib/optimise`, +1 rule, api 563, inventory 653; panel
  `#ictOptimisePanel`, JS `runIctOptimise` / `renderIctBoard` / `applyIctRow`, one payload `ictPayload()` for both runs). The
  page's Decide at / Reference / Candle / Refit are the rule; `SWEEP_GRID` walks top N 3/5/7 × min lead 0/10/25 × direction ×
  break 1-3 × buffer 0/0.1 × SL 0.3-1 % × R:R 1.5/2/3 × strong off/60-0.1/75-0.25 × square-off 14:30/15:15 = 11,664 combos, ≥ 30
  trades, Score = (net ÷ DD) × (win % ÷ 50) on stock ₹ (pts × lot × lots − brokerage). `prepare(max_n=7)` reads once; each
  stock-day is entered once per (break, buffer) and every exit comes off running min / max arrays (`_exits`); top N / lead /
  direction are masks. A test holds every row = `run()` of `combo_params(row)` (and 40 random rows on real 2026 data matched trade
  for trade). With Price on options the best 15 rows' trades are re-priced on the stock's ATM CE / PE (each unique trade once,
  cache-only 09:00-15:45) and the board ranks on Opt Score. ★ = the page's own settings. ~60 s for 2025-26 before pricing.
  **First board, 2025-01-01 → 2026-12-08, stock ₹ (option pricing not yet run)**: the 09:20 defaults −₹48.5 k, DD ₹1.68 L, PF
  0.97. Every leader is **red days only, lead ≥ 25 points, SL 0.3 % / 1.5 R**: top 3, buffer 0.1 %, strong 60/0.1 → 98 trades, 50 %,
  +₹51 k, DD ₹10 k (halves +₹21.6 k / +₹29.6 k); top 5, break within 2, strong off → 194 trades, 50.5 %, +₹84 k, DD ₹19.5 k
  (+₹28 k / +₹56 k). In-sample; ~1 trade a week.
* **Board = BACKTEST (fixed the same afternoon, the user: "Find Best Params and backtest data should match")**. They differed
  twice: BACKTEST dropped RBI-day entries and the sweep did not (`sweep(skip=_ebf.event_for)` now), and BACKTEST counted a win on
  stock POINTS (`summarize_trades` reads `result`) while the board counted ₹ after brokerage — BACKTEST's ₹ cards (wins, win %,
  net, Max DD, PF, avg, worst) now come from `ice.stats` on the same ₹ list and each trade's `result` is its ₹ sign. Test: the
  board's rows via the routes, then BACKTEST with options off = the row's trades / win % / net / DD / PF; 30 real 2026 rows
  matched. The board's stock columns are "Price on options" OFF; a row ranks on the option only with ≥ 90 % of its legs
  priced (`_ICT_MIN_COVER`, column Opt priced k / n — in market hours most are not), and **USE ticks / unticks the box to the
  row's basis**. Columns: Max DD ₹, Avg ₹ / trade, Worst ₹ beside Net; **☰ Columns** hides any (localStorage `bt_ict_cols_v1`).
* **The trade list is the option's (same day, the user: "entry and exit should be the respective stock option")**: priced on
  options, the table is `ICT_OPTION_COLS` — Stock, Type, Option (`<STOCK> <strike> CE/PE`, expiry), Entry Time, Option Entry ₹,
  Exit Time, Option Exit ₹, Exit, Option P&L pts, Qty, Premium Paid, Brokerage, P&L ₹, and the stock's entry → exit last (SL /
  target / rank on hover). The route sets `option` and `stock_pnl` on each priced trade. The break, SL % and target % are still
  read on the STOCK's price, as asked first; the option only books them.

* **SL / target on the OPTION PREMIUM (default since the same evening, the user: "move to premium")**: box **SL / Target on**
  (`ictExitOn`, `exit_on` = `premium` | `stock`); premium defaults SL 10 % / target 20 % (1 : 2), stock 0.5 % / 1 %. The stock
  still decides the entry, the strong-candle exit and the square-off; the premium SL / target are walked on the option's own
  1-minute bars by `cpr_option_service._premium_stop(..., tgt_pct=)` (new keyword, default 0 — Simple Trader live, Hilega
  Milega and every other caller unchanged; the stop is tested first on a bar reaching both, a gap fills at the open), through
  `legs_at` / `attach_option_legs(tgt_pct=, alt_exits=)`. Premium needs "Price on options" (400 otherwise). **Find Best Params on
  premium**: the stock walk ranks the entry settings (its SL / target set to never hit), the best `_ICT_PREMIUM_LEAD` (25) are priced
  ONCE with `alt_exits` = every `PREMIUM_GRID` pair (SL 10/15/20/25/30 % × R:R 1/1.5/2/3, plus the page's) and the board is one row
  per (entry, pair), basis `premium`, rows with ≥ 90 % of legs priced first; USE sets SL / Target on. A test holds those rows =
  BACKTEST (trades, win %, net, DD, targets, stops) on a synthetic premium. Not yet run on real option data (market hours).
* **Stored minutes were stale for 19 of 50 stocks (found 2026-12-09 against the user's stockmojo screenshot)**: the Fyers store
  is filled only by whoever reads it, and AXISBANK, BSE, BEL, CIPLA, COALINDIA, ETERNAL, HDFCLIFE, HINDUNILVR, ICICIBANK, ITC,
  INFY, KOTAKBANK, MAXHEALTH, POWERGRID, RELIANCE, SHRIRAMFIN, TCS, TATASTEEL, TITAN stopped on 10-30 / 11-30, so Nov-Dec picked
  the top 5 of a partial index (today: SBIN JIOFIN M&M ADANIPORTS TRENT). Now: `ice.top_up` (Fyers only, the missing tail, one
  request a stale stock; `_ict_top_up` in both routes — up to yesterday in market hours, today after 15:45), and `prepare` SKIPS a
  day where any constituent lacks bars (`why` names them; the run warns). After the fill 2025-01-01 → 2026-12-08 skips 5 of 480:
  two Muhurat evenings and three special pre-open days with no 09:15 bar (ITC 2025-01-06, TMPV 2025-10-14, HINDUNILVR 2025-12-05).
  2026-12-09 09:20 then reads ICICIBANK ETERNAL BSE TITAN SBIN — stockmojo's five (order differs: fitted weights, 09:19 close).
  Trades are option-only: a trade with no option candles is left out and counted in the warning. stockmojo's Historical needs a
  login, so other days are not yet compared. **Compared the same afternoon** (the user signed in on the browser pane): 19
  days Aug-Dec 2026 read off stockmojo's Historical replay at 9:20 (`tests/fixtures/stockmojo_nifty_0920.json`). Two changes
  made them agree: **stockmojo's 9:20 includes the 09:20 minute's close** (`decide_minute` = decide_at + 1, so "09:20" is decided
  at 09:21:00; on the 09:19 close only 16 of 19 sides agreed), and **weights refit weekly** (default `refit='week'`, still 4
  sessions). Defaults now: 19 / 19 sides, 80 / 95 top-5 stocks, green / red totals mostly within 1-3 points of stockmojo's. The
  break window stays the candle after the 09:15 one, from the decision on (`break_window`: 09:21-09:24; a 09:20 minute already
  past the level is entered at the 09:21 open). Also fixed: a month's (week's) fit was taken before the RUN's From, so a day's
  picks moved with the From date; `fit_plan` now anchors on the period's first session.

Tests: `tests/test_index_contrib_engine.py`.

## 📊 RSI VWAP Logic backtest (`rsi_vwap`, ⛏️ Mine, 2026-12-09)

The user's TradingView layout (NIFTY index + the CE + the PE, 5 min, SMA 6 · VWAP · RSI 14 with its EMA 14 smoothing):
"VWAP and SMA 6 should touch and RSI and its MA should touch, same time or one candle before / after, in all three charts;
10:20 entry; strikes from the 09:20 close, 100 below CE / 100 above PE; SL = close below SMA 6; trail every 20 points".
`Backtest/rsi_vwap_engine.py` (pure), `service/rsi_vwap_data.py` (reuses `oi_momentum_data`'s `_Fetcher` / `plan_day` —
its `trade` pair IS this strike rule — and the NIFTY store), route `POST /api/backtest/rsi-vwap` (+1 rule, api 564, inventory 654;
polled on the 3 SuperTrend status route), params row `#rsiVwapParamsRow` (`rv*`), JS `runRsiVwap` / `rvPayload`, results
through the multi-symbol ₹ view (`isWcb`, columns `RV_OPTION_COLS`). **Backtest only.** Needs a restart to serve.

* **Read here, each a box** (the ask left them open): the signal is read at the CLOSE of each candle `start` … `end`
  (first 10:15-10:20, since that evening 09:20-15:00, below); every chart needs both touches on that candle or the one before, ≤ 1 candle
  apart (`window`); a touch = the lines cross since the previous candle (same session) or sit within `touch_pct` 0.5 % of an
  option's close / `index_touch_pct` 0.02 % (≈ 5 pts) of NIFTY's / `rsi_touch` 1 RSI point. **Which option** (`side='auto'`):
  the one turning up at the signal close (close > SMA 6 and RSI > its MA); both or neither → no trade. Exits: a 5-minute
  option candle closing under SMA 6 (at that close), a fixed stop `sl_pts` 20 under the fill lifted 20 for every 20 points of
  best premium (+20 → cost, +40 → +20; on 1-minute bars, gap at the open), 15:15. Indicators warm up over the previous
  session (the same contract's, fetched). NIFTY's VWAP is equal-weight (no volume); the options' is real volume.
* **Checked on the user's screenshot day (2026-12-09, read from Kite)**: first candle 25,955.2 → 25900 CE / 26000 PE; all
  three charts touch on the 10:15 candle, PE turning up → 26000 PE bought 10:20 at 186.05, out 11:05 at 208.65 (close < SMA).
* **It almost never fires** (cache-priced, 2025-01-01 → 2026-12-08, 469 sessions): defaults 4 trades, +11.9 pts; touches
  doubled 7; options only 7; signals until 14:00 19 trades, 15.8 % win, −₹9 k (doubled touches 31, ≈ flat).
* **⚡ Find Best Params (same afternoon)**: `POST /api/backtest/rsi-vwap/optimise` (+1 rule, api 565, inventory 655; panel
  `#rvOptimisePanel`, JS `runRvOptimise` / `renderRvBoard` / `applyRvRow`). The page's indicator lengths, Signal from, Buy
  and square-off are the rule; `rve.sweep` walks `SWEEP_GRID` (Signal until 10:15-14:00, touches apart 0-2, the three touch
  distances, charts) × `EXIT_GRID` (SL / trail / target pts, close < SMA) = 96,768 combos, **one trade a day**, ≥
  `MIN_TRADES` (10), Score-ranked, RBI-day entries dropped as BACKTEST does; indicators built once per session and only
  the touch flags re-read per tolerance (`retouch`), each (day, signal, exits) walked once — ~26 s for 2025-26. Settings
  that book the same trades are one row (`same`). ★ = the page's settings run as BACKTEST. A test holds every row =
  `run_all(combo_params(row))`. **First board, 2025-01-01 → 2026-12-08 (cache, 1 lot)**: ★ 3 trades +₹468; best Score =
  until 10:20 · 1 apart · options 2 % · RSI 1 · CE + PE only · no SL / trail / SMA exit (to 15:15) → 13 trades, 69 %,
  +₹27.6 k, DD ₹1.6 k; best net = until 10:30 · 2 apart · options 1 % · CE + PE only · SL 20, close < SMA → 31 trades, 55 %,
  +₹31.7 k, DD ₹3.1 k, but +₹27.5 k of it in the first half. Every leader drops the NIFTY chart. In-sample, ~1 trade a month.
* **Signal window 09:20 → 15:00 (that evening, the user's ask)**: `start` / `end` defaults (engine, form, JS) are now the
  09:20 candle (buy 09:25) to the 15:00 candle (buy 15:05); the sweep's Signal until is 10:00-15:00 (~130 s). 2025-01-01
  → 2026-12-08, cache, 1 lot: defaults 72 trades, 22.2 % win, −₹31.2 k, PF 0.37 (62 of 72 signals before 11:00; exits
  37 close < SMA, 23 SL, 12 trail). Sweep leaders all switch OFF the SL, trail and SMA exit (held to 15:15): until 15:00 ·
  1 apart · CE + PE · 1 % · RSI 3 → 133 trades, 49.6 %, +₹81.8 k, DD ₹34.7 k, worst −₹15.4 k (halves +₹68.8 k / +₹13.0 k);
  best net until 15:00 · 2 apart · all charts · NIFTY 0.05 % → 197, 47.2 %, +₹1.06 L, DD ₹52.7 k.

Tests: `tests/test_rsi_vwap_engine.py`.

## 🧱 CPR Stack Reversal backtest (`cpr_stack`, ⛏️ Mine, 2026-12-14)

The user: "three CPR touch each other / very near → good for reversal. Timeframe 5 min and 1 hour. Last 2 CPR any, current
CPR narrow. Check box: exclude if more than 3 touch / adjustment. SL SuperTrend." `Backtest/cpr_stack_engine.py` (pure), route
`POST /api/backtest/cpr-stack` (+1 rule, inventory 733; polled on `/backtest/triple-supertrend/status/<id>`), params row
`#cprStackParamsRow` (`cs*` ids, own Symbol = the 5 indices + every F&O future stock, filled from `/api/backtest/symbols` by
`_populateCsSymbolDropdown`; own Timeframe), JS `runCprStack` / `csPayload`, results through the multi-symbol ₹ view
with the 3 SuperTrend option columns (`summary.timeframe` + `pnl_basis 'option'`). **Backtest only.** Needs a restart to serve.
**The /backtest default selection from that day to 2026-12-20** (the user: "make this default"; the `selected` option in
`templates/backtest.html`, replacing 🧮 Index Contribution Top 5).

* **The timeframe picks the CPR (the user, same day)**: 5 min reads the DAILY CPRs, 1 hour the WEEKLY CPRs (`CPR_BY_TF`; the CPR
  box went). **Entry and exit are the symbol's own option**: CE for a BUY, PE for a SELL — ≈₹250 NIFTY / ≈₹500 BANKNIFTY, SENSEX,
  the ATM strike for the other indices and every stock (its listed lot; `_cs_lot` falls back to the NFO dump's lot, never 65 for a
  stock). Checked offline 2025-26: RELIANCE 5m 12 trades (lot 500), SBIN 6 (lot 750), HDFCBANK 3 (650); 1 hour × weekly almost never
  qualifies at narrow 0.15 % (a weekly CPR is far wider) — Find Best Params tries narrow 0.5 % too (`SWEEP_GRID`, 17,280 combos a timeframe).
* **1 hour / weekly is POSITIONAL (the user, same day)**: `tf_rule(timeframe)` = {cpr_period, positional}; on 1 hour no square-off,
  the trade is held across sessions until a 1-hour candle closes beyond SuperTrend (or the target), one at a time across days,
  'Still Open' at the data's end. Booked by `hilega_milega_engine.attach_positional_legs` (now with `cache_only`, default off) on an
  expiry at least `POSITIONAL_MIN_SESSIONS` (5) sessions away, rolled at expiry while still on — with 1, NIFTY 2026-02-23 bought the
  next day's weekly and lost 259 → 13. Offline 2022-26 the weekly stack is rare: NIFTY 1-3 trades, RELIANCE 1-2 (held up to 28 days);
  their far contracts were not in the option cache in market hours, so positional ₹ is not yet checked.
* **Entry = BREAKOUT (default since the same afternoon, the user's ADANIENT 1-hour chart of Oct 2020)**: on a day the stack
  qualifies, a candle CLOSING above both R1 (2P − prev low) and the previous period's high → BUY (CE); below both S1 and the previous
  low → SELL (PE); the candle before closed on the near side. 5 min = the daily R1/S1 and the previous DAY's high/low, 1 hour = the
  weekly R1/S1 and the previous WEEK's. Box **Entry** (`entry_rule` `break` | `reversal`, the first rule kept); touch tol is reversal
  only (the sweep runs tol 0 only under break). Positional (1 hour) may enter on the 15:15 candle (closes 15:30, `SESSION_CLOSE`).
  ADANIENT: the 29 Oct 2020 15:15 close 321.58 through R1 316.38 / PH 317.85 → held to 21 Dec, +108.8 — needs near ≥ 0.35 / narrow
  0.5 (weekly CPRs 0.31 % apart, 0.48 % wide), so the sweep's near adds 0.35 / 0.5 (8,640 combos a timeframe under break). Test
  `test_adanient_oct_2020_breakout_from_the_users_chart` (reads the Fyers store). Offline 2022-26 points, break vs reversal: NIFTY 5m
  40 tr 65 % +6.2 % vs 23 tr 43 % +0.6 %; NIFTY 1h (0.35/0.5) 10 tr +7.4 % vs −2.5 %; SBIN 5m +8.9 % vs +2.6 %; ADANIENT 5m −3.4 % vs
  +1.1 %. Few trades, in-sample.
* **No option candles → the underlying's price (same day, the user)**: a trade `attach_option_legs` / `attach_positional_legs`
  cannot price is booked on the stock's (index's) own points × lot (`priced_on='underlying'`, column badge STOCK / INDEX price),
  in BACKTEST and in Find Best Params (column Opt priced k / n; rows under 90 % option-priced still listed last). Before, they were
  dropped, and in market hours (cache only) the board came out empty but ★. **A run with no trades says why**
  (`explain_no_trades`: weeks / days stacked and what failed, or the looser Near / Narrow that would stack) — BACKTEST's
  `summary.no_trades`, the board's `no_trades` / `star_reason` in its meta line.
* **1 hour has its own thresholds (same day, the user: "1 hour weekly returns nothing")**: weekly CPRs are 5-10× wider and further
  apart — at the daily 0.1 / 0.15 % ADANIENSOL stacked on 1 of 363 weeks (2020-26) and no setting reached 8 trades. Picking 1 hour
  sets the page's Very near / Narrow below to 0.5 / 1.0 (`TF_PAGE_DEFAULTS`; the route accepts up to 5 %); the sweep walks
  `SWEEP_GRID_BY_TF['60minute']` (near 0.25-1.5, narrow 0.5-2.0), a weekly row needs `MIN_TRADES_BY_TF` 4 trades, and the board
  keeps 100 5-minute + 50 1-hour leaders. At 0.5 / 1.0, 2020-26: NIFTY 31 trades, RELIANCE 19, SBIN 16, ADANIENSOL 10.
* **Read here (the ask left them open, each a box)**: CPR from the period before; "touching" = today's and yesterday's zones, and yesterday's and the day before's, overlap or
  sit within `near_pct` 0.1 % of price; narrow = today's |TC − BC| ÷ P < `narrow_pct` **0.15 %** (the user: "a little bit more narrow" than the first 0.2 %); **Exclude if more than 3**
  (default on) = the CPR before the three touching too. **Reversal**: a candle coming from above (previous close above TC) trades
  into the zone (± `tol_pct`) and closes back above → BUY; mirror → SELL; with `st_agree` (default on) only while the close is on
  the SuperTrend's side. Entry at that close; out on a candle closing beyond SuperTrend(10, 3), optional R:R target on 1-minute
  bars, 15:15; 1 a day. RBI-window entries set aside (one per side per window). Booked on the ≈₹250 / ≈₹500 CE / PE (cache-only
  in market hours).
* **First run, NIFTY 2022-01-01 → 2026-12-11 (index points, offline)**: 70 of 1,226 sessions qualify (19 more dropped as "more
  than 3"). 5m: 27 trades, 48 % win, +259 pts, DD 300; cache-priced options 27 / 27, net +₹5.5 k, DD ₹21 k (1 lot). 1h: 17 trades,
  35 %, −1,018 pts (two ST stops −348 / −474). Weekly CPR: 15 sessions, 3-5 trades. Exclude off: 35 trades, +355 pts. In-sample, few trades.
  Narrow 0.2 → 0.15 → 0.1 %: qualifying days 70 → 55 → 35; 5m 27 / +259 → 23 / +175 → 13 / −122 pts; 1h loses at all three.
* **⚡ Find Best Params (same day)**: `POST /api/backtest/cpr-stack/optimise` (+1 rule, inventory 734; panel `#csOptimisePanel`, JS
  `runCsOptimise` / `renderCsBoard` / `applyCsRow`). The page's symbol, dates, CPR period, entry window, square-off and lots are the
  rule; `SWEEP_GRID` (near × narrow × exclude × tol × direction × ST side × ST 10/3 · 10/2 · 7/3 × R:R × trades a day = 13,824) on
  BOTH 5 min and 1 hour (`SWEEP_TIMEFRAMES`); `Prep` holds the candles / CPRs / SuperTrend lines once, `_walk` finds each day's
  signals and exits with numpy (same trades as the first loop: 27 / 27 on the old defaults); each unique trade priced on its option
  once (cache-only in market hours); Score on option ₹, ≥ `MIN_TRADES` 8, same trade sets one row (Same), < 90 % priced last; ★ =
  the page's settings. USE sets the Timeframe box too. Test: every sweep row = `run()` of its settings (60 random rows on real NIFTY
  too). ~2 min of CPU for 2022-26. **First board, NIFTY 2022-01-01 → 2026-12-12, cache-priced ≈₹250, 1 lot**: every leader is 5 min ·
  ST 7 / 3 · Exclude on; e.g. near 0.1 · narrow < 0.3 · tol 0.05 · SELL · ST side · 2 R → 33 trades, 63.6 %, +₹92.7 k, DD ₹6.4 k
  (halves +₹28 k / +₹65 k); best net (near 0.25 · narrow 0.3 · exclude off · both · no target) 221 trades, 43 %, +₹1.50 L, DD
  ₹47.6 k. In-sample, few trades — a 33-trade row is ~7 a year.
* **Find Best Params made fast (2026-12-15, the user: "very slow")**: OIL 2023-26 took 4 min 42 s. Two causes. (1) The walk redid every
  qualified day for all 15,840 combos: a `Prep` now keeps each day's signal candles (`_day_signals`) and each trade (`_trade_at`) once,
  22-33 s → ~2 s; `_walk` returns SHARED trades, so copy one before changing it (`run` does). (2) Breeze is paced at 1.5 requests a second
  and threads on one contract each asked for it: `cos._shared_read` (every backtest that prices through `_option_minutes_fetcher`) lets
  one ask and the rest wait, 388 → 223 requests on a cold OIL. A failed request is never shared. So a symbol priced before takes
  seconds; a NEW one still costs its distinct option sessions ÷ 1.5 a second (OIL ~2.5 min). The status now counts legs as they
  price. Old and new payloads of the sweep and both backtests were equal on OIL (cached options).

Tests: `tests/test_cpr_stack_engine.py`.

## 📅 NIFTY Monthly Double Calendar backtest (`double_calendar`, ⛏️ Mine, 2026-12-24)

From The Option School's video (youtube FHXnbL04CJc, one trade on a simulator, 1-19 Oct 2026). `Backtest/double_calendar_engine.py` (pure; the rule
and every reading are in its docstring), route `POST /api/backtest/double-calendar` (+1, inventory 747; runs on `_cr_start`, polled on
`/backtest/call-ratio/status/<id>`), params row `#doubleCalendarParamsRow` (`dc*` ids), JS `runDoubleCalendar`, results in the Call Ratio's panel plus
every leg. **Backtest only.** ₹50 an order, lot 65 throughout.

* **Rule**: first session of the month 09:30: SELL this month's 0.38-delta CE + 0.30-delta PE, BUY next month's CE 100 above + the same PE. +4 % of
  capital → book 2 of 5 lots; +6 % → out; a sold option at ≤ ₹20 → rolled 200 nearer, once a side, then that side closed. Capital ₹1 L a lot, his figure.
* **Not his rule**: getting out when a breakeven is crossed (`on_breach`). He keeps his to the paid course and names no stop. Not built: the weekly hedges he
  mentions, any VIX filter (he gives no number).
* **Checked on his month** (fixture of real bars): same strikes, breakevens 21,984 / 23,242 (his 21,984 / 23,244), part booked 12 Oct 09:30, target 19 Oct
  09:30, ₹30,361 before charges (his ₹30,371).
* **It does not earn over the years** (2019-01 → 2026-12, 5 lots on ₹5 L, after ₹50 an order, no slippage, held to the expiry day; 88 closed trades, 7 months skipped because ICICI has no
  price for the bought contract at the entry). His settings, read once a day: 46.6 % win, PF 0.89, **−₹1.15 L**, DD ₹2.76 L, worst −₹98 k (April 2025). His October was one of 19
  target months. Read every 5 minutes: 42 %, PF 1.14, +₹97 k, DD ₹1.63 L, and **zero** with 0.5 point of slippage a leg. Closing the ₹20 side instead of rolling it: PF 1.05,
  +₹40 k. A 4 % stop, no part booking, leaving the ₹20 option alone: PF 0.88-0.98. 51 of 88 trades end on a crossed breakeven, so that rule (mine) decides
  much of it; holding through was only part-priced and is not quoted. The upside swap he hints at (bought CE back to the sold strike) was tried and dropped: it
  moved the breakeven by almost nothing.
* **⚡ Find Best Params (same day)**: `POST /api/backtest/double-calendar/optimise` (+1, inventory 748), same status route, panel `#doubleCalendarOptimisePanel`, JS
  `runDcOptimise`. 52,488 settings (× 4 with the entry filters): `STRUCTURE_GRID` (entry day, both deltas, how far above the bought CE) × `EXIT_GRID` (read daily / 5 min, breakeven, ₹20 option, exit days before, stop,
  part, target); everything else is the page's. `score_entry` shares each stretch between two changes (`_State`) but changes the position through `_manage`, the
  backtest's own code, so a row = BACKTEST (tests, and 2,146 real figures compared, none different); ~0.2 s an entry day. Best 100 by Score + 50 by net, settings that book the same trades as one row,
  ★ Page = the form; a row needs 80 % of the months. Months are read newest first and stop at `_dc_sweep_budget` ICICI requests (1,000 in market hours, 3,500
  after; ~30 an entry day the first time, none after), then the board says how many months are left: ↻ goes further back. All of 2019-26 takes more than one press.
* **Capital needed (same day, the user)**: cards Capital Needed (highest margin + max drawdown) · Broker Margin · Return a Year, margin columns on each trade, Capital / Return a year on the
  board. No source keeps old margins, so it is TODAY'S rules at each month's NIFTY (`MARGIN`, `MARGIN_EXPIRY_DAY`, `locked`), fitted on Zerodha's margin calculator on 2026-12-24
  (0-10 % above its answers): 2 % of contract value a sold option + 1.2 % risk + net premium paid ≈ ₹1.04 L a lot at 25,320. **On the sold month's expiry day the bought month is
  no hedge: ~3× that** (read on SENSEX's expiry). 2019-26, 5 lots: ₹17.6 L held into expiry day (17 of 89 months), **₹8.3 L with Exit Sessions Before Expiry 1**, whose net was better too
  (−₹42 k against −₹1.15 L). **1 is the default since that afternoon** (the user; the video holds to expiry, 0); Find Best Params tries 0 / 1 / 5. Change the two constants when SEBI / NSE change the rules.
* **Entry filters (same afternoon, the user: "less profit, more worst trade and max drawdown … add best option or condition")**: boxes Volatility Sold ÷ Bought, Min (`min_iv_ratio` 0.98: this
  month's IV over next month's, from the trade's own four options) and India VIX, Min (`min_vix` 13); a month under either is `filtered`. On by default on the page and route (`PAGE_FILTERS`), off in
  the engine; VIX from the stored minutes (`_dc_vix`, 2020 on; no figure = trades). Find Best Params tries each on / off (209,952 settings; a filter only blanks months in `board`). Idea from ORATS' SPY
  calendar test (better when the near month is the dearer). 2022-26, all settings: profitable 82 → 99 %, median net ₹1.28 L → ₹2.37 L, DD ₹1.41 L → ₹75 k, worst −₹64 k → −₹43 k; page settings −₹3.6 k →
  +₹2.65 L. The ratio on 2019-21 (not used to choose it; breakeven exit only): DD lower in 6 of 6 strike choices, average trade up in 5. VIX was rarely under 13 then, so that one is barely tested. It drops ~half the months.
  Tried, no help: stops of 2-4 %, profit locks, time stops, leaving before the breakeven, a 20-day trend cap.
* **The board's leaders of 2022-26 still did not hold**: on 2020-21, 3 of 18 made money, median −₹96 k (#1 −₹1.9 L, 24 % win). What held in both, both filters on: first session · 0.45 / 0.30 / +200 · 5 min · exit on
  breakeven · target 4 % · leave (₹5.22 L, then +₹60 k), and 0.38 / 0.20 / +0 · hold · target 4 % (₹5.88 L, then +₹68 k). **The second is the page's default since that afternoon** (`PAGE_DEFAULTS`: form, route, ★ row; the engine's `DEFAULTS` stay the video's trade). Run the board from 2020, not 2022.
* `_last_day`: the shared `exit_day` counts a holiday just before an expiry as a session (25 Dec 2019, 27 Aug 2025), so a trade never closed. Mended here only;
  the Call Ratio (5 sessions before) still uses `exit_day` and may leave a session late in such months.
* **Its best rows did not hold** (the video's strikes, 648 exits, 2019-26 on saved prices): the 20 best of 2019-22 had a median +₹2.98 L there and **−₹65 k in 2023-26, 2 of 20
  positive** (0 of 20 with 0.5 point of slippage). Read the 1st half / 2nd half columns before using a row.
* **Breeze's row cap ate mornings (every user of `historical_option_range`: Call Ratio, ATM Straddle, this)**: 13 full sessions plus a few odd bars pass 1,000
  rows and the chunk's FIRST morning is dropped (2026-12-01 09:15-10:00 of the December contracts). `_lost_morning` asks for that one session again and keeps it
  under its own `:am:` key, since the slice cache never overwrites; ranges saved before are mended the next time they are read, one request each.

Tests: `tests/test_double_calendar_engine.py`, the last two in `tests/test_icici_data_service.py`.

## 🌙 Overnight Option Momentum backtest (`btst_momentum`, ⛏️ Mine, 2026-12-24)

From Sanket Thakar's video (Upsurge Club, youtube CBN8XJlk4Iw, Hindi). `Backtest/btst_momentum_engine.py` (pure), `service/btst_momentum_data.py`, route
`POST /api/backtest/btst-momentum` (+1, api 659, inventory 749; polled on `/backtest/triple-supertrend/status/<id>`), params row `#btstMomentumParamsRow` (`bm*` ids), JS
`runBtstMomentum`, results in the multi-symbol ₹ view (`isWcb`). **Backtest only.**

* **His rule**: 09:20, NIFTY weekly: the CE and the PE nearest ₹62.5 (each inside ₹50-75). Buy either when it is up 50 % on that price, any time that day (both may trade); stop 50 % under the buy; no
  target; sold 09:25 next session. Slippage 0.5 % each side.
* **Not in the video, my readings**: on expiry day next week's option (box: next / skip / same); the stop also works next morning, a gap fills at the open; one buy a side a day; bought until 15:25. The
  RBI blackout is not applied. 5-minute bars: the bar it was bought in stops it only by closing at / under the stop (3 trades unclear).
* **It matches his figures** (2019-02-11 → 2026-12-23, 1 lot of 65 throughout, ₹103 a trade, 1,892 of 1,942 days read): 1,359 trades, 41.6 % win, PF 1.29, +₹5.86 L, DD ₹50.7 k, worst −₹5.5 k; his 1,470, 43 %,
  ≈ ₹6.17 L, ≈ ₹46 k. By year ₹k: 49 · 96 · 93 · 123 · 51 · 101 · 68 · 6. His "617,000 %" is on ≈ ₹3,500, one option's price; the money needed is at least the drawdown.
* **Weak points**: the best 20 of ~1,360 trades made ₹4.35 L of the ₹5.9 L; 2026 is about zero and July-December lost ₹31 k. At 1 % slippage ₹5.05 L. CE only ₹3.57 L (2026 −₹40 k), PE only ₹2.34 L. Expiry-day
  buys (my reading) made ₹1.51 L of it; the other days ₹4.41 L, DD ₹67 k, 2026 −₹3 k.
* **Data**: whole contracts from ICICI at 5 minutes, saved for good (the full history took ~40 min and 3,500 requests, so the page settings now run from disk); 400 requests a run in market hours, 3,500 after. Days not read
  are left out and counted. The search for the strike starts from the last day's, so other settings ask for a few other strikes. 2019's 50 missing days need one more run.
* **⚡ Find Best Params (same day)**: `POST /api/backtest/btst-momentum/optimise` (+1, api 660, inventory 750), same status route, panel `#bmOptimisePanel`, JS `runBmOptimise` / `renderBmBoard`. 7,056 settings
  (`SWEEP_GRID`: rise × stop × sale time × buy until × CE / PE × expiry day) in ~1 s once the prices are read (~30 s); pick time, premium range, slippage and lots are the form's (another range is another
  option). A row = BACKTEST of its settings (tests, and 60 real rows). Best 100 by Score + 50 by net, a trade per 20 sessions at least; ★ = the form. USE fills the form and runs it. The strike each settled day chose is kept in
  `src/trading_app/.cache/btst_marks.json` (gitignored; only where the search starts), so a row without expiry days reads the same saved options.
* **The video's own settings are #2 of the board** (50 / 50 / 09:25: Score 9.9, all 1,942 days ₹6.06 L); selling at 09:30 is #1 on Score (10.1) with less net. **Leaders do not hold**: the best 20 of 2019-22 had a median −₹19 k in
  2023-26 (5 of 20 positive; page settings +₹2.31 L), the best 20 of 2019-23 −₹36 k after (2 of 20). They were mostly CE only. Selling after 09:45 is worse the later it is.
* **Two entry filters (same evening, the user: "increase net, win %, PF, score, decrease max drawdown and worst trade")**, not the video's: engine and route default off (`DEFAULTS`), the form opens with them on (`PAGE_FILTERS`).
  Asked once, when an option reaches its buy price, on NIFTY's last closed 5-minute bar; a filtered side is done for the day. `near_day_pct` 1: skip while NIFTY is still more than 1 % short of yesterday's high (CE) / low (PE).
  `avg5_pct` 0.5: skip while it is more than 0.5 % on the wrong side of its 5-day average (`service._index_days`). 1,940 days, 1 lot, off → on: 1,387 → 1,072 trades, 42.0 → 45.3 % win, ₹6.06 L → ₹7.50 L, PF 1.30 → 1.52, DD
  ₹50.7 k → ₹36.3 k, worst −₹5.5 k → −₹4.9 k, Score 10 → 18.7, last year ₹16 k → ₹66 k. Better in both halves, at every distance from 0.75 to 1.3 %, on 8-9 of 9 rise / stop pairs, and since 2023 on 98 % of ~6,800 settings (net).
  The first alone was already the best on 2019-22; the 5-day one was neutral there and helped after 2023, so trust it less.
  Tried, not kept: only the first side, a later first buy, VIX, gap, day range, 20 / 50-day average, prior range (helped a little), days to expiry, selling a loser at the close (much worse), breakeven / lock / trailing stops,
  targets 2-4×. Friday buys earn most (over the weekend), but alone they are 280 trades. The worst trades are overnight gaps through the stop: only a smaller position cuts those.
* **Capital ₹ / Return a year** on the board, and capital in the BACKTEST card: most premium open at once (`peak_premium`, BtCapitalNeeder's rule) + max drawdown: ≈ ₹49.7 k a lot. Find Best Params tries each filter on / off (28,224 settings, ~2 s after reading).
  Picked on 2019-22, the best 20 had 12 profitable in 2023-26 (median +₹7 k; the page settings +₹3.83 L).
* **SENSEX (same evening, the user)**: box **Index** (`bmSymbol`, `symbol`; `bme.INDEX`, `bmd.SINCE` / `EXCHANGE`, page `BM_INDEX`). Premium range ₹165-245 (mine: SENSEX ≈ 3.3 × NIFTY, so the same distance from
  the price and about the same ₹ a lot), 100-step strikes, lot 20, from 2024-05-27 (ICICI has none before). Its expiry days are `bmd.expiry_from`, equal to every contract with saved prices (Fri 3 Jan 2025 did expire; Tue 2 Sep 2025 did
  not exist); a contract is one 12-day request on BFO. 638 days, 1 lot: no filters 480 trades, 36 % win, PF 1.03, ₹22 k, DD ₹66 k; both filters 369, 40.7 %, PF 1.31, ₹1.74 L, DD ₹37.8 k, worst −₹5.3 k (NIFTY on the same dates: ₹1.28 L
  → ₹2.66 L, DD ₹36 k). Weaker than NIFTY, and too short to check a Find Best Params row on unseen years. ₹100-150 was read on 258 days only: no better there.
  `oi_momentum_data` readers now take a symbol / exchange (default NIFTY, unchanged). NIFTY's 1,072 trades came out identical.
* **Gaps**: a stop the open has passed is sold at that open; slippage is the same 0.5 % there. On NIFTY 30 of 1,072 trades are next-morning gap stops: 10 % slippage on those costs ₹8 k. The 09:25 sale is what is sensitive (728 trades):
  each extra 1 % there costs ~₹64 k.
* **VIX limit + sale at 15:25 (same night, the user: "find any online and try to find improvement … different logic for NIFTY and SENSEX")**, not the video's, engine / route off: `vix_rise_pct` (skip a buy while India VIX is more
  than that % over its average close of the 10 sessions before, last closed 5-minute bar; no stored VIX before 2020 = buys) opens at **5 on SENSEX, 0 on NIFTY** (`INDEX`, `BM_INDEX`); `book_pct` 150 on both (`PAGE_FILTERS`): an option that % over its buy at 15:25 is sold then.
  Page, before → after: NIFTY ₹7.50 L → ₹8.00 L, PF 1.52 → 1.55, DD ₹36.3 k and win 45.3 % unchanged (22 trades); SENSEX 366 → 270 trades, 41.0 → 44.4 % win, ₹1.82 L → ₹2.03 L, PF 1.33 → 1.52, DD ₹37.8 k → ₹34.8 k, Score 4.0 → 5.2. Worst trade unchanged on both.
  Judged on the average of 12 rise / stop pairs in NIFTY 2019-22, NIFTY 2023-26 and SENSEX. VIX 5: SENSEX better on 12 of 12 in both halves and from 1.02 to 1.06; NIFTY since 2023 mostly better, 2020-22 worse, so off there (at the page's own pair it reads ₹8.21 L, DD the same, Score 21.8).
  The 15:25 sale rests on 22 + 9 trades, and 2 NIFTY years of 8 got worse. On SENSEX's second half alone net fell (₹86.5 k → ₹71.8 k), Score level.
  Tried, not kept: selling at the close when the index closes weak, holding winners past 09:25 with a stop, half out, a second buy after a stop, option IV against realised, ADX, distance from the mark, first side only, no Thursday.
* **One-side rows are period luck**: average ₹ a trade, NIFTY 2020-22 CE 824 / PE 467, since May 2024 CE 139 / PE 972. The best 20 NIFTY rows of 2019-22 were all CE only: median +₹61 k in 2023-26, against ₹4.02 L for the page's settings. SENSEX's leaders are all PE only.
* Sweep now 112,896 settings, ~5 s after reading. Published studies (Muravyev & Ni; Pandey & Rao on NIFTY 2017-20): on average option BUYERS lose overnight, so this lives on the few big moves.
* **🧩 Combined, NIFTY + SENSEX (same night, the user)**: the header's button on this strategy → `static/js/backtest_btst_combined.js` (`BtstCombined`), the shared `BtGroupCombined` with its own table on top: each index alone and both as one
  account. No route. From opens on 27 May 2024 so both cover the same days. The form keeps a set of settings **for each index** (`window.BmSettings`; changing Index puts one away and brings the other back, start values the first time; lots, slippage and
  To are shared), and the popup runs both sets. Page settings to 24 Dec 2026: 650 trades, 43.7 %, ₹4.79 L, PF 1.51, DD ₹67.3 k, capital ₹93 k (= a separate count in Python). The two fall together (₹36.0 k + ₹34.8 k alone), so SENSEX adds
  size, not safety: Score 6.2 against NIFTY's 6.6. Tests: `tests/test_btst_combined.py`.
* **⚡ Optimize in that popup (same night, the user: "add optimize button", "run both the NIFTY and SENSEX Best params list")**: Find Best Params for each index on the popup's dates (`books` / `both_sides` / `extra_cost` on the optimise route: 60 + 30
  rows with their trades, ranked after the Slippage box), then every NIFTY row × every SENSEX row (8,100 pairs, exact, in the page). Tabs: Best pairs (Score, All-round, Balanced, net, return a year) · NIFTY Best Params · SENSEX Best Params. USE writes the
  settings into the form (`BmApply`; a list row changes its index only) and backtests them. "Only settings that buy CE and PE" is on by default. ~20 s.
  **It does not beat the page's settings on later months**: best pair chosen up to Feb 2025 / Aug 2025 / Feb 2026: Score 13.7 / 27.7 / 26.6 there, 6.0 / 1.6 / 0.2 after; the page's 4.7 / 2.2 / 1.1 after. The popup says so.
* **Its ⛏️ Mine entry was removed the same night (the user)**. The engine, routes, form and Find Best Params stay: the 🌙 Overnight Momentum group (its only place on /backtest now) and the live algo below run on
  them. /backtest opened on that group until 2026-12-25.

Tests: `tests/test_btst_momentum_engine.py`.

## ⏱️ 10-Min Range Breakout backtest (`range_break_ha`, ⛏️ Mine, 2026-12-25)

From Raj Arora's video (Upsurge Club, youtube 5IC1dhPCRHI, Hindi). `Backtest/range_break_ha_engine.py` (pure), routes `POST /api/backtest/range-break-ha{,/optimise}` (+2, api 668,
inventory 758; polled on `/backtest/triple-supertrend/status/<id>`), params row `#rangeBreakHaParamsRow` (`hrb*` ids), JS `runRangeBreakHa` / `runHrbOptimise` / `renderHrbBoard`, results in the
multi-symbol ₹ view (`isWcb`). **Backtest only.** It was the /backtest default for part of that day.

* **Rule**: range = first 10 minutes; first 5-minute Heikin-Ashi candle closing outside = signal candle; a 1-minute Heikin-Ashi candle closing past its end = confirmation; buy 0.04 % past
  that candle; stop at the signal candle's other end; at 1R stop to cost, 2R → 1R and so on. Bought as the stock's ATM CE / PE. A minute touching stop and target counts as the stop; a gap fills at the open.
* **Not in the video, my readings (boxes)**: which stocks (he has a shortlist by hand; here the 3 F&O stocks that opened furthest from yesterday's close, or My list), last entry 15:00, square-off 15:15, one trade
  a stock a day, no fixed target. Not built: half out at 1R, his course's extra filters.
* **His MUTHOOTFIN trade of 4 Nov 2026 matches**: signal 09:30, confirmed 09:43, bought 09:44, over 3R (a test, on the Fyers store).
* **On options it barely earns** (page settings, 2026, 1 lot, after ₹103 a trade): 414 of 515 trades priced, 39.6 % win, PF 1.11, +₹77 k, DD ₹1.72 L; Jan-Jun −₹84 k, Jul-Dec +₹1.61 L. **1 % of premium lost to the bid–offer gap a
  trade makes it about zero, 2 % a loss.** 2025 is mostly unread (ICICI).
* **On the stock's price** (1 lot, futures charges, no slippage, 2025-26): 1,042 trades, 41.6 %, PF 1.14, +₹4.42 L, DD ₹2.45 L. Every year 2018-26 positive, but with today's F&O list. Normal candles did better than Heikin-Ashi (PF
  1.24), and so did no confirmation (1.18).
* **Find Best Params**: 27,648 settings on the stock's price (~15 s), best 15 re-priced on options; a row = BACKTEST (tests, and on the page). Stock price: the best 20 of 2025 made money in 2026 in 18 cases, of 2026 in 2025 in 19, but
  no more than the page's settings did (median ₹2.25 L against ₹2.45 L; ₹1.37 L against ₹1.97 L). Option rows have 38-53 trades: too few to trust.
* **Lots** (`_hrb_lots`): the listed contracts first, then `_fno_lot_sizes` (today's list too since 25 Dec, see Shared helpers).

Tests: `tests/test_range_break_ha_engine.py`.

## ⚡ 1-Min Scalping, Option Selling backtest (`one_min_scalp`, ⛏️ Mine, 2026-12-25)

From Darshan Rathod's video (Lemonn, youtube qtcuykoG8h8, Hindi). `Backtest/one_min_scalp_engine.py` (pure; the rule and every reading are in its docstring), `service/one_min_scalp_data.py`,
routes `POST /api/backtest/one-min-scalp{,/optimise}` (+2, api 670, inventory 760; polled on `/backtest/triple-supertrend/status/<id>`), params row `#oneMinScalpParamsRow` (`msc*` ids), JS
`runOneMinScalp` / `runMscOptimise` / `renderMscBoard`, results in the multi-symbol ₹ view (`isWcb`, `MSC_OPTION_COLS`). **Backtest only.** **Its ⛏️ Mine entry was removed on 2026-12-27 (the user)**: it is
only in the ⚡ 1-Min Scalping group now (below).

* **Rule**: NIFTY 1-minute. Above SMA 200 with RSI 14 under 35 → SELL a PE; below it with RSI over 65 → SELL a CE; ADX over 15. Strike 100 in the money. Stop 10 %, target 40 %, stop to cost once 20 % is made.
  First sale 09:30, last 15:00, flat 15:24. Puts sold Fri / Mon / Tue and calls Mon / Tue use next week's expiry.
* **Not in the video, my readings (boxes)**: ADX length 14; sold at the open of the minute after the signal; one position at a time; sells again at the next candle that qualifies (`level`; `cross` waits for a new
  RSI cross); before September 2025 his expiry days are read as sessions left to the expiry (`video`; `weekday` = as spoken). Today's lot on every year. The card "CAGR" is net a year ÷ the Capital per Lot box
  (₹2 L, his figure), not compounded. RBI-window entries are set aside, as elsewhere.
* **Against his figures** (2023-01-01 → 2026-12-24, 1 lot of 65, his settings, no slippage; the last 5 days, on a weekly still listed, not in it): 1,543 trades, 34.8 % win, PF 1.14. Before brokerage ₹k by year 29 · 92 · 112 · 109, his 39 ·
  79 · 93 · 52: about the same size, not the same years. **After ₹103 a trade ₹1.83 L** (−10 · 54 · 72 · 68), DD ₹32 k, worst −₹3.6 k. PE alone ₹67 k, CE alone ₹1.11 L with DD ₹46 k.
* **Slippage decides it**: lost on each side, 0.1 % of the premium → ₹1.26 L, 0.25 % → ₹59 k, 0.5 % → −₹47 k. The page opens at 0, as the video says nothing. More than half the trades leave on a stop, bought back at market.
* **The first search (without the filters below)**: #1 CE only, new cross, ADX > 15, stop 20 %, target 60 %, cost at 20 %: 604 trades, 48.7 %, ₹1.99 L, DD ₹25 k, worst −₹7.0 k, Score 7.7 (page 4.0). **It does not choose better rows for unseen years**: the best 20 of
  2023-24 made money in 2025-26 in 19 cases but a median ₹35 k against ₹1.40 L for the page's settings; the best 20 of 2025-26 read on 2023-24: 17, ₹51 k against ₹43 k.
* **Data**: one ICICI request an option session (1-minute, saved for good). 2023-01-01 → 2026-12-24 (but for the running weekly) is saved for the page settings and the whole Find Best Params grid; 2019-22 is about a third saved. Another strike or expiry
  rule reads other options. Budget 400 requests a run in market hours, 3,500 after.
* **Five settings that are not the video's (2026-12-25, the user: "increase win %, net, Score, PF, return, decrease DD and worst trade")**: off in the engine and route (`DEFAULTS`), on when the form opens (`PAGE_FILTERS`).
  `trail_pct` 20 (stop at cost, then the lowest price + 20 % of the price sold at), `max_loss_pts` 50 (stop never further), `min_gap_pct` 0.05 (NIFTY that far from the SMA), `min_range` 0.5 (the day has moved half its 10-session
  average range), `cooldown` 15 (minutes after a trade that made nothing). 978 days 2023-26, 1 lot, off → on: 1,543 → 890 trades, win 34.8 → 43.4 %, ₹1.83 L → ₹2.16 L, PF 1.14 → 1.30, DD ₹32.1 k → ₹20.8 k, worst −₹3.6 k → −₹3.4 k,
  Score 4.0 → 9.0; at 0.25 % slippage ₹59 k → ₹1.46 L. Better in 2023-24, not in 2025-26 on net (₹1.40 L → ₹1.11 L; 2026 ₹68 k → ₹36 k), Score better in both; the 241 saved days of 2019-22 ₹77 k → ₹1.06 L. Chosen on the average of 10 settings, Score better on
  10, 9 and 8 of 10 in the three periods. The distance, range and trail do the work; the cooldown adds little here.
* **A steadier setting**: RSI 65 / 35, new cross, stop 20 %, no target, cost at 20 %, all five on: 793 trades, 55.7 %, ₹2.89 L, PF 1.37, DD ₹26.1 k, worst −₹3.4 k; every year 2019-26 positive, also at 0.25 % slippage (2019-22 partly read). Board row #59.
* Tried, no help in all three periods: VWAP / day-open / previous-close / 5-day / 600-minute average side, SMA slope, VIX level or rise (less net), candle ATR, gap, weekdays, days to expiry, later first or earlier last entry, trades a day,
  leaving on NIFTY crossing the SMA, time stops, an earlier square-off, stop on a closed candle, stops over 20 %. Not tried: a bought hedge (it would cut the margin, so raise the yearly return).
* **⚡ Find Best Params**: 51,840 settings (`SWEEP_GRID`) in ~7 s after reading, all exits of an entry walked at once with numpy (was 4,224 in ~15 s). Only days on which EVERY option any setting could sell is saved are used, so all rows share the same days; on those a
  row = BACKTEST (tests). A row needs one trade a week. **Its leaders still do not hold**: the best 20 of 2023-24 (the first 8 all PE only) made a median ₹29 k in 2025-26, 13 of 20 positive, against the page's ₹1.11 L; the best 20 of 2025-26 (the first 8 all CE only) ₹51 k in 2023-24, against ₹1.05 L.
* **Second round (2026-12-26, the user: more net, Score, PF, less DD and worst trade)**: `vix_mins` 8 (box Skip If VIX Is Up In: no sale while India VIX is higher than that many minutes before; minutes from the
  store, 2020 on, unknown = trades) and `PAGE_TIMES` (last sale 14:45, out 15:28). Both open on the page; engine / route default to the video's. Box **Settings** (`mscPreset`, page only): With extra filters · Best of the
  search · As in the video · Your own. 2020-01-01 → 2026-12-24 (1,723 days, 1 lot, no slippage), video → yesterday's page → now: 2,673 → 1,556 → 1,172 trades, win 33.5 → 41.7 → 43.2 %, ₹1.84 L → ₹3.25 L → ₹3.86 L, PF 1.08 → 1.26 →
  1.42, DD ₹1.07 L → ₹32.6 k → ₹18.9 k, worst −₹4.5 k → −₹4.6 k → −₹3.4 k, Score 1.2 → 8.3 → 17.7, every year positive. At 0.25 % slippage −₹35 k → ₹2.11 L → ₹3.06 L.
  VIX: every value 5-15 min beat no filter on Score; most of the gain is in 2020-22 and 2024, 2025 got worse (₹82 k → ₹62 k). 8 was chosen with all years in view.
* **Best of the search** = board #1 of 2020-26 (103,680 settings, ~25 s): ADX any, new cross, stop 15 %, target 40 %, cost at 15 %, no SMA distance: 1,369 trades, 48.9 %, ₹4.58 L, PF 1.40, DD ₹19.0 k, Score 23.5; ₹3.55 L at 0.25 % slippage. Its
  neighbours score 15-20. **The search still does not beat the page on other years**: best 20 of 2020-23 read on 2024-26: 20 of 20 positive, median ₹74 k against ₹2.21 L; best 20 of 2024-26 on 2020-23: 20 of 20, ₹1.57 L against ₹1.65 L.
* Tried in the second round, no steady help in 2020-22, 2023-24 and 2025-26 alike: option spikes, option against its day average, premium or time-value bands, day loss / profit limits, trades a day, taking profit on RSI, leaving when NIFTY
  crosses the SMA, letting losers go late, stepped trails, both positions together, a weekday, 600 / 1,500-minute average side, half of the day's range, VIX against its 10-day average, PE and CE with separate settings.
  Strike and expiry (2023-26, 91-99 % of the days saved): ATM falls less but earns less, 200 in the money earns more only in 2025-26 with a larger DD, always this / next week no better in both halves. Kept: 100 in the money, the video's expiry days.
* **Index box: NIFTY · SENSEX · Both (2026-12-26, third round)**: `symbol` (default NIFTY). Distances stay in NIFTY points; `INDEX` turns them into SENSEX's (strike distance × 3 on 100-point strikes, max loss × 3.3), lot 20, from 27 May
  2024, same rule for the expiry by sessions left. `BOTH` = two books of one position each on one account, capital counted twice, trades in day order. A SENSEX contract carries its index as a 4th field, which `Reader` sends to BFO.
  **A test the filters were not chosen on**: 2024-05-27 → 2026-12-23, 1 lot each, no slippage: SENSEX with the page's settings 455 trades, 44.8 %, ₹2.04 L, PF 1.54, DD ₹23.5 k (video's settings ₹1.38 L, 1.17, ₹36.3 k; NIFTY same days ₹1.77 L, 1.45,
  ₹18.7 k); Both ₹3.81 L, PF 1.49, DD ₹35.1 k, ₹2.95 L at 0.25 % slippage. The VIX filter helped there too (off: ₹1.78 L, PF 1.37); Min Day Range did not (off: ₹2.38 L). **Best of the search did worse there** (₹1.37 L, PF 1.28): fitted to NIFTY.
  Find Best Params on SENSEX still has ~730 option sessions to ask ICICI for.
* Third round, tried on NIFTY 2020-26 and not kept: waiting for a turn, for RSI to come back or for a close past the signal candle, limit sales 1-5 % higher, delays, 5 / 15 / 75-minute EMA side or slope, realised against implied volatility, weekly loss limits,
  gap, yesterday's range, VIX level, VWAP / day open / previous close side, max ADX, fast-move skip, days to expiry, part exits, other SMA / RSI lengths. Two lots with two stops (10 / 20 %) looked better in every period until the extra order was charged.
* **Action box: Sell · Buy · Sell + Buy (2026-12-26 evening, the user)**: `action` (default sell). Buy takes the same signal with the other option, 100 in the money (above the SMA a CE, below it a PE); exits are the same percentages the other way round, through
  `mirrored` bars (prices negated) in the one `exit_of`, so selling is unchanged. `side` 'pe' / 'ce' = above / below the SMA whichever action. Both = a book each. Capital: the margin box for a sale, the dearest premium paid for a purchase (`_msc_capital`). Find Best
  Params follows the box; Both gives selling and buying rows half the board each. **Buying is clearly weaker**, 2020-01-01 → 2026-12-23, page settings, 1 lot, sell / buy / both: NIFTY ₹3.86 L / ₹1.66 L / ₹5.51 L, PF 1.42 / 1.16 / 1.28, DD ₹18.9 k / ₹38.8 k / ₹52.9 k, Score
  17.7 / 3.3 / 8.5; at 0.25 % slippage ₹3.06 L / ₹76 k / ₹3.82 L. SENSEX from May 2024 ₹2.00 L / ₹3 k / ₹2.03 L. The video's own settings lose ₹1.82 L bought. Judged on already-saved days only, everything looked worse: those are the choppy days (both options had been sold), not a fair sample.
* **🧩 Combined, NIFTY + SENSEX Best Params (2026-12-26 night, the user)**: the header's button on this strategy → `static/js/backtest_msc_combined.js` (`MscCombined`), a popup of its own on `backtest_btst_combined.js`'s figures and pair search and the shared
  `BtCombinedReport`. Opening it runs Find Best Params for both (kept in `BtCache` as `msccomb|v1|<body>` once 98 % of the days are read; raise v1 when the same body means something else; ↻ runs again), from 27 May 2024, on the form's other boxes; Action and Slippage % are
  its own. Every row of both boards (60 by Score + 30 by net each, and ★ the page's) has a tick box; the ticked ones are one account. ⚡ Optimize: every NIFTY row × every SENSEX row, or one alone, best 5 by five picks; "both sides" only by default. USE fills the form (`MscForm`).
  Route `books: true` → `sales` + each row's flat `book` (`ose.sweep`). First run, sell, 1 lot, no slippage: ★ both ₹3.84 L, DD ₹36.0 k, Score 9.5; best pair ₹7.13 L, DD ₹40.5 k, 18.8 (chosen on the same days). Tests: `tests/test_msc_combined.py`.
* A SENSEX option request without `exchange='BFO'` answers "nothing", and that is saved for good as no prices.

Tests: `tests/test_one_min_scalp_engine.py`.

## ⚡ 1-Min Scalping live algo (/algo → Selling, 2026-12-26)

The pair the user ticked in the 🧩 Combined popup (⭐ Best score #5: NIFTY #61 + SENSEX #55), live. **Sells weekly options with no hedge. Paper by default; the live order path has only met a
made-up broker.** `service/one_min_scalp_set.py` holds the two rows. NIFTY: RSI 60 / 40 new cross, ADX > 15, stop 20 %, no target, cost at 15 % then 20 % trail, 0.05 % off the SMA, half the usual day range. SENSEX: the
same RSI, target 60 %, cost at 20 %, 15 minutes after a loss. Both 09:30-14:45, flat **15:24** (the ticked rows said 15:28).

* `algo/one_min_scalp/one_min_scalp_algo.py` = the rule over **Stock Option's order code**, which since that day works in either direction (`OPENS` / `CLOSES` / `PRODUCT` / `CLOSE_CUSHION`, `_sign`; `held` is negative
  for a short): **a change to `_trade` / `_flatten` / `_reconcile` / `_book` there changes three algos**. Routes `/api/algo/one-min-scalp/{status,settings,history,start,stop,square-off}` (+6, api 676, inventory 766), jobs
  `one_min_scalp_start|watchdog`, startup recovery. State `one_min_scalp_state.json` (ignored), trades `one_min_scalp_trades_history.json` (**to be tracked**).
* Env: `SCP_MODE` `SCP_ENABLED` `SCP_LOTS` (paper); `BROKER_<i>_SCP_ACTIVE|LOTS`, zerodha only. Live = `SCP_MODE=live` AND such an account. Read at each entry.
* **MIS, not NRML**: Simple Trader buys options as NRML at the same account, and the broker would net the two. Zerodha closes MIS options itself from about 15:25, hence 15:24. That is the only thing that closes a short
  when this app is down: **nothing rests at the broker**.
* A signal is read once at each minute's close; one read more than 50 s late is missed. A too-wide quote is asked again until then. The stop is watched each second or two and again on each closed minute (`level_now` = the
  backtest's `exit_of`, a test). A buy-back is a LIMIT 1 % over the offer and retries until flat, with no price limit; it never buys more than the broker's net.
* 📅 Events blocks it (group `scp`). In 🧪 Backtest and Combined; not in 💰 Capital (margin), ⚖ Compare, the evening check or 🧾 Brokers (the tab has its own accounts).
* **/backtest group ⚡ 1-Min Scalping** (after 🌙, same day, the user): the two rows (`window.MSC_LIVE`, options `data-msc-row`, `MscLiveRow` fills the form). **The strategy's only place since 27 Dec, when the user had its
  ⛏️ Mine entry removed** (and what /backtest opened on until 2027-01-02); engine, routes, form and Find Best Params stay. 🧩 Combined there = the live tab's 🧪 Backtest popup (`algoBacktestOpen('scp')`, from 27 May 2024): 1,632 trades, ₹6,63,206, DD ₹46.2 k. The Best Params popup (`MscCombined`) opens from **🧩 NIFTY + SENSEX** beside Recalculate on the board.
* **Replayed on saved prices** (`tests/one_min_scalp_replay.py`, 44 days): 62 of 63 trades had the backtest's entry, option and reason. Points were lower: stops fill past their level. The other trade was an option without a price yet.
* 1 lot each, 27 May 2024 → Dec 2026, out at 15:24, after brokerage: NIFTY 731 trades ₹2.99 L, DD ₹28.9 k; SENSEX 901, ₹3.64 L, DD ₹40.7 k. **No slippage in it**: with 0.5 % lost on each side the pair made ≈ ₹4.5 L instead of ₹7.1 L (at
  15:28). Chosen on those same days.

Tests: `tests/test_one_min_scalp_algo.py`.

## 🌙 Overnight Momentum live algo (/algo → Option, 2026-12-24)

The pair the user ticked in 🧩 Combined — NIFTY + SENSEX → ⚡ Optimize (All-round #2), live. **Paper by default; the live order path has only met a
made-up broker.** `service/overnight_momentum_set.py` holds the two rows (one source for the thread, the tab, 🧪 Backtest and the /backtest group);
NIFTY: up 50 %, sold 09:20, no trade on expiry day; SENSEX: up 20 %, sold 11:15, next week's option on expiry day; both: stop 50 %, bought until 10:30, filters 1 / 0.5 / VIX 5, 15:25 sale at +150 %.

* `algo/overnight_momentum/overnight_momentum_algo.py` = the rule over **Stock Option's order code** (a subclass: a change to `_trade` / `_resolve` / `_flatten` / `_reconcile` there
  changes this one). Routes `/api/algo/overnight-momentum/{status,settings,history,start,stop,square-off}` (+6, api 666, inventory 756), jobs `overnight_momentum_start|watchdog`, startup
  recovery. State `overnight_momentum_state.json` (ignored), trades `overnight_momentum_trades_history.json` (**to be tracked**).
* Env: `OVN_MODE` `OVN_ENABLED` `OVN_LOTS` (paper); `BROKER_<i>_OVN_ACTIVE|LOTS`, zerodha only. Live = `OVN_MODE=live` AND such an account. Read at each entry. NRML, LIMIT.
* The tab has the Simple Trader tabs' layout (same evening, the user): list, header, 📜 Rule / 🧾 Brokers popups, Today, Trade History. `templates/algo_overnight.html` + `algo_overnight.js` draw it
  themselves; its list rows carry `data-ovn` (algo_rail.js → `_ovnShow`). Its 🧾 Brokers popup (and ⚡ 1-Min Scalping's) is the chassis tabs' card, `StratBrokers.card` (31 Dec). Today also lists watched and filtered sides, and an open trade's Sell now.
* 09:20:02 picks the options on the 09:19 minute's close (as the backtest), from Zerodha's candles. Prices each second; each closed minute's high / low is read too, so a touch between
  polls counts. A rise found > 120 s late, or a price > 30 % past the buy price, is missed. **A filter that cannot be read blocks the buy** (the backtest lets it pass).
* The stop is `sl_pct` under the BUY PRICE (as the backtest), not under the fill. Nothing rests at the broker.
* 📅 Events blocks it (group `ovn`, switch there); its backtest does not. In 💰 Capital since 2026-12-25; not in ⚖ Compare, the evening check or 🧾 Brokers (the tab has its own accounts).
* **Replayed on saved prices** (`tests/overnight_replay.py`, 5-minute bars opened into minutes, a poll every 15 s): the 217 trades replayed with the final rule left at the backtest's reason and day but for 2 buys
  gone past 30 % and 2 sales (the 15:25 mark missed by a point or two). Points were lower than the backtest's before slippage: fast rises are bought above the level.
* **/backtest group 🌙 Overnight Momentum** (after 📈): the two rows (`window.BM_LIVE`, options `data-bm-row`). Picking one fills the form for both indexes (`BmLiveRow`), so 🧩 Combined runs this
  pair.
* Chosen on the past: pairs picked this way on earlier months scored 13.7 / 27.7 / 26.6 there and 6.0 / 1.6 / 0.2 after.

Tests: `tests/test_overnight_momentum_algo.py`, `tests/test_algo_overnight_page.py`.

## 🧱 Renko SuperTrend backtest (`renko_supertrend`, 🧪 Testing, 2026-12-20)

The user asked for a backtest of SuperTrend on Renko bricks, read on the candlestick chart. `Backtest/renko_supertrend_engine.py` (pure), routes
`POST /api/backtest/renko-supertrend{,/optimise}` (+2, inventory 745; polled on `/backtest/triple-supertrend/status/<id>`), params row
`#renkoStParamsRow` (`rs*` ids), JS `runRenkoSt` / `runRsOptimise` / `renderRsBoard`, results in the multi-symbol ₹ view (`isWcb`). **Backtest only.** **The /backtest default
selection 2026-12-20 → 24 and again since 2027-01-02** (the user: "make this default"; the two `selected` options in `templates/backtest.html`, replacing 🧱 CPR Stack).

* **Bricks come from candle closes** (1 / 3 / 5 min), size = % of the PREVIOUS session's close (or points), two bricks to turn, running on across
  sessions. SuperTrend runs on the bricks. **Fills are the candle's close, never the brick's level** (what makes Renko-chart backtests look too good).
* Entry: SuperTrend flip, or also a pullback (bricks turning back to the trend's colour). Exit: flip, N bricks against, target in bricks (1-minute
  touch), premium SL %, square-off. A flip may close one trade and open the opposite at the same close.
* A trade with no option candles is LEFT OUT and counted (not booked on the index, unlike CPR Stack). Saved candles first, then the newest from ICICI.
* **Entry filters (same day, the user: "increase the Score and PF")**, boxes, off by default; a skipped signal takes no slot: **Yesterday's range**
  (`day_range`: close beyond the previous session's high / low), **Max ADX** (`max_adx`: ADX(14) on 5-minute candles), **5-day stretch** (`fresh`:
  yesterday closed on the other side of its 5-day EMA). Range raised PF on 5m, 3m and 15m settings in 2020-23 AND 2024-26; ADX < 25 nearly so. Tried, no
  help: VWAP, day open, EMA 20 / 50 / 200, 1-hour trend, VIX, gap, time of day.
* **Profit lock (same day, the user: "increase net and win %, reduce max DD and worst trade")**: boxes **Lock when up %** / **Lock at %** (`be_pct` /
  `lock_pct`, 0 = off): once a 1-minute bar's high puts the option that % over its fill, the stop rests `lock_pct` % over the fill from the NEXT bar (exit
  `Profit lock`). New keywords on `_premium_stop` / `legs_at` / `attach_option_legs`, default off, so every other caller is unchanged; `alt_exits` takes
  (sl, target, be, lock) too. Average of 8 settings, SL 25 alone → 25 + 20/3: win 46 → 56 %, DD ₹45 k → ₹37 k, Score 2020-23 5.5 → 8.2, 2024-26 4.3 → 5.8, net
  the same. Not on every setting (3m 0.5 % and 5m 0.4 % range + stretch got worse). Tried, no help: premium targets, stepped trails, time stops, and
  as entry filters RSI, MACD, 15m slope, Choppiness, efficiency ratio, ATR expansion, Bollinger, BANKNIFTY agreeing, VIX change, weekday, cut-off times.
* **Find Best Params**: 40,320 settings × 3 timeframes on index points less 0.01 %; best 15 of each (at most `FAMILY` 3 that differ only in exit / trades
  a day) priced on options, each with `PREMIUM_EXITS` (SL 25 / 30 / 35, with and without the lock; every board row has a stop) and the page's own, ranked on Score.
  A row needs a trade per ten sessions (≥ 30).
* **Brick start (`shift` 0-4, 2026-12-20, the user: "Yes, do it")**: bricks stand on one another from the first candle read, so another first day or a few
  dropped candles shifts every later one (same settings from 8 first days: Score 4.8-16.7). `shift` starts them that many fifths of a brick above the first close
  (box **Brick start**, default 1 of 5 = as before). Find Best Params walks all five (`SHIFTS`), shortlists (15 a timeframe) and ranks on the MIDDLE Score, shows
  that start's own figures (USE sets it, so board = BACKTEST) plus **Score low–high** and **Net low ₹**. ~3 min with cached prices (was ~1). 2020-01-01 → 2026-12-18: #1 5m
  0.4 % 7/2 pullback, ADX < 25, SL 25, lock 20 → 3: Score 19.2 (8.5-20.9), 214 trades, 60.3 %, ₹3.34 L (low ₹2.53 L), DD ₹21.0 k; all 45 rows net positive at all five starts.
  **It does not pick better rows for unseen years**: picked on 2020-23 and read on 2024-26 at all five starts (₹100 slippage), its top 10 had a median Score of −0.3, the old one-start
  ranking's 3.7 (its leaders were 5 near-copies of a 1m 0.3 % BUY setting that failed). It removes start luck, not period luck. Figures above this line are from one start.
* **Majority of 5 brick sets (`vote`, 2026-12-20, the user: "increase net and win %, reduce max DD and worst trade")**: five sets of bricks a fifth of a brick apart; SuperTrend side,
  last colour and run are each the middle of the five (`Prep.state` / `_one`), and `shift` then moves all five by 25ths. Box **Bricks** (`rsVote`, page default on; engine and
  route default off, so an old saved row keeps one set); Find Best Params always votes. 11 settings, ₹100 slippage, one set → vote: Score 7.5 → 9.4, win 56.0 → 57.1 %, net ₹2.61 L → ₹2.93 L,
  DD ₹49 k → ₹45 k (two got worse: 3m 0.2 %, 1m 0.4 % 10/2). Picked on 2020-23, read on 2024-26: top 10 Score 3.7, PF 1.93, all profitable (middle ranking without the vote −0.3, 38 %).
  2020-01-01 → 2026-12-18, no slippage: #1 5m 0.4 % 7/2 pullback, 2 bricks against, ADX < 25, SL 25, lock 20 → 3: Score 23.6 (17.8-28.9), 212 trades, 61.8 %, ₹3.60 L, DD ₹18.8 k, worst
  −₹4.8 k (unchanged: the 25 % stop sets it); 2023 lost ₹10.7 k, and 2025-26 made ₹25-28 k a year against ₹96-109 k in 2020-21. ~4.5 min a board. Tried on top, no help: a slower Renko
  trend (0.4 / 0.8 / 1.0 % bricks), 4 or 5 of 5 agreeing, two bricks in a row, ±10 / 20 % brick sizes agreeing (PF up, net and Score down).
* **Board = BACKTEST on a stock (2026-12-20, the user's ABB board)**: the board fetched only 800 option legs, newest first, so row #1 was scored on 31 of its 76 trades; its BACKTEST fetched
  the rest and read otherwise. Now `_rs_price` fetches up to `_sc_option_leg_cap()` (3,000 after hours, 300 in market hours, as BACKTEST), whole rows first (`order`), and asks only
  for legs never read: `attach_option_legs` returns `info['not_cached']`, so a leg ICICI has nothing for is not asked again on every run. A row with legs still to fetch (`pending`) is marked ⏳
  and listed last, then one with under `min_trades` priced, then one under 90 %. Trades reads "31 of 76". A stock's first board can take 10+ minutes (Breeze 1.5 requests a second).
* **1 minute removed (2026-12-20 evening, the user)**: form, route (400) and Find Best Params are 3 and 5 min only; 1m rows named in this section are from before.
* **A stock starts where its option prices do (2026-12-20, the user: "loading long time")**: ICICI has a stock's expired options only from some month on (360ONE July 2025, RELIANCE Oct 2024,
  ADANIENSOL Dec 2024, BSE / MOTHERSON June 2025, ABB 2023), and 360ONE 2020-26 was asking it for years it has nothing for, at 90 requests a minute (20 min, 6,655 legs still left).
  `cos.stock_options_since` finds the month from the saved sessions, else ≤ ~32 ATM reads (kept in the slice cache); BACKTEST and the board then start there (`_rs_open`, candles re-read from
  that day so bricks are the same when USE sends it as the start). A stock's board is 8 rows a timeframe and ≤ 900 requests (trades sharing a contract-day count once); the rest are ⏳.
  The loader names the minutes. 360ONE after it: ~290 requests left of the 9,000 legs. Only Renko uses it; other stock backtests (CPR Stack) still ask for the empty years once.
* **Columns Capital ₹ / Return a year (2026-12-20)**: `BtCapitalNeeder` + `BtYearReturn` on each row's `book`, so they equal the 🧩 popup's 💰 panel.
* **🧩 Combined and 🔖 Saved take the board's rows (same day)**: every row carries its `book`; `applyRsRow` is USE for both. Rows #14 + #22 + #49 together:
  865 trades, 63.1 %, PF 1.71, ₹7.13 L, DD ₹31.9 k, worst −₹5.3 k, capital ≈ ₹80.6 k; at ₹100 slippage ₹6.27 L, DD ₹33.1 k (in-sample, the pick of a search).
  Sets chosen on 2020-23 alone, read on 2024-26 at ₹100 slippage: Score 4.2-5.7 for 4 rows against 1.4-3.5 for the rows alone. Tried on 12 settings, no help: daily loss /
  goal limits, stop after N losses a day, waits after a loss, pausing after a losing run, entry hours; the signal candle's body > 20 % helped 7 of 12, not built.
* **NIFTY 2020-01-01 → 2026-12-18** (cache-priced, 1 lot, after brokerage, NO slippage): #1 5m 0.1 % 10/2 pullback BUY, 3 a day, ADX < 25, SL 25, lock 15 → 3: 928
  trades, 56.9 %, PF 1.45, ₹4.55 L, DD ₹31.3 k, worst −₹4.5 k, Score 16.5. #3 both sides: 1,887, 57.2 %, ₹7.57 L, DD ₹55.4 k. #6 0.4 % 10/1.5, lock 20 → 3: 216,
  59.7 %, PF 1.90, ₹2.71 L, DD ₹21.8 k, worst −₹5.2 k. Before the lock #1 was #6's entry with no stop: 52.8 %, ₹3.32 L, DD ₹27.6 k, worst −₹15.4 k, Score 12.7.
  In-sample: filters and lock were chosen with 2024-26 in view. Page defaults: PF 1.01.

* **🏆 All symbols popup (same day, the user: "best 5 params of all the symbols")**: button beside Find Best Params → `static/js/renko_all_symbols.js`, route
  `GET|POST /api/backtest/renko-supertrend/all` (+1, api 656, inventory 746), `service/renko_all_symbols.py`; one JSON a symbol in `.cache/renko_scan/` (gitignored), `est/` and `real/`.
  A real result replaces the estimate. 2020-01-01 → today, 1 lot; `ras.best` puts different settings before near-copies. USE fills the form and runs BACKTEST.
  **≈ estimate**: `scripts/renko_scan.py`, its own process (6 workers, nice 10, saved candles only, no broker or request, ~3 h for 216 symbols): option points = 0.42 × the symbol's,
  never below −25 % of a guessed premium. A rough ranking, not a result: NIFTY #1 read ≈ ₹2.19 L against ₹3.60 L in BACKTEST. ▶ Scan skips symbols scanned in the last 7 days (Shift-click: all).
  **Real prices**: every Find Best Params saves its best 5 (`_rs_board`), and 💰 Get real prices runs the boards one by one inside the app (indices, then best estimate first; 5 rows a
  timeframe; ≤ 900 requests a symbol, index too; no limit of ours over a run, at any hour (the user, twice; the last one, 3,000 before a session, went 2026-12-22): it ends when ICICI refuses, `icici.history_refused`; never-run symbols before unfinished ones). The popup shows the step and requests as they go; Stop ends it inside a symbol (`_RsQueueStop`, 2026-12-21: it once ran a whole index silently). All stocks take weeks. ▶ Scan does not run 09:14-15:45 on a trading day.
  **💰 runs in market hours too (2026-12-23, the user: the live algos do not read ICICI — they do only when Fyers and Zerodha both fail)**. In them it reads up to the day before and leaves a contract still trading
  for a later run (`_rs_price`, ⏳: those prices come from Zerodha, whose requests live orders wait on), and at every hour its search runs in a process of its own (`ras.walk_apart` → `scripts/renko_walk.py` → `rse.board_walk`;
  ABB: 81 s of CPU → 0.05 s inside the live app, same answer). Reading candles and pricing saved options still run in the app. A restart ends 💰 (press it again), not the scan.
  **Rows per symbol 5 / 10 / 15 / 20 (2026-12-22, the user; box `raPer`, default 5)**: up to `ras.TOP` 20 rows are kept a symbol (10 a timeframe in 💰, still ≤ 900 requests), each with its `pick` (different settings before near-copies);
  `?show=N` sends the N lowest picks and their trades, so the 10 are the 5 and five more. A result searched for fewer (`depth` < 20; all made before that day keep 5) is made again by 💰 (after the symbols with none) and ▶ Scan. Changing it ticks every row and drops the ⚡ sets. 20 for all 216 symbols:
  4,170 rows, ~15 s to load, ~8 s a redraw, ⚡ ~1.5 min.
  While a job runs the popup polls `?status=1` (progress only) every 5 s and never redraws the list: new results wait behind **↻ Show N new results** and come in when the jobs end. ▶ Scan leaves out symbols with real prices (Shift-click: all).
  **🔄 Recalculate 20 rows (same day, temporary)**: one button (`action: recalc`) for the symbols still on 5 rows (`ras.shallow`): real ones through 💰's queue (`_rs_queue['short']`; a
  running 💰 switches to them after its symbol), estimates through the scan. It hides when none is left; then it can be deleted.
  **⏱ Time left for 💰 (2026-12-24)**: worked out in the page (`realLeft`) from when the last 20 real results were made (~9 min a symbol); gaps over 30 min are left out.
  **Symbol blocks (2026-12-23, the user)**: the list is one line a symbol (row count, its #1's Score / net / win %), closed on every opening; ▸ Expand all / ▾ Collapse all is one button. Closed rows are not drawn, but still count, tick and are searched.
  **Tick boxes + one book (2026-12-21, the user)**: every row starts ticked (header box = the whole list, one a symbol, one a row); above the list the ticked rows the filters show, merged:
  the 🧩 popups' own `BtCombinedCapital` + `BtCombinedReport` (new `maxLines`: the chart draws its 10 biggest rows). Trades are filed apart, `.cache/renko_scan/books/<est|real>/` (36 MB), by `ras.save(…, books)`,
  read with `GET …/all?books=ABB,OIL` and used only when their `at` is the result's; a real result without them is run again by 💰. `scripts/renko_scan.py books` adds missing estimated ones (~2 min).
  All rows ticked = 5 near-alike rows a symbol, ~290 positions open at once, 9 in 10 of them estimates: not a book to trade.
  **⚡ Optimize there (2026-12-21, the user: "one stock only one checkbox")**: `BtCombSearch` over every profitable row the list shows (its filters and Slippage apply, ticks do not) with `group` = the symbol, a new
  option: a set never holds two rows of one group (no `group` = the search as before, answers identical). Best 5 of 🏆 All-round (`BtAllRound`, moved out of `groupCombined`), 🎯, ⭐, 💰, 🗓; 🏆 #1 is ticked (`on`), kept in
  `BtCache` as `renkoall|v1`. 1,050 rows, 28 s. A short history (real stock prices start 2024+) keeps every month positive more easily, so 🏆 leans to few-symbol sets. Test: `test_combined_search_groups.py`.
  `rse._supertrend` is the shared SuperTrend on plain floats, number for number (a test): the search takes ~40 % less CPU.

Tests: `tests/test_renko_supertrend_engine.py`, `tests/test_renko_all_symbols.py`.

## 🔖 Saved list on /backtest — kept on the server (2026-12-15)

The user: "yesterday I saved so many strategies but now it's gone". The rows lived only in localStorage, which belongs to one
address in one browser (`localhost:5000` ≠ `127.0.0.1:5000`; a private window's is thrown away). Now `GET|POST /api/backtest/saved`
(+1 rule, inventory 735) → `service/saved_strategies.py` → **`app/utils/bt_saved_strategies.json`, to be tracked** (a branch switch
must not delete it), per user. localStorage is only that address's copy: on page load, on every ☆ / ✕ and on opening 🔖 Saved
the page posts its whole copy and takes the merged list back, so rows left in another address or browser are added when it next
opens /backtest. Removals are remembered (`removed`, key → time), so a stale copy cannot bring a row back; saving it again can.
One bad row refuses the whole request (the page replaces its copy with the answer); an unreadable file raises and is never
overwritten. With the server not answering the row stays in the browser, says so, and goes up on the next sync.
**One row per settings (2026-12-16)**: CPR Stack and Straddle keys end in the To date, so saving a row again on a later day added a twin
(53 removed that day). `BtSaved.toggle` now drops the row(s) equal but for the To date and records them as removed; From still tells rows apart.

Tests: `tests/test_saved_strategies.py` (the page's own code runs under node).

## 🧩 Combined — CPR Stack popup (/backtest, 2026-12-16)

The user: "add a Combined button, list all saved strategy, two check box for timeframe 5 Min and 1H, default both … fetch all the
backtest data … mention total capital (using option entry price) … copy all strategy list to some other place only specific to this
popup". The header's 🧩 Combined shows on CPR Stack too → `static/js/backtest_saved_combined.js` (`BtSavedCombined`), the shared
`BtGroupCombined` with its own panel (`cfg.top`, styles in `algo_capital.css`).

* **Its own list**: `service/combined_strategies.py` → `app/utils/bt_combined_strategies.json` (**to be tracked**), `GET
  /api/backtest/combined-list` (+1 rule, api 646, inventory 736). Made on the first read and fixed since: 🔖 Saved changes
  do not reach it (the 📋 Copy from Saved button was removed the same day at the user's ask; delete the user's entry in the file to re-copy). CPR Stack rows only. Entry window / square-off are not in a saved row: the page's defaults (09:20-14:30, 15:15) are sent.
* Opens on every row and runs them one after another (406 rows ≈ 8 min on saved candles); results in `BtCache`, dates remembered
  (`bt_saved_combined_dates_v1`; "update to today" moves To). Unticking a timeframe mid-run skips its rows (`cfg.dropUnticked`).
* **Total capital = ① most option premium open at once + ② drawdown after slippage, over EVERY trade.** A trade with no option candles
  (6,689 of 9,800 in market hours, 109 symbols with none) is booked on stock price × lot by BACKTEST; first left out, i.e. ₹0 premium, so the
  total read ₹3.4-4.4 L (the user: "Capital looks wrong"). `estimate()` (the def's `adapt`) now turns it into an estimated option trade, `est`,
  shown ≈: premium = price × 0.00534 × √(days to the monthly expiry + 0.5) (index 250 / 500), P&L = half the stock's points, never below
  −premium. On the 3,104 stock trades with a real price, each stock left out: middle ratio 1.00, peak +13 %, DD +20 %, profit −34 %. All 406 rows
  2023-01-01 → 2026-12-16: ≈ ₹7,26,105 (peak ₹6,70,698), 5 Min ₹4,91,231, 1H ₹6,06,057; equal to a recount in Python. Rows with estimates
  re-run once per evening (`redoOf` / `redoNow`) against Breeze's 5,000 requests a day. In-sample: each row is its symbol's own best setting.
* **Only option trades** (same day, the user; tick box, off by default, remembered in localStorage): drops every estimated trade from the total,
  table, merged book, CSV and ⚡ Optimize (`cfg.keep(row)` + `popup.refilter()`; `state[id].all` keeps them), and unlists strategies with no real
  option trade (234 of 406). On, 2026-12-16 at ₹300 slippage: 3,111 of 9,800 trades, ₹3,40,312. Toggling clears the last Optimize.
* **⚡ Optimize = three searches (same day, the user)**: 5 Min, 1H and 5 Min + 1H, one tab each (`cfg.optGroups`; a tab shows its sets and ticks
  its #1). Only strategies with real option prices on 90 % of their
  trades are searched (`cfg.optRows`): the first version read an unpriced strategy as needing ₹0 and picked those. On 2026-12-16 that is 34 + 27 of
  203 + 203; more join as the evening runs fetch prices. Other Combined popups pass neither option: one search, as before.
* **Bid–offer slippage** (same day, the user; tick box, on by default, localStorage `bt_saved_combined_gap_v1`): each trade pays its own symbol's
  measured gap in place of the Slippage ₹ box (`cfg.slip(row)` / `cfg.slipKey()`; other Combined popups pass neither). `scripts/option_spreads.py
  [samples] [minutes apart]` reads Kite's depth for the ATM CE + PE of the nearest expiry (read only, market hours, ~3 requests a sample) → medians in
  `static/data/option_spreads.json` (**to be tracked**), raw readings in `.cache/option_spread_samples.json`; runs add up. NOT scheduled: run it by hand to
  refresh, then reload the page. Cost = one lot walked through the five lines, as a % of premium, × the average of entry and exit premium (half the gap
  each way), min ₹0.05 a share. Over 20 % (`NOBODY`) = nobody quoting: that symbol is charged the widest quoted gap (`use`) and marked ⚠
  (AMBUJACEM, KAYNES, MANAPPURAM). First readings, 2026-12-16 11:38-11:56: median ₹190 a lot (1.4 %), 80 % between ₹105 and ₹394; NIFTY ₹26, SENSEX ₹14.
  All trades ₹235 average → capital ≈ ₹7,27,960. Today's gap on old trades is an assumption; 09:20 and stop exits are probably wider.
  NIFTY / BANKNIFTY / SENSEX trade the ≈₹250 / ≈₹500 strike, not the ATM one measured.
* **Illiquid stocks removed (same day, the user)**: the 6 rows of AMBUJACEM, KAYNES and MANAPPURAM (gap 58-116 % of premium over 17-34 readings) were
  deleted from `bt_combined_strategies.json`: 400 rows, 200 symbols. 🔖 Saved still has them. By hand, not a rule: a symbol that turns ⚠ later stays listed.
* **Max gap %** (same day, the user; box beside Bid–offer slippage, only while that is on; 0 = off, not remembered across a reload): unticks every
  strategy whose Bid–offer % as shown (1 decimal) is above it and keeps them out of ⚡ Optimize. Raising it or 0 ticks back only what it unticked itself
  (`cut` / `cutAt`); ticks set by hand or by Optimize stand. At 1 / 1.5 / 2 %: 108 / 250 / 328 of 400 stay.
* **📈 Highest return a year in ⚡ Optimize** (same day, the user; `cfg.bestReturn`, this popup only): best 5 sets by net profit a year ÷ total capital, the
  % on the top card. A search of its own (`retTop`: `BtCombSearch` with a minimum nothing reaches, so it climbs on the return alone), cached as `optret|v1`;
  its sets join no other pick and do not move Balance. 🏆 All-round #1 is still the one ticked. First run: 5 Min 366 %, 1H 465 %, both 683 % (33 strategies,
  ₹87,456). In-sample, and the most picked-over number on the page. Also fixed: a cached search under a Min return (🔎 All Best Params) lost top sets.
* **Optimize searches what the total counts (later that day; replaces the 90 % rule above)**: the user ticked 388 strategies by hand and read 911 % a year where
  Optimize's best was 683 %. It had searched ~50 of 400. Now every strategy is searched, estimated (≈) trades included; with "Only option trades" on, the 90 % rule
  still holds. A **Real price** column says how much of a set is not estimated. `BtRetPolish` then improves the highest-return sets until no single add, drop or
  swap helps (cache key `optret|v2`). 5 Min 838 %, 1H 1,132 %, both 1,487 % (51 strategies, ₹50,508, 22 % real prices), ~20 s for all three. **Weak point**: with
  estimates in, 🏆 All-round / Balanced / Score pick 1H strategies of 4-11 trades that never lost (23 rows, 138 trades, 8 % real): luck, not evidence.
* **Min trades** (same day, the user; box beside Max gap %, 0 = off, not remembered): the same for strategies whose Trades column is under it (real-priced trades
  only while "Only option trades" is on, re-read when that is toggled). `limit()` serves both boxes; one `cut` set, so loosening either ticks back its own.
* **The current month is priced from Zerodha, then Fyers (2026-12-18, the user: 7 of 17 trades that day were ≈)**. Three faults: (1)
  `_option_minutes_fetcher` asked Breeze first for a contract still listed — always empty, a request of its 5,000 a day spent — it now goes
  straight to `_kite_option_minutes` / `_fyers_option_minutes` (every backtest pricing through it); (2) `contract()` cut a 2.5-step stock's
  strike with `int()` (MOTHERSON 167.5 → 167, listed nowhere) — a half strike is kept (Breeze still files it as `int`, so expired half
  strikes stay unpriced, as before); (3) `attach_positional_legs` counted its 5 sessions through the calendar's LISTED EXPIRIES past the
  data's last day, so a 1H entry on the last session bought the untraded far month (Feb 2027) — it now counts weekdays there. All 7 of
  that day's trades then price on the Dec contract. Tests in `test_option_cache_only.py`, `test_hilega_milega_engine.py`.
* **`retain=False`** (`_sbr_load_bars` / `_sbr_load_minutes`, the CPR Stack run and sweep, stocks only): each stock's whole minute history was
  kept in the live process — 7.8 GB of files for these 203. Any new route that walks many stocks needs it.
* Checking a page with `route_app`: the first request starts `mine_order_monitor` (`before_app_request`), which EXECUTES pending Mine orders —
  stub `start_monitor` as well as the brokers.

Tests: `tests/test_combined_strategies.py`.

## 📈 Stock Option live algo (/algo → Stock Option, one sub-tab per set, 2026-12-16)

The user: "Convert this to new live algo strategy in new group (Stock Option) … Highest return of the year #1". The CPR Stack strategies
of one ⚡ Optimize set, each on its stock's own option. **Paper by default; the live order path has only met a made-up broker.**

* **One set = one sub-tab** (that evening, the user: "maintain more than one live algo strategy separately"): own strategies, mode, accounts,
  lots, positions, history. `stock_option_set.json` = {user: {next, sets: [{id, name, sent_at, rows}]}}; env prefix `SO` for set 1, `SO<id>`
  for the rest (`SO2_MODE`, `BROKER_1_SO2_ACTIVE`; `so.prefix`). An id is never given out twice, and a new or removed set is written to paper with
  no account. One thread and one read per stock for all sets; a strategy's id is `<set>-<sha>`, so the same one in two sets is two. Two sets in one
  stock hold it twice unless `SKIP_HELD` is ticked; the broker shows one net, each set sells only its own. `POST …/set` takes `action` new |
  replace | rename | remove (not with a position open); status / history take `?set=`. The page has ONE panel (`soOpenSet`, `window.SO_SETS`).
* **The sets are sent by the page.** Optimize's sets exist only in the user's browser, so the 🧩 Combined — CPR Stack popup's **🚀 Send to
  live algo** (dialog: new sub-tab, or replace one) posts the ticked rows → `service/stock_option_set.py` → `app/utils/stock_option_set.json` (**to be tracked**). One bad row refuses
  the set; a new set replaces the old; an open position carries its own settings, so replacing never orphans it.
* `algo/stock_option/stock_option_algo.py` (one thread for all, 08:45-15:31; jobs `stock_option_start|watchdog`, startup recovery), pure rule
  reading in `service/cpr_stack_live_engine.py` (the backtest's own `cpr_stack_engine`, never a copy). Routes
  `/api/algo/stock-option/{status,settings,history,start,stop,square-off,set}` (+7, api 653, inventory 743). State `stock_option_state.json`
  (ignored), trades `stock_option_trades_history.json` (**to be tracked**). Event blackout group `so`.
* Env: `SO_MODE` `SO_ENABLED` `SO_LOTS` (paper) `SO_MAX_GAP_PCT` (10) `SO_ROLL_BEFORE` (0) `SO_SKIP_HELD` (false); `BROKER_<i>_SO_ACTIVE|LOTS`, zerodha only. Live =
  `SO_MODE=live` AND such an account, else paper. Read at each entry.
* Before the open each symbol's 60 days are read to see whose CPRs are stacked; only those and open positions are read in the day. Entry at a
  candle's close, ≤ 120 s late or missed. Contract as the backtest: ATM (NIFTY ≈250, BANKNIFTY / SENSEX ≈500); 1H ≥ 5 sessions to expiry,
  rolled on expiry day at 15:16 to the same strike.
* **Orders**: LIMIT at the live depth, 3 tries, a buy never over 3 % above the first price; an entry with a wide or empty book is skipped. One
  order at a time per account, saved with its tag BEFORE it is sent and resolved before the next. A sell is capped at the broker's net, and a
  smaller net is believed only on a second reading. Exits retry until flat. Nothing rests at the broker.
* **Replayed against the backtest** (`tests/stock_option_replay.py`, stored Fyers minutes Jun-Dec 2026, 4 stocks + NIFTY): every 5-minute trade entered and left at the same minute;
  1H differs where the signal or stop is the day's LAST candle: live judges it at 15:28, the backtest on its final close, which for a stock is the
  closing auction. Over all 200 1H rows 2023-26: 2,172 of 2,221 signals the same.
* Its strategies are in the **📋 Strategies** popup (header button), not on the page. That popup heads with the set's **capital** (the Combined popup's own
  ① + ②, `capitalOf` / `totalOf` in backtest_saved_combined.js, × the lots in use), sent with the set and kept in its JSON; a set sent without it is worked
  out on /algo from this browser's `BtCache` (`BtSavedCombined.capital`, only strategies whose trades still match, net within 10 %) and, when all do, saved (`action: 'capital'`).
* The sub-tab reads **📈 CPR Stack · HR #1** (HR = highest return; was "Highest return #1", renamed the same day).
* Not covered: 💰 Capital, 🧾 Brokers (the tab has its own accounts card). Most of a 📈 set's backtest prices are estimates (≈).

* **Half days in the candle store (2026-12-17)**: `get_minute_history` treated a day last read mid-session as settled, so at 08:45 the algo read 16 Dec as it
  stood near noon (a Combined backtest had read 40 stocks then) and took ZYDUSLIFE, NMDC and KEI, which its backtest does not have, and left INDIGO a candle
  late. A newest day saved before its own 15:45 is now read again (`half_day`; a failed read leaves it marked), and `_load_base` refuses a day ending before
  15:14. Every backtest ending on such a day had the same fault. Tests: `tests/test_minute_store_half_day.py`.

* **⚖ Compare (2026-12-17)**: the button had no Stock Option key, so it opened an empty "0 algos" card. Now key `so<set id>` → `service/stock_option_compare.py`:
  `cpr_stack_engine.run` per strategy on the algo's own feed through the live `eng.View`; a carried position is replayed from its entry day; paired per strategy
  and entry day; price tolerance 0.1 %, premium 1 %; ₹ at the stock's own lot. 8-13 s a set. First run, 17 Dec: 11 match, 2 fill, 3 logic, 3 live only; all six
  mismatches are reproduced by cutting 16 Dec's candles short (the half-day store fault above). Tabs with nothing to compare (Option Selling) now say so.

* **The closing session is out of every CPR Stack candle (2026-12-18, the user: "fix the backtest")**: `cpr_stack_engine.Prep` runs
  `session_only` — the stores keep a stock's 15:30-15:39 minutes (the official close prints at 15:39), so the 1H 15:15 candle closed on
  a price nobody can trade. Candles holding such minutes are rebuilt from 09:15-15:29; backtest, Find Best Params, Compare and live's
  next-morning stop all go through it. Past 1H results move a little. **It did not explain that day's INDHOTEL 1H difference**: on the
  complete candles the 15:15 candle closes 903.95 over the 901.09 line, a stop either way. Live's 15:28 last look read no stop (line
  recorded 904.0); replayed, minutes only to ~15:23 give no stop and to 15:25 on give one, so most likely the Fyers feed lagged and
  `_THIN_SECS` (12 s) let the look go ahead on it. **Live changed the same evening (the user: "Yes, change live")**: a last look
  re-reads (every `_RETRY_SECS`) until the 15:27 minute is in and takes a thin feed only after `_LAST_LOOK_THIN_SECS` (90 s, 15:29:30);
  other candles keep 12 s (`_thin_after`). INDHOTEL itself exits on the next morning's read of the final close.
* **2026-12-21: no 5-minute strategy traded all day (18 paper trades missed).** `eng.View` counted the store's 15:30-15:39 minutes of earlier days as
  candles that `Prep` had dropped since the 18 Dec fix, so `newest()` crashed on the first 5-minute row and everything after it in the pass was skipped. `View` now
  drops them first; each strategy, position and step runs in its own `_guard` (one failure no longer stops the rest), which alerts once a day (`_failed`; the test
  replay re-raises). Also: a stop only the final close shows is now sold at the next open, not 10:15 (the last look's `looked` mark blocked the morning read).
  Replayed after: all 18 trades at the backtest's minutes.
* **2026-12-22: the 1-hour 15:15 candle closes at 15:28 in the BACKTEST too** (`cse.LAST_LOOK`, `Prep`; run, Find Best Params, Combined, Compare, live).
  TATAPOWER was 321.60 at 15:28, through its 321.80 level (live sold), and 321.95 at 15:29 (no backtest trade). On 25 stocks 2025-26, 22 of 140 one-hour
  trades changed, points −2.5 %. CPRs still read the full day; 5 minute is unchanged; 1H results cached in a browser are the old ones until 🔄. Also: an entry whose
  bid–offer gap is over `SO_MAX_GAP_PCT` is asked again every 10 s until its 120 s are up (`_retry_wide`; the limit is the same). 4 of 24 entries were given up
  on their first quote that day (17-50 % gaps); whether waiting helps is not known yet.
* **2026-12-24: a target touched between two polls was sold two minutes late (paper).** TATAPOWER's 09:58 minute dipped to 316.05 (target 316.09) and closed at 316.40; the poll
  never saw it and a 1-hour trade's minutes were read every 5 minutes, so live sold at 10:00:06 (backtest 09:58). A 5-minute trade had only its own candle closes. Now a position within
  `_MINUTE_PCT` (0.5 %) of its target has each closed minute read, `_FEED_SECS` after it closes (`p['near']`; one read a minute and stock, asked again until `_THIN_SECS`), both timeframes;
  farther away nothing changed. Replayed on that day's minutes: 09:59:05, 14 reads by then. Not yet seen in market hours. The other 25 trades followed the backtest.
Tests: `tests/test_stock_option_algo.py`, `tests/test_stock_option_compare.py`.

## OI + Premium Momentum backtest (`oi_momentum`, Mine group, 2026-12-03)

From two Tamil videos (Prabhakaran Sir, Helping Tamil Traders; youtube NANLVfu6cgo / KcgrBH8bni4 — auto-captions
only, read in Tamil). He runs it in AmiBroker on a paid every-second feed. **Backtest only; no live algo yet** (the
user's call, 2026-12-03). `Backtest/oi_momentum_engine.py` (pure), `service/oi_momentum_data.py` (data), route
`/api/backtest/oi-momentum` (always a background task on the `_sbr_tasks` table, polled on
`/backtest/st-bb-rsi/status/<id>`), params row `#oiMomentumParamsRow` (`om*` ids, shares the `pcLots` row).

* **The day**: the first 5-minute candle's NIFTY close → ATM (100s); five strikes ATM±200; the traded CE is the 100
  strike at/below the close, the PE at/above it. Premium change % (five strikes' closes summed) and OI change (summed)
  are measured from 09:20, the first candle ignored.
* **Entry** on the option's own 5-minute candle: green, upper wick ≤ 40 % (part 1 said 20; his rule sheet 40), range
  ≤ 3 × ATR(14) (default since the evening of 2026-12-03; was 1.5), above SuperTrend(5, 1.5) and session VWAP, close > previous high, own premium ≥ +5 % and the other
  ≤ −5 %, 2 of the last 3 candles closing over the previous high, the other side's OI share ≥ 55 % (`oi_share`: one
  formula covers an unwound side), VIX ≥ 10, signal close by 14:45. Bought at the next candle's open; a re-entry on a
  side needs a pullback candle first.
* **Exit** on 1-minute option bars, by touch: fixed stop entry − 3 × ATR; trail = fixed stop + (highest completed-candle
  high − entry); target (VIX − 10) × 70 % × ATR, capped 200 (15 when VIX < 13), pulled 10 under a previous-day high/low
  of either option in the way; at 95 % of the target the stop jumps to 90 %; 15:15.
* **What he sets by hand each morning is a box here**: target % (he uses 100 / 70 / 50 / 25), the S/R blocker
  (`after_fail` = on once a trade of the day misses its target, his habit; `on` / `off`), the range multiplier.
* **Data**: twelve option contract-days a session (ten for the readings + the two traded contracts' previous session for
  the ATR run-in and the S/R lines), Breeze 1-minute bars WITH volume and OI (`_clean` keeps `oi`;
  `cpr_bt._intraday_by_session` drops it), disk cache first, cold ones newest first within `request_budget()` (300 in
  market hours, 2,500 after). The running weekly is not on Breeze until it expires (`running`). NIFTY and India VIX
  minutes from the local store.

* **Checked against the video** (it is from Nov 2026: 18 Nov opened 25,358, VIX 15.73 — his "347 → 300 CE / 400 PE",
  VIX 15.88): with range 3 × ATR (what he says he used then) the engine takes his 18 Nov 09:30 PE at 246.0, his 19 Nov
  morning PE loss (−45 vs his −31) then the CE he locks at +89 (+87.6), his 20 Nov CE target (+122.6 vs 113), and the
  expiry-day pattern (a big PE stop, then the 200-point PE). Gaps are his hand-moved targets and his ATR readings.
* **First run, 2026-01-01 → 11-30 (220 sessions, 1 lot, ₹103 a trade)**: 378 trades, 58.2 % win, +568 pts, PF 1.10,
  DD 846 pts, ≈ −₹2 k net — break-even after costs; Mar / Oct / Nov carry it, Jun-Sep lose. In-sample tries: wick ≤ 20 %
  PF 1.24 (+₹33 k, DD 377), OI ≥ 50 % PF 1.17, S/R always on PF 1.13, range 3 × ATR PF 1.12; one trade a day PF 0.95.
  A loader bug fixed the same day: the calendar must run past `end`, or the expiry helper asks Kite for the nearest
  LISTED weekly (a Nov 2025 session was put on a Dec 2026 contract).

* **📈 Option Chart popup** (`#omChartBtn` beside Logic, modal `#omChartModal`, `static/js/oi_momentum_chart.js`): pick a
  date (◀ ▶ step through the run's trade days, else weekdays; the run's days are a dropdown) → `POST
  /api/backtest/oi-momentum/day` (`omd.load(day, day, budget=14)` → `ome.chart_day`, the page's boxes as params) draws the
  traded CE and PE 5-minute candles with SuperTrend(5, 1.5), VWAP, the previous-day / open lines, signal / BUY / exit
  markers and each trade's stop / target, plus a strip of both premium % and the put OI share against their thresholds.
  It is the same engine call as the run, so the trades drawn are the run's for that day. Routes 495 → 496.
  `load` tops up the NIFTY / INDIAVIX store files first (`_top_up`, Zerodha → Fyers, the missing tail only): nothing else
  reads INDIAVIX, so its file had stopped at 27 Nov 12:17 and every later day answered 404 "no VIX". A day on a weekly
  still trading (2-3 Dec on the 9 Dec weekly) cannot be drawn until it expires: the 404 carries `suggest`
  (`omd.last_drawable`, the newest session on an expired weekly) and the popup opens that day with the reason.

* **Re-checked against both videos (the evening of 2026-12-03, the user: "totally mismatch")**: part 2 (54 min) says the
  range box is "1.5 by default, now 3 with VIX up, 2.5 / 2 as it falls" — default moved to **3** (`max_range_atr=0` =
  by VIX ≥15/13/11 → 3/2.5/2/1.5, steps ours); part 2 (3 min) says the trail moves "only after a candle finishes", so
  `trail='candle'` stays the default (`'running'` = every new high at once, a box). Part 1's wick 20 % / OI > 50 % are the
  older numbers; part 2's 40 % / 55 % are kept. His 18 Nov PE stop (246 → 212, ATR ≈ 11) fits no ATR of ours that would
  also pass his 49-point signal candle under 3 × ATR — left. On his days: 18 Nov PE 246.0 (his +17, ours +12.3), 19 Nov
  CE +87.6 (his +89), 20 Nov CE +122.6 (his 113). 2026-01-01 → 11-30, 1 lot: range 3 = 482 trades, 60.0 %, +832 pts,
  PF 1.12, net +₹4.4 k (range 1.5: −₹2.0 k); S/R always on +₹23 k, one trade a day +₹12 k; Jun-Sep lose under every
  setting — he resets target / switches by hand each morning on sideways days, which no fixed rule does.
* **Exits re-checked against part 2 (later that evening)**: trail = fixed stop + (highest completed-candle high − fill),
  "only after a candle finishes" — on 18 Nov it gives his "33 → 22" and, from his 212 stop, his +17 exactly. Target =
  (VIX − 10) × 70 % × the 5-minute ATR (19 Nov 96.8 vs his ~99, 20 Nov 123 vs 113, 18 Nov not reached). His two PE stops
  (33 / 31 pts) fit 3 × the 1-minute ATR (`sl_atr_tf=1`), but that stops his 19 / 20 Nov CEs out (+2.7 / −24.8 vs +89 /
  +113) and the year reads −₹63 k — so the stop stays on the candle ATR. Square-off **15:29** (his "closes at 3:30"; 15:15
  read ₹3.8 k better). `sr_target` is now `always | with_sr | off` (always kept: closest to his days, best year).
  Defaults on 2026-01-01 → 11-30: 482 trades, PF 1.00 net, +₹0.6 k a lot.
* **Two part-1 rules added (the user: "max DD is 81 K")** — both his, neither tuned: **Index side** (`index_side`, 27-30 min:
  he buys calls only when the NIFTY contributors are up on yesterday's close, puts only when down → CE only while NIFTY
  is above the previous close, PE only below; `DayData.prev_close`) and **Stop after a win** (`stop_after_win`, 34 min: "if
  the first trade gives this much I don't take a second"). Defaults on, boxes `omIndexSide` / `omStopWin`. 2026-01-01 →
  11-30, 1 lot: 239 trades, PF 1.24, net +₹54 k, DD ₹25.8 k (was 482, PF 1.00, +₹0.6 k, DD ₹81.7 k); each alone halves
  the DD; his four days unchanged. `sr_block='vix'` (on below VIX 13, part 1) is a choice, not the default (+₹4 k only).

* **Trailing stop on the chart**: each trade carries `trail_path` (`_walk(..., path=)`: the fixed stop at the fill, then
  every raise — candle trail, the 95 % lock, a running trail) and the 📈 popup draws it as yellow steps to the exit.

* **⚡ Find Best Params (2026-12-03)**: `POST /api/backtest/oi-momentum/optimise` (routes 496 → 497; polled on the
  shared status route) → `oi_momentum_engine.sweep`. The ★ Video row is the page's settings as posted (the defaults =
  his rules); stage 1 is `SWEEP_GRID` (target % 25/50/70/100 × range × ATR 1.5-3 / by VIX × S/R lines × index side ×
  stop after a win = 240), stage 2 walks `SWEEP_WALK` (SL × ATR, trail, wick, OI %, premium %, momentum, target pull)
  one box at a time from the best 5 until nothing improves. Net ₹ = premium pts × lot × lots − `brokerage_for(lots)` a
  trade (the backtest's books), ≥ 30 trades, and each row carries its net in each half of the range (split at the
  middle session) — in-sample, so a row good in one half only is luck. `chain_readings` / `day_series` are memoised on
  the DayData (`_memo`), so a warm year is ~0.25 s a combo after the sessions are read once. USE fills the boxes; a
  test holds every board row equal to `run_all` with its Params.
* **Today and the running weekly (2026-12-04, the user: "we dont have today")**: Breeze serves an option only after it
  expires, so a contract still listed is read from **Kite** (`historical_data(..., oi=True)`, NFO token from the
  instrument dump, paced 0.4 s) else **Fyers** (`oi=True`) — `omd.listed_minutes`, cached for good once settled, 60 s
  while today. The run and the 📈 chart both see today now.
* **Momentum = higher HIGH** (`momentum_rule='high'`, default since 2026-12-04, his "ஹையர் ஹை … லோயர் லோ", part 2 ~57 min):
  2 of the last 3 candles make a high above the one before. Until then it was close > previous high (`close_high`),
  which rejected his 10:15 entry that day; `close` (close > previous close) is the third choice. Box `omMomRule`, swept.
* **RBI windows inside the day** (`skip_events`, box `omSkipEvents`, default on): an entry inside an event-blackout window
  is set aside in `run_day` itself (`event_blackout` reason, listed under 📅 RBI, "not taken" on the chart) and **holds no
  slot** — before, the post-filter let a dropped trade block the day's later signals. One set-aside per side per window.
  2026-12-04 (RBI, blocked 09:00-10:45): his 10:15 is set aside; with the box off it is taken. His 13:10 needs the 10:15
  trade out earlier — our 5-minute ATR (inflated by the 10:00 RBI candle) keeps the trail under that day's lows;
  `sl_atr_tf=1` reproduces both of his trades that day but fails his 19 / 20 Nov CEs.
  2026 year with skip on + 5-minute ATR: 262 trades, 58.8 %, PF 1.23, +₹53.9 k, DD ₹29.5 k.
* **Defaults since that evening (the user: "make this default")**: `skip_events=False` (box unticked) and
  `sl_atr_tf=1` (1-min ATR) — engine, route, both JS payloads and the form. 2026-12-04 then reads his 10:15 and 13:10
  (plus 09:25 and 13:50), all trailing-stop exits; 18 Nov PE +12.3, but 19 Nov CE +2.7 (his +89) and 20 Nov's first CE
  −24.8 before a +98.1. 2026 year: 333 trades, 43.8 %, PF 1.08, +₹15.4 k, DD ₹31.0 k (halves −₹4.4 k / +₹19.8 k).
* **…and the stop went back to the 5-minute ATR an hour later** (the user: "10:15 +49 points, 13:10 timely exit"): with the
  1-minute ATR both of those trades stop out (13:10 at 13:31); his 13:10 riding to 15:29 needs the candle ATR (3 × 27.2
  under it, the afternoon's lows clear). His +49 at 10:15 is a **25 % target** (+54.4 at 10:46 here, `target_pct` he sets
  by hand — part 1 ~19 min "I gave 25 % here, 100 would have gone up there"), and **Stop after a win is a day goal, not any
  win** (part 1, 33 min: "5 % on capital a day … if the first trade gives this much I don't take a second"):
  `day_goal_pts` (box `omDayGoal`, 0 = any win, swept 0/50/100/150) stops new entries once the day's booked points reach it.
  5-min ATR + 25 % + goal 50 gives 4 Dec his two trades (10:15 Target +54.4, 13:10 Time exit) plus a 09:25 loss he did not
  take; but 2026 then reads −₹7.0 k (553 trades, PF 0.98), so the defaults stay 70 % / any win: +₹53.9 k, PF 1.23.
* **Dynamic target at every entry (the same evening, the user's ask)**: the nearest previous-session high/low of the CE or
  the PE above the fill that the formula's target would run into puts the target 10 under it (`_target_distance`). A
  level CLOSER than the buffer used to be skipped — the target ran straight through it (27 of 2026's 263 trades). Now
  `sr_near='half'` (default, box `omSrNear`) puts the target halfway to it; `'next'` passes it and uses the next level.
  2026 at the defaults: half 256 trades, 59.8 %, PF 1.20, +₹42.4 k, DD ₹26.4 k (halves +₹3.5 k / +₹38.9 k); next 263,
  PF 1.23, +₹53.9 k — on this year price mostly broke those close levels. Both are on the sweep.
* **Square-off 15:15 (the same evening, the user's ask)**, not the video's 15:29 — engine, route, both JS payloads, the form.
  2026 at the defaults: 256 trades, 59.0 %, PF 1.20, +₹41.8 k, DD ₹27.4 k (15:29: +₹42.4 k, DD ₹26.4 k).
* **His 4 Dec day, searched (the same evening)**: on our data the 10:15 and 13:10 CE candles pass every check (entries at
  10:20 / 13:15, the next opens; the stored minutes equal a fresh Kite read). A 16,000-setting random search on that day
  found 390 settings giving exactly those two trades — **every one with range ≤ 1.5 × ATR** (3 also takes a 09:25 he did not:
  its 38.9 range vs 1.5 × 22.1). So `max_range_atr` default is **1.5** (his "1.5 by default"); 2026: 232 trades, PF 1.22,
  +₹41.6 k, DD ₹22.7 k (was 256, PF 1.20, +₹41.8 k, DD ₹27.4 k). The 10:15 trade then rides to 15:15 (+8.9); his +49 and the
  13:10 need **target 25 %** and **Stop after a win off** (a +54 win would otherwise end the day; a 50-pt day goal too):
  10:15 Target +54.4 at 10:46, 13:10 Time exit +0.5 — 2026 +₹11.5 k, PF 1.04 (sl 4 × ATR: +₹22.7 k). **Made the default at
  the user's ask** ("Yes, make default"): `target_pct=25`, `stop_after_win=False` (engine, route, both JS payloads, the form;
  the tests that check the 70 % formula pin `target_pct=70`). 2026 at the defaults: 485 trades, 69.9 %, PF 1.04, +₹11.5 k,
  DD ₹45.8 k, halves −₹17.2 k / +₹28.7 k.
* **A stop raised above the market fills at the market** (`_walk`, same evening): a `lock_to` over `lock_at` (e.g. 80 → 90)
  set the stop above the price that triggered it and booked that level, which never traded — the search's first top rows
  (+₹2.4 L) were that.

* **His AFL slides are the defaults (2026-12-07, the user's 20 screenshots of "பிரீமியம் மாற்ற உத்தி", LK Option
  Education; "still a few more screenshots" to come)**. Each difference from the videos is a box; `ome.video_params()` (=
  `VIDEO`) is the old set, and re-runs the old 2026 numbers exactly (485 trades, +₹11.5 k). The AFL: **basket = parity
  CSTRIKE ± 200** (ATM = 09:15 close to the 100, B1 = ATM CE − ATM PE, CSTRIKE = (ATM + B1) to the 100; `parity_center`,
  the loader fetches the extra strike; 2026: CSTRIKE = ATM on 180 of 224 days, +100 on 37, −100 on 7); premium own > +5 %
  and the other **< 0 %** (`opp_prem_max`); **momentum on the five-strike premium %** — own rising AND the other falling,
  each 2 of the last 3 candle-to-candle comparisons (`momentum_rule='premium'`, checks `momentum` + `opp_momentum`); OI
  = the other side's change strictly greater (`oi_share_pct` 50); **S/R always on, `sr_rule='afl'`**: the 7 levels (CALL
  PDH/PDL/PDC, PUT PDH/PDL/PDC, PUT open — `afl_levels`) may not lie on the bought option's path [close, close + d] nor
  the other option's [close − d, close]; d = floor(min(ATR × `sr_atr`, `sr_cap` 20)) for a CALL, `sr_pe_pts` 30 for a PUT
  (his multiplier is not on the slides: `sr_atr` 1; the slide says both filters check the same 7 levels — taken
  literally); CALL signals from the 09:20 candle, **PUT from 09:35** (`pe_entry_start` 09:40); no VIX floor, no index side,
  no target pull; **SL = entry − 1.5 × ATR; target = entry + floor(min(ATR × max(0.5, (VIX − 10) × 100 %), 50))**
  (`target_rule='afl'`); **exits on the option's 5-minute candles** (`_walk_candles`, `exit_bars='5m'`), none on the entry
  candle, in his order: square-off, target (high ≥ target — a candle spanning both books the target), near-target lock
  95 → 90 % (touch), the equal-move TSL (stop + highest high of the candles completed AFTER the entry candle − entry) out
  on a candle CLOSE under it (`tsl_exit='close'`, or `touch`), initial SL on a touch; **re-entry after a red candle**
  (the exit candle counts, `reentry='red'`); **CE and PE trade apart** (`one_at_a_time=False`: his CALL and PUT scripts).
  2026-01-01 → 11-30, 1 lot, ₹65: AFL defaults 345 trades, 39.1 %, PF 0.95, −₹15.0 k, DD ₹60 k (halves −₹25.1 k /
  +₹10.1 k); TSL touch −₹24.5 k; 1-minute exits −₹29.4 k; ATM basket −₹8.6 k; target 50 % −₹10.7 k. His days: 4 Dec 10:15
  CE taken (+45, lock; his +49), his 13:10 not (13:50 instead, −50); 18 Nov his PE is S/R-blocked; 19 / 20 Nov four CE
  trades each. The sweep grid gained `target_cap`, the walk `tsl_exit` / `exit_bars` / `basket` / `min_vix`, momentum
  `premium`. Page: new boxes (basket, other side < %, S/R rule + distances, PE first signal, re-entry, one at a time,
  target rule, TSL exit, exits on); one reader `window.omPayload()` feeds the run, Find Best Params and the 📈 chart.
  Needs a restart to serve.
* **The last four slides (same day)**: timetable 09:15 base · 09:20 CALL · 09:35 PUT · 14:45 last entries · 15:15 forced
  exit, exits always on. The 14:45 candle's signal still trades on his chart, so `entry_end` (a signal-candle CLOSE) is
  **14:50** (videos 14:45). His caveats slide: the PUT script's S/R never got its open levels (COPEN_UP / POPEN_DOWN, a stray
  `;`), so a PUT buy checks 6 levels (`pe_sr_open=False`; tick the box for 7). The rest (AlgoMojo webhook, chart panels,
  OHLC order caveat) is live-side only. 2026 AFL defaults then: 364 trades, 39.0 %, PF 0.96, −₹12.8 k, DD ₹63 k.

Tests: `tests/test_oi_momentum_engine.py`.

## Sunshine Straddle backtest — removed

Added 2026-11-16 (Mine group, from a Darshan Rathod / Lemon video) and removed 2026-11-27 at the user's request:
`Backtest/sunshine_straddle_engine.py`, the three `/api/backtest/sunshine-straddle{,/optimise,/status/<id>}` routes,
its option, params row, Best Params panel, JS and `tests/test_sunshine_straddle_engine.py`. The video's settings lost
money over 2024-26 (net −₹42.5 k); the sweep's best (in-sample) was +₹60 k. Its cached option minutes stay on disk.

## Hull Suite System backtest (NIFTY; `hull_suite`; the /backtest default 2026-11-15 → 11-27)

Added 2026-11-15 in the Mine group, the default strategy on /backtest from that day (it took over from the
Monthly RSI Breakout) until 2026-11-27, when 🧪 Testing → 🌀 Hilega Milega became the page's default selection
(the two `selected` options in `templates/backtest.html`), from a video (Animesh Kumar, PhonePe Invest series, youtube xVF85pCj1YQ).
`Backtest/hull_suite_engine.py` (pure), route `/api/backtest/hull-suite` (option legs priced in the background and
polled on `/backtest/st-bb-rsi/status/<id>`, as MA Cross + HTF), params row `#hullSuiteParamsRow` (`hs*` ids, shares
the `pcLots` row).

* **Rule**: HMA 200 (trend) / 100 (pullback) / 50 (trigger) on 5-minute closes, TradingView's `ta.hma`. A long needs
  the 100 and 50 rising (slope over 2 bars) and the close above the 200 (and, by default, the 200 rising); the signal
  is the first candle to close above all three, with a low within 0.1 % of the 100 in the last 12 candles. A stop
  order at its high is live for 3 candles; trading through the stop first cancels it. Stop = the signal candle's
  low, target 1.5 R, square-off 15:15, 2 a day, one at a time. Shorts mirror. The video gives only the lines and
  "break of the candle, 1 : 1.5"; every other number is a box.
* **Fills walk the stored 1-minute bars** (`minutes=`), so entry / stop / target order inside a 5-minute candle is
  the market's; trades carry `intrabar_entry` / `intrabar_exit` for `attach_option_legs`.
* **First real run** (index points, no costs): 2024-26 605 trades, 39.8 % win, PF 0.98, −216 pts; 2018-26 PF 1.08,
  +1,794 pts over 1,752 trades (~1 pt a trade). 15-minute chart PF 1.18, 1 R target PF 1.05; nothing tried was
  clearly profitable.
* **⚡ Find Best Params (2026-11-15)**: `Backtest/hull_suite_optimise.py`, built like MA Cross + HTF's (grid over the
  three Hull lengths × pullback lookback × break window × target = 432, then a one-box-at-a-time walk over the rest,
  ranked on return ÷ drawdown, best 15 re-priced on the option). No new URL: `strategy='hull_suite'` on
  `/backtest/st-bb-rsi/optimise`, the board is the shared Simple Trader one (prefix `hs`, names in
  `SBR_PARAM_BY.hull_suite`). **The timeframe is swept since 2026-11-26** (`optimise_timeframes`, `TIMEFRAMES` = 3m / 5m / 15m): each chart is its own grid + walk and its own board (`tf_boards`, best `TF_ROWS` = 10, each with ★ = the page's settings on that chart), priced on the option on its own candles (`verify_timeframes`), and the page shows one collapsible grid per timeframe, Candle Breakout's layout (`renderHsTfBoards` → `_renderOptTfGrids`); USE sets the Timeframe box. `results` is every board's rows together (the 🧩 Combined popup reads it). ~2 min of CPU per timeframe for 2024-26 (727 combos each). **Since 2026-12-04 `simulate` builds its minute arrays once per engine (`_fine_arrays`) and walks the entry window and the trade with numpy** — it re-formatted all ~650k minute stamps as text on every combo; 0.7 s → 0.12 s a combo, 2020-26 3m board ~8 min → 82 s, trades and setup counts identical to the old loop on 48 random rows (3/5/15m, with and without minutes). **Ranked on Score since 2026-12-04** (the user: "high win % and P&L, then less Max DD"): `balanced_score` = (net ÷ max DD) × (win % ÷ 50), after costs — on the option board ₹ net (after brokerage) ÷ ₹ DD; in the index sweep and walk `COST_PTS` (2.5) index points a trade with the DD read on that charged equity. Net ÷ DD alone had topped the board with 13-20 %-win no-target rows, and the page then re-sorted every grid by net ₹ (`defaultSort` is now `spec.defaultSortKey`, Hull = `score`, with a Score column); a percentile blend picked 70 %-win 0.5 R rows that net nothing after brokerage. The walk also tries breakeven 0.5 / 0.75 R. NIFTY 2020-01-01 → 2026-12-04, cache-priced, 1 lot: 3m best ₹83 k / DD ₹82 k / 39 % on 2,353 trades → ₹1.63 L / DD ₹41 k / 41 % on 871 (short only); 15m ₹2.80 L / DD ₹26 k / 44 % on 583 (300/50/20, no target); both positive in each half and every year (in-sample). 5m's best is weak (₹74 k, 39 %, losing years). Higher win % (rr 0.5-1) exists only at a loss after brokerage. **It overfits**:
  its 2024-26 top row (slow 300 / medium 100 / fast 20, pullback 24 bars, 2 R, breakeven at 1 R, 1 a day) read
  PF 1.53, +4,725 pts there, but PF 1.02, +316 pts on 2018-23, where the plain defaults made PF 1.17, +2,010.
  Check a row on a range it was not swept on before trusting it. A test holds every board row equal to a direct run.
  **Option candles are fetched once per board, newest first, capped** (2026-11-26, `warm_option_cache`): the 33
  rows' trades are pooled, a cache-only pass finds the cold ones, the newest `cold_leg_cap()` (150 in market hours,
  800 after) go to Breeze, then every row is priced from the cache (`verify_on_option(cache_only=True)`). The board's
  meta line says how many are still unpriced; a re-run carries on. Before, each row priced its own trades live —
  BANKNIFTY (nothing cached) sat at "0 / …" for 20 min on the first row. BANKNIFTY is priced on its MONTHLY expiry
  throughout (`EXPIRY_CADENCE`), SENSEX on weeklies from 2023-05-15; Breeze has little SENSEX option data before mid-2024.
* **Profit lock + wider sweep (2026-12-05, the user: "increase P&L and win rate, then less max DD")**: the top rows sat on
  the walk's edges (stop buffer 10, square-off 15:00, max risk 60, target ≤ 2 R). New `lock_to_rr` (box `hsLock`, "Lock at
  (R)"): once `breakeven_rr` is reached the stop goes to that many R past the fill instead of cost (capped at the trigger;
  exit `Profit lock`). Walk widened: target 2.5/3 R (grid has 3), stop buffer 15/20, max risk 80, BE 1.5, lock 0/0.25/0.5/1,
  entry until 12:30, square-off 14:00/14:30. Option-priced (cache, 2020-01-01 → 2026-12-05, 1 lot), board #1 old → new:
  3m ₹1.52 L / 46.3 % / DD ₹35.7 k → ₹5.68 L / 53.5 % / DD ₹42.4 k (no target, buffer 20, BE 1 → lock 0.25, entries to 12:30);
  5m ₹1.28 L / 47.3 % / ₹30.0 k → ₹2.61 L / 49.1 % / ₹24.5 k; 15m ₹2.89 L / 44.4 % / ₹39.3 k → ₹3.38 L / 49.5 % / ₹35.6 k
  (square-off 14:30). Every year positive on each new leader (index pts), both halves up — still in-sample. Tried and NOT
  kept (every one lowered the score on the old leaders): VWAP side, ADX 20/25, day-open / prev-close side, slow-line distance,
  one loss a day, and a trail on a candle close beyond the fast / medium Hull (lost money on every timeframe). The live Hull
  algo (specs 16-18) does not read `lock_to_rr`.
* **ATR trail (2026-12-05, the user: "check deeply and online or use any indicator")**: `trail_atr` (box `hsTrail`, "ATR
  trail (×)", needs Breakeven at): once breakeven arms, the stop also follows the best price since then, `trail_atr` ×
  ATR(14) of the signal candle behind it, never back past the cost / lock level (exit `ATR trail`); walk (0, 4, 6). Option
  board #1, 5m: ₹2.61 L / 49.1 % / DD ₹24.5 k → **₹2.98 L / 55.0 % / DD ₹21.6 k** (BE 0.75 → lock 0.25, trail 4, square-off
  15:00, 3 a day; every year positive, both halves up); 15m ≈ unchanged (₹3.40 L), 3m unchanged (the trail lost there).
  On the old leaders a 4 × ATR trail raised the score on 24 of 25 5m rows. Tried as signal-candle FILTERS on each board's
  top 10 and NOT kept (none raised both halves on any timeframe): Choppiness(14) < 50 / 55 / 61.8, no BB-in-KC squeeze,
  Kaufman ER ≥ 0.2 / 0.3, RSI side + not stretched, body ≥ 40 / 60 %, daily 20-DMA side, India VIX floors / cap, 1-hour
  HMA 55 slope, distance from the fast Hull ≤ 1 / 1.5 ATR, ATR % floor, gap size, skipping a weekday; and a time stop
  (5/10/20 candles). Trails of 1-3 ATR, or with an earlier breakeven, lost.
* **★ trail rows 14T / 21T / 29T (same day; REPLACED that evening by the five ticked rows, see the Hull Suite live algo)**: the 🌀 ★ group's three rows kept their entries and had only their EXITS
  re-tuned (stop buffer, breakeven → lock, 4 × ATR trail, square-off), added as rows 4-6 with `backtestOnly` (no ⚡ LA:
  /algo Hull tabs 1-3 still trade #14 / #21 / #29). Option-priced 2020-01-01 → 2026-12-05, 1 lot: #14 ₹1.04 L → ₹3.04 L
  (DD ₹74 k → ₹60 k), #21 ₹2.37 L → ₹3.29 L (₹62 k → ₹40 k), #29 ₹2.31 L → ₹3.41 L (₹71 k → ₹35 k), win % +4-12 points.
  The 🧩 Combined popup now sends each row's `lock_to_rr` / `trail_atr`; picking an old row sets both boxes to 0.
* **Premium SL % (`hsSlPct`, `sl_pct`, default 25; the same evening, the user: "max DD and worst trade are high")**: the
  run and Find Best Params' option pricing (`verify_on_option`) pass it to `attach_option_legs`, which sells the leg once its
  premium is that % under the fill. Why: every worst trade was a 100-260-point index stop on 15m/5m candles that cost 40-60 %
  of the premium (−₹9,943 on 2025-06-05, −₹15,555 on 2020-03-19). At 25 %: 15m #1 ₹3.40 L → ₹3.70 L, worst −₹9.9 k → −₹4.5 k,
  DD flat; 5m #1 net up, worst −₹7.9 k → −₹4.4 k; 3m loses (DD ₹57 k → ₹67 k — set 0 there). The ★ T rows carry 25, the
  original ★ rows 0 (as live). Capping index risk (60/80/100 pts) cut net 20-65 %: not kept. **A Combined book's DD is mostly
  row overlap**: six rows that are 15m look-alikes = ₹21 L / DD ₹1.93 L; one row per timeframe ₹12.4 L / DD ₹82 k (net ÷ DD
  11 → 15). A book-wide daily loss cap helped a varied set (₹8 k: 14.7 → 20) but hurt the look-alikes; not built.
* **Day filters, fitted premium exit, Worst trade column (2026-12-25, the user: "increase win %, Opt P&L, PF, reduce Max DD and worst trade")**, backtest
  only (the live Hull specs do not read them; engine and route default off). Boxes: **Skip After a Wide Day** (`prev_range`: yesterday's range ≥ × the 10-session
  average), **Wait for Today's Range** (`today_range`), **Skip if VIX Is Up %** (`vix_rise`, over its 10-session average close; `vix` = stored minutes, unknown = trades),
  **Premium Lock When Up % / At %** (`prem_be_pct` / `prem_lock_pct` = `_premium_stop`'s be / lock). The walk tries the filters. The board now books the best
  40 index rows of each chart on the option (`SHORTLIST`), tries `premium_exits` on each (never a looser stop than the page's) and shows the best 10; ★ keeps the page's own exit.
  Each trade is priced once (`price_pool`). NIFTY 2020-01-01 → 2026-12-24, cache-priced, 1 lot, #1 before → after: 3m Score 8.6 → 14.1, ₹4.92 L → ₹5.93 L, PF 1.36 → 1.56, DD
  ₹47.8 k → ₹37.4 k, worst −₹4.5 k both; 5m 15.1 → 20.4, ₹2.97 L → ₹3.89 L, PF 1.65 → 1.95, DD ₹22.3 k → ₹21.8 k, worst −₹4.5 k → −₹3.6 k; 15m 15.0 → 24.8, ₹3.16 L → ₹3.44 L,
  win 52 → 56 %, PF 1.68 → 2.04, DD ₹21.9 k → ₹15.6 k, worst −₹4.5 k → −₹3.6 k.
  **In-sample; it does not choose better rows for unseen years.** Median Score of the 10 rows, old → new search: chosen on 2020-22 and read on 2023-26: 3m 3.3 → 3.8, 5m −0.2 → −0.3,
  15m 4.1 → 2.3; chosen on 2020-24 and read on 2025-26: 3m 0.1 → 0.3, 5m −0.4 → −0.2, 15m 2.2 → 0.1. **The 5m leaders lost money later in both splits, old and new.** The filters alone on the OLD
  picks helped 3m in both splits (net ₹2.67 L → ₹3.42 L; ₹22 k → ₹97 k), 15m in one of two, 5m hardly; their thresholds were chosen with all years in view.
  **Later years check (same day, the user: "Add the check")**: box `hsLaterYears` (Off / 1 / 2 / 3 years, default 2; `later_years` on the sweep route, absent = off, so 🔎 All Best Params does not run it).
  `hso.later_check` repeats the whole search on candles ending that many years before the last, books the rows it chose on the years after, and the page lists them under each board (`hsLaterCheck`, Early / Later
  figures, USE). About twice the time. NIFTY, chosen before 25 Dec 2024, read to 24 Dec 2026: 3m 8 of 10 made money (middle ₹38 k), 5m 2 of 10 (−₹12 k), 15m 5 of 10 (₹2 k). A failure leaves the boards standing with a note.
  **Second round the same day, nothing kept**: 1,600 random settings a chart, then the real search chosen on early years and read later. Majority of 3 / 5 line lengths, a 15m / 1-hour
  Hull agreeing, a break buffer (0.15 ATR): no steady gain. Ranking the search on net instead of Score: better on index points in every split, not on options. Premium locks 10 -> 2 / 12 -> 3 / 15 -> 3 added to
  Find Best Params: same #1 rows, later years better on 15m, worse on 3m. By hand they raise win % (3m #1 with SL 12, lock 12 -> 3: win 44 -> 51 %, worst -₹4.5 k -> -₹2.4 k, DD ₹37.4 k -> ₹35.6 k, net ₹5.93 L -> ₹5.13 L).
  Tried, no help in both halves: 5 / 10 / 20 / 50-day average side, 5-day stretch, max ADX, first 30-minute range, candle body / size, days to expiry, premium targets.
  Bug fixed: `attach_option_legs` keeps only the newest 3,000 trades of a call, so a 3m board's older ones were reported as "2,045 of 9,402 not priced yet" for ever.
* **🛡 Book rules on every 🧩 Combined popup (same evening, the user: "max drawdown is very high")**: `BtCombinedReport`
  (shared by every Combined popup, Find Best Params' included) takes **Pause a row after N losses** and **Max open**
  (localStorage `bt_combined_rules_v1`, 0 = off, the default) and filters the merged book before every card, chart, panel
  and the CSV, using only trades closed before each entry; a paused row's trades are followed on paper and it resumes after
  one would have won. The ⚡ Optimize combo search and 💰 Capital still read the unfiltered book. Hull Suite 2020-26, 25 %
  premium SL: a 5-row book (3m/5m/15m leaders + 14T + 21T) ₹18.99 L / DD ₹1.29 L → pause 4: ₹18.10 L / DD ₹99 k; a 6-row
  book DD ₹1.56 L → ₹1.23 L; 1-3 rows unchanged. Its drawdowns are slow grinds (2022-23 for 15m, Mar-Sep 2026 for 3m), not
  one event. Tried per ROW and NOT kept (all lowered net ÷ DD): equity above its 5/10/20/40-trade average, pause while the
  row's own DD > ₹10-30 k, pause after 2-3 losses.
* **🌀 Hull Suite ★ group (2026-11-26; since 2026-12-05 the five rows of the live algo's table)**: a strategy-picker group of rows the user ticked on the 🧩 Combined popup
  (#14 5m 300/100/20 1:2 BE 1R; #21 / #29 15m 300/50/20 no target, break within 2 / 5). `HS_ROWS` in `backtest.js`,
  options value `hull_suite` told apart by `data-hs-row` (as the 🧲 group's `data-stb-row`); picking one fills the form
  (`hsApplyRow`: premium 250, options on, no compounding, start 2020-01-01). The group's status option is added from JS.

Tests: `tests/test_hull_suite_engine.py`.

## Smart Wheel backtest — removed

Added 2026-11-15 (Mine group, NIFTY 50 put → future + covered call, from a Kundan Prajapati / Upsurge video) and removed
2026-11-27 at the user's request: `Backtest/smart_wheel_engine.py`, the four `/api/backtest/smart-wheel{,/status,/optimise,/optimise/status}`
routes, its option, params row, Best Params panel, JS and `tests/test_smart_wheel_engine.py`. Model premiums made CAGR 6.2 %
(2015-26); Breeze-priced boards read ~5 % CAGR on 2020-26. Kept: the `[]` caching of an empty expired-strike answer in `historical_option_range`, which every option path uses.

## RSI 60-65 Breakout backtest — removed

Added 2026-11-13 (Mine group, stocks on monthly / weekly / daily RSI(14) breakouts with an EMA exit, from a Darshan Rathod
video; the /backtest default until 2026-11-15) and removed 2026-11-27 at the user's request: `Backtest/monthly_rsi_breakout_engine.py`,
the four `/api/backtest/monthly-rsi-breakout{,/status,/optimise,/optimise/status}` routes, its option, params row, Best Params
panel, JS and `tests/test_monthly_rsi_breakout_engine.py`. Its swept defaults read CAGR 15-20 % on F&O 2015-26 (in-sample,
survivorship-flattered). Kept: the shared Equity Curve / P&L Breakdown charts and `_displayResultsCore` restoring `#resultsRow1`.

## NIFTY Bi-weekly Iron Condor backtest — removed

Added 2026-11-10 (Mine group, from a Hindi video: Friday 15:15 while India VIX is low, sell 0.20-delta CE + PE on the
second weekly expiry with 200-point hedges, delta adjustments; the /backtest default until 2026-11-13) and removed 2026-11-27
at the user's request: `Backtest/biweekly_iron_condor_engine.py`, the three `/api/backtest/biweekly-iron-condor{,/optimise,/status}`
routes, its option, params row, Best Params panel, the `#bicYears` year table in `#crResults`, JS and
`tests/test_biweekly_iron_condor_engine.py`. Kept, because the Call Ratio / ATM Straddle machinery is shared: `_cr_start`'s
`frame_for(window=)` argument and `breeze_requests` counter, and the pooled Breeze history session (`_HistoryTransport`).
India VIX minutes (`fyers_INDIAVIX.pkl`) stay on disk.

## NIFTY Monthly Call Ratio backtest ("No-Brainer")

Added 2026-11-03 under 🧪 Testing on /backtest, from an interview transcript (the author trades it by hand,
zero adjustment). `Backtest/call_ratio_engine.py` (pure), routes `/api/backtest/call-ratio{,/optimise,/status/<id>}`,
panels `#callRatioParamsRow` / `#crResults` / `#callRatioOptimisePanel`, JS `runCallRatio` / `runCrOptimise`. Last
Friday of the month (or the day after the monthly expiry) at 15:16, on **next** month's expiry: BUY 1 CE at
ATM(100-step) + D, SELL 2 CE 300 above, BUY 1 CE 1000 above the sold strike. D starts at 300 and walks out in
100s while the downside credit (2·sell − buy − hedge) is above 1 % of capital; a downside debit above 1 % is
not traded. Exits on mark-to-market: +2.5 % / −3 % of capital, NIFTY closing at/above the bought strike, or 5
sessions before expiry. **Capital is the page's ₹ per set** (no historical SPAN; the author's live 5 sets ≈
₹6.6 L), so every % is on that guess.

* **Data is 5-minute bars, one fetch per contract over its whole life** (`contract_window`: a few days
  before the previous monthly expiry → the expiry), via `IciciAdapter.historical_option_range` — 2-3 Breeze
  requests a contract in its own 17-day windows (`_RANGE_CHUNK_DAYS`: ≤13 sessions = 975 bars, under the
  1,000-row cap; the shared 10-day grid took 4-5), disk-cached whole once the expiry has passed. A range
  Breeze answered **empty** (`{'Success': [], 'Status': 200, 'Error': None}` — logged as "error: 200") is
  cached as `[]`; a range with a **failed** chunk is never cached, empty or not. The first version read 1-minute bars a
  session at a time (~60 requests a month) and crawled: on 2026-11-03 in market hours a year sat at 2/12
  months after 5 minutes. The window is canonical so the backtest and the sweep share one cache entry.
* **The backtest and Find Best Params book a trade through the same `build_path` + `first_exit`**, and a
  test holds a sweep row equal to the backtest of its params. The sweep (`SWEEP_GRID`, 34,560 combos: entry
  day × min distance × sell gap × hedge gap × max credit × target × stop × exit-before × spot exit) walks
  each expiry's strike structures, builds one path per distinct strike set and replays every exit combo on it
  (~1 s CPU a month). Its cost is Breeze: ~22-30 contracts a month cold (≈800 requests a year out of the
  shared 5,000/day) — run it after hours; a re-run is cache-only. Breeze is latency-bound (the first
  year-long sweep, 2026-11-03 in market hours: 1,116 requests in 60 min on 3 threads), so `_cr_workers` runs
  3 threads 09:00-15:45 IST (the live algos share the 1.5 req/s pacer) and 8 outside.
* **A month still to expire is priced on the listed expiry** (`contract_expiry(..., listed)`, from the
  ICICI master): 2026-11-24 is Guru Nanak Jayanti, the contract expires the 23rd, and asking Breeze for the
  24th came back empty for every strike. Settled months keep the date their sessions give them.

Tests: `tests/test_call_ratio_engine.py`.

## NIFTY ATM Straddle backtest — monthly or weekly (was the weekly ATM Straddle / Option Selling)

The ⚖️ straddle in the Mine group on /backtest. **Monthly since 2026-11-03**: once a month on the Entry Day box
(`entry_day`: last Friday by default, last Mon–Thu, or `after_expiry` — `call_ratio_engine.entry_days`) at
15:15, SELL the ATM CE + PE (50-step) of NEXT month's expiry; both legs out together at +`target_pct` /
−`stop_pct` (5 / 5) **% of the premium collected**, marked on 5-minute closes (the backtest also reads seconds, below). **A position trade: no exit time**
(dropped the evening of 2026-11-03, with the exit-before-expiry box) — only a contract that reaches its expiry
untouched is closed, at that day's last 5-minute close, reason `Expiry`. Until then it was a weekly 09:20 → 15:14 intraday straddle with a ₹
stop per leg; the strangle that preceded it (OTM / SL % / re-entry) went 2026-11-01. Both left their names:
`Backtest/option_selling_engine.py`, the `/api/backtest/option-selling*` routes and the `#optionSellingParamsRow`
/ `os*` ids.

* **Exit Check since 2026-11-05: 1 minute · 3 minutes · 5 minutes** (`CHECK_SECS`, `fine_exit`, `check_steps`: a span's close stamped at its
  last second). 1-second and 30-second went the same evening: their data was only ever there for part of a run (a row needed ~800-1,500 requests,
  half its bars read closes meanwhile). Old values, and Saved rows carrying them, read 1 minute (`OLD_CHECKS`); the 1-second slices are still on disk, unused.
  A bar's highs/lows bound what the MTM can have reached (`mtm_bounds`), and only a bar that could reach a level is read on the finer chart. The exit books
  that close's real prices, not the level. A leg yet to print today does not count at the open. A bar without data reads its 5-minute close and is counted (`bars_unchecked`); a backtest may spend
  `_cr_second_budget()` requests (400 in market hours, else 1,500) and a re-run carries on from the cache. Adjustments and the entry stay on 5-minute closes.
  **A session's first `open_settle_secs` (60, the Open Settle box, 0-300) are not read, but the close that ends them is** (until the evening of 2026-11-05 the first candle's stamp, a second short, kept it out): 2026-02-03's 25100 CE printed 1049 / 1242 / 921 / 800 / 732 in its first 5 s with ~700 of intrinsic. At 1 minute it exits 09:16:00 on CE 603.60 / PE 20.85. StockMojo's "09:16" row (CE 655.15 / PE 13.15) is the candle NAMED 09:16, which closes at 09:17:00.
  **Exit times are the close's real time** (`_STAMP_TO_CLOSE`): inside the engine a close keeps its span's last second so it stays in its own 5-minute bar, and the time shown is one second on: 09:16:00, 09:18:00 at 3 minutes, 09:20:00 at 5.
  **The live straddle does not wait 60 s**: its first read is 09:15:05-09 (`_OPEN`). Kept on purpose (decided 2026-11-05): of 25 straddles through a 25 % stop at the first poll (461 cached openings), 22 were still through at 60 s and 1 stayed back inside for 15 min; nothing rests at the broker during a wait.
  Same weekly row: 1m ₹1,18,014 · 3m ₹1,09,538 · 5m ₹92,848. A coarser check is not a safer one: it books later prices, not truer ones.
* **Find Best Params sweeps each Exit Check on its own chart** (`SWEEP_CHECKS`: 5m, 1m, 3m; since the evening of 2026-11-05). The whole grid, its own `Fold` and its own `board`, one chart at a time, so a chart's best rows are not the 5-minute winners re-read. It was a re-check of the 5-minute board until then. `fine_sweep` puts a path's MTM on every close of the chart and decides every combo at once (`_first_hits`, shared with `first_exits`), capped at each bar's own high/low (`up` / `down`) because `fine_exit` does not read a bar a level cannot reach; a test holds it equal to `run_trade` combo for combo, and on real data 4,800 sampled combos differed in none. ~17 ms a path, ~74,000 paths: ~20 min of CPU a chart, on top of 5 minutes' ~4, so run it after hours.
  **Its cost is 1-minute data: 56,754 contract-days for 2019-26** (weekly 16,769, of which 13,341 on disk on 2026-11-05; monthly 42,137, 5,844 on disk; 3m re-uses them), one request each. `_cr_sweep_budget()` spends 400 in market hours, else 3,500, weeks first. A row with a bar short of data shows ≈ (`complete`, `bars_unchecked`; it counts every bar up to the exit, so it can be cautious) and its figure moves as data arrives: Recalculate carries on from the cache. `rank_board` lists complete rows by net, then the part-read, then the 5-minute rows last whatever they earn; set to 5 minutes the box runs that chart only.
* **A part-read figure (≈) is not final, and that is the only way a row and its backtest differ.** Same data: board, sweep and backtest agree to the rupee. Rewinding the 1-second cache by `slices.saved` reproduced a Saved ₹5,75,010 / PF 2.15 exactly. Each run's fetches move the next read. Saved and the backtest result carry the ≈.
* **It runs on the Monthly Call Ratio's machinery** (below): `call_ratio_engine`'s calendar (`entry_days`,
  `contract_expiry`, `contract_window`, `exit_day`), and the routes go through `_cr_start` (`parse=_os_parse`,
  `frame_for(expiry, strike, right)`), so tasks live in `_cr_tasks` and the option-selling status routes
  delegate to `call_ratio_status`. Two contracts a month, cached like the call ratio's.
* **A price "at" a time is the close of the 5-minute bar that has finished by then** (15:10 bar for 15:15),
  for the entry and the ATM spot. **Target/stop fill AT the level** (`exit_fill`, legs
  interpolated between marks) — until the evening of 2026-11-03 they booked the crossing bar's close, −6 to −9 % on
  a −5 % stop; a session that OPENS past the level fills at that open, `Stop loss (gap)`.
* **`contract_window` starts 10 days before the previous expiry** (was 3) — a last Friday that falls before
  its own month's expiry (Fri 09-25 vs Tue 09-29) opens the month after, and 5 of 12 entries in 2025-26 sat
  outside the old window as "No ICICI premium at entry". The Call Ratio had the same hole; its cache keys moved.
* **Adjustments** (added 2026-11-03, `adjust` / `adjust_pts` / `max_adjust`, default none / 200 / 2): when a
  NIFTY 5-minute close is `adjust_pts` from the centre (the sold strike, then the last adjustment's ATM), at that
  close `roll_untested` buys back the profit leg and sells that side at the new ATM, `recenter` re-sells both
  there, `hedge` BUYS the losing side there (once a side); never on the expiry day, and a new strike with no
  premium at that bar waits for the next one. The path is a list of legs (`build_path` → `_adjust` →
  `_assemble`; closed legs freeze at their closing mark), target/stop stay % of the FIRST premium, brokerage is
  ₹100 per leg traded (`legs_traded`), and a stop/target on the adjustment's own bar wins (it is a level fill
  inside the bar; the adjustment is at the close).
* **Weekly cadence** (`cadence='weekly'`, the page's **Expiry** box, added the evening of 2026-11-03): one trade a
  WEEK on `entry_day` Monday … Friday (the session before it in the same week on a holiday) or the session after
  each weekly expiry, selling the ATM CE + PE of the first weekly expiry AFTER the entry (`weekly_expiry`); NIFTY
  weeklies exist from 2019-02-11 (`WEEKLY_SINCE`, earlier weeks skip). The sweep's period is the ISO week
  (`entries_by_month(..., cadence='weekly')`). A weekly-only expiry is fetched over its own fortnight
  (`call_ratio_engine.contract_window` → `is_weekly_expiry`, judged on the expiry WEEKDAY of its week so a
  holiday-moved monthly stays monthly); a monthly expiry keeps its window, so both cadences share that cache.
* **🔖 Save** (2026-11-04): the Best Params board's 🔖 column saves a row to the page's 🔖 Saved list
  (`window.BtSaved`, localStorage `bt_saved_strategies_v1` — this browser only), keyed on every swept setting
  plus the range the board ran on; the Saved list's USE fills the straddle form (`applyStraddleOptResult`).
* **Compounding** (backtest only, added 2026-11-04; `compounding` / `start_capital` / `capital_per_lot`, ₹2.5 L / ₹2.5 L since 2026-11-04 — ₹2 L before):
  `compound()` re-sizes each trade to ⌊balance ÷ per lot⌋ lots (min 1, max `MAX_LOTS` 27 = the freeze size),
  the balance being the start plus the net ₹ of trades already CLOSED at that entry (a monthly trade still open
  when the next is sold has not paid yet); ≤ 0 stops with 'Capital exhausted'. Brokerage is per leg, so it does
  not scale. Find Best Params still ranks at a fixed lot.
* **Skip one-night trades** (`skip_one_night`, weekly only, added 2026-11-04; a sweep key, On rows reuse the Off
  rows and blank the weeks whose expiry is the next session — no extra paths or contracts). Why: Mon 2026-02-02
  sold the 25100 straddle for 188.95 expiring Tue 02-03; NIFTY opened +713 (25,097 → 25,810) and it lost
  −₹56.8 k (−462 %), all of that month's −₹57 k. Since the 2025-09-01 Tuesday expiry, EVERY Monday weekly entry
  is a one-night straddle, so a 7-year board topped by Monday rows is mostly Thursday-expiry history — "Monday +
  skip" has not traded since then. Selling the week after instead (tried) was worse: the 8-day straddle took
  the same gap (−213 %). Under Tuesday expiries (Sep 2025 – Nov 2026) the best weekly was Thursday · hedge_roll 100
  · T40/S12 · lock 15→0: ₹1.50 L, DD ₹6.7 k, worst month −₹2.9 k. The gap fill books the first bar's OPEN, and
  that 09:15 CE print was 1,050 against ~710 intrinsic (bar close 699) — about ₹23 k of the −₹56.8 k is the
  auction print; left as is (filling at the bar close helped Monday rows and hurt Wed/Fri ones).
* **`hedge_roll`** (added the evening of 2026-11-03) does `hedge` and `roll_untested` at the same trigger —
  the same strikes, so it costs no extra contracts.
* **Profit lock** (`lock_at` / `lock_to`, % of premium, 0 = off): from the bar after a 5-minute CLOSE at/above
  `lock_at`, a stop rests at `lock_to` (filled at the level, at the open on a gap), reason `Profit lock`;
  it counts only while above the ordinary stop. Pure exit logic — no contracts.
* **Wings** (`wings`, points, 0 = none): BUY the CE `wings` above / the PE `wings` below at entry (iron fly);
  the % are then of the NET credit (`premium` = sold − wings, `sold_premium` kept beside it); a missing wing
  skips the month. **A backtest box only, not in the sweep**: over Dec 2019 – Nov 2026 ±300 / ±500 never beat
  the same setups without them on net or net ÷ DD, and they cost ~2 contracts per entry day.
* **Find Best Params** sweeps **both Expiry choices** (`CADENCES`, the first `SWEEP_KEYS` field; the page's own
  Expiry box is not read) × entry day × skip one-night (weekly) × `WINGS` (0) × `ADJUST_VARIANTS` (none + 4 types × 7 trigger points) ×
  target × stop × `LOCKS` (off + 7; a lock at/above the target is not a combo) = 289,710 combos, one path per
  (period, entry day, wings, adjustment) (`score_month` → `score_expiry`). Each cadence is folded oldest first
  on its own and needs half of ITS periods closed (`Fold.rows({cadence: n})`; weeks before 2019-02-11 are
  not periods). A weekly year is ~950 contracts cold (~10 min); Nov 2025 – Nov 2026 is warm.
  **Cached, its CPU is ~0.3 s a month / 0.2 s a week** (was ~2 s / 1.2 s until the night of 2026-11-03):
  `score_expiry` keeps one `cache` per entry (the bar grid, each contract on the grid, each leg's arrays)
  across the 29 adjustment variants, `first_exits` decides every target/stop/lock combo of a path at once
  (running max/min + searchsorted; a test holds it equal to `first_exit` combo for combo), and each distinct
  (bar, reason, level) is booked once. 1.5 M real combos and the whole 83-month board came out identical. Months are folded oldest first as
  they finish (`Fold`, the shared rank's scoring plus `net_dd` = net ÷ max DD) so a long range never holds
  every month's combos; the board (`board`) is the top 100 by net plus the top 100 by net ÷ DD among combos
  earning ≥ ¼ of the best net. A test holds sweep rows equal to the backtest of their params.
  **Its cost is the adjustment strikes**: ~36 contracts a month cold (every 50-strike NIFTY crossed, both
  sides), ~7 s each at Breeze's pace — a year is ~430 contracts / ~1 h; 2020-26 (~3,000) is over a day's
  5,000-request quota, so warm it a year at a time after hours. Dec 2019 – Nov 2026 is warm (2,694
  contracts, plus the ±300/±500 wings); cached, the 83-month sweep is ~4 min of CPU.
* **What the 2019-26 sweep said** (lot 65): best net Last Wed · roll 100 · T50/S20 ₹4.71 L (DD ₹54.5 k), and
  with a 30→10 lock ₹4.50 L (DD ₹50.8 k); steadiest Last Tue · hedge 100 · T20/S8 · lock 15→0 ₹2.66 L with
  DD ₹12.5 k — ₹1.26 L / ₹1.40 L in each half (Dec 2019 – May 2023 / Jun 2023 – Nov 2026) at the same DD.
  A lock cut DD 30-40 % on most roll / re-centre rows for a few % of net.

Tests: `tests/test_option_selling_engine.py`.

## Heikin-Ashi + SuperTrend backtest — removed

Removed 2026-11-01 (it sat under 🧪 Testing on /backtest): `Backtest/ha_supertrend_engine.py`, the two
`/api/backtest/ha-supertrend{,/status/<task_id>}` routes, its option, params row (`#haSupertrendParamsRow`),
logic card, JS and both test files. It was a daily many-stock run that borrowed the Weekly CPR Breakout ₹
cards (`isWcb`); those are Weekly CPR Breakout's alone again.

## Pivot Confluence backtest — removed

Removed 2026-11-01, after Scalp Pullback (both sat under 🧪 Testing on /backtest):
`Backtest/pivot_confluence_engine.py`, the three `/api/backtest/pivot-confluence{,/optimise,/optimise/status/<id>}`
routes, its option, params row, Best Params panel and JS. **Kept on purpose: the Lots / Lot Value row**
(`#pivotConfluenceLotRow`, `pcLots`, `pcLotValue`, `updatePcInvestment`, the `isPc` ₹-card switch) — about ten
other backtests (ST Touch Break, Simple Trader, MA HTF, the Quantman ones) "share the Pivot Confluence Lots
boxes" and still do, under the old ids. Its `*_pc_multiTF_*` sweeps are dead entries in `rtp_opt_cache.json`.

## 2-Min EMA Scalp Pullback backtest — removed

Removed 2026-11-01 (it sat under 🧪 Testing on /backtest): `Backtest/scalp_pullback_engine.py`, the
three `/api/backtest/scalp-pullback{,/optimise,/optimise/status/<id>}` routes, its option, params/lot rows,
Best Params panel and JS. Kept: `_sp_instrument_token` in `api.py` is the index → token map about fifteen
other backtests call, and still carries the name. Its old sweeps (`*_sp_multiTF_*` keys) are dead entries in
the shared `rtp_opt_cache.json`.

## NIFTY Matrix Calendar backtest — removed

Added 2026-11-06 (Mine group, the default on /backtest) and removed 2026-11-07 at the user's request; the commit that added it is `adee85a`.
`Backtest/matrix_calendar_engine.py`, the three `/api/backtest/matrix-calendar*` routes, its option, panels, JS and tests went, and `st_all_indicators` was the default again until the Bi-weekly Iron Condor (above) took it on 2026-11-10.
With its Min IV 20 it traded 62 of 338 Mondays (2020-26), +₹16,961, three-quarters of that from seven 2026 trades, and none in 2023. Its cached Breeze contracts stay on disk, as any cached contract does.

## RSI Credit Spread / Iron Condor backtests — removed

Both added 2026-11-01 and removed the same day: `Backtest/rsi_credit_spread_engine.py`,
`Backtest/rsi_iron_condor_engine.py`, the four `/api/backtest/rsi-{credit-spread,iron-condor}*` routes,
their /backtest options, panels and JS, `icici_data_service.historical_option_daily` (Iron Condor was its
only caller) and both test files. `Pine script/RSI Iron Condor 1-1 Strategy.pine` is a TradingView script,
not part of the app, and was left.

## Orders at Fyers (2027-01-01)

⭐ Best score #1 is meant for Saranya (Fyers), slot 3. No Fyers order had ever gone out from this app, and the path could not have worked. **Tested only on a made-up Fyers** (`tests/test_fyers_orders.py`).

* **Always build the service with `FyersOrderService.for_broker(user, slot, session)`**: it picks the order app, its token and the static IP. Since 1 April 2026 an app ending in -100 reads data only; orders need the "Algo Trading App" (-200),
  with the IP whitelisted at Fyers (changeable once in 7 days). `BROKER_<i>_ORDER_APP_ID` / `_ORDER_SECRET_KEY` are that app; its token is saved as `_ORDER_ACCESS_TOKEN`. The slot's `APP_ID` stays the data app the algos read candles with.
  With an order app set and not logged in, orders are refused, never sent through the data app. One click on Fyers login does both (`/auth/login/fyers`, then `?app=order`).
* **Static IP**: orders only, through `STATIC_IP_*`, or the slot's own `BROKER_<i>_STATIC_IP_KEY|SECRET|HOST`. staticip.in refused Fyers that day ("403 Domain Not Allowed"): `api-t1.fyers.in` must be allowed there. Never sent direct instead.
* Place / modify / cancel are POST / PATCH / DELETE `/orders/sync`; `/orders` is the book. **Type 3 is SL-M, 4 is SL (trigger and limit)**; they were swapped. A refused SL-M rests as an SL with its limit 10 % past the trigger.
* `settle()`: Fyers accepts an order and may reject it a moment later. A strategy's buy counts only once filled (one still resting after 4 s is cancelled); a sale refused, rejected or resting raises.
* A refused Fyers sale is sent again every 15 s, 40 times (`StBbRsiAlgo._retry_exit`), capped at what Fyers says is held; so is the cancel of a stop left after the sale. **Zerodha legs are not retried**, as before: an alert, then by hand.
* `split_quantity_by_freeze_limit` read `NSE:NIFTY…` as lot 1 and cut a 65 sale into 27 + 27 + 11, which the exchange would refuse.

## The env file is read by threads and rewritten whole

`env/<user>.env` holds the broker credentials and every per-account flag.
Every broker login and the Algo tabs' toggles rewrite it in full, while the
algo threads, the Telegram listener and every request read it through
`UserEnvManager`'s process-wide cache.

Until 2026-09-23 the write truncated in place and the read was an ordinary
`open()`, so a reader that arrived mid-write parsed a **prefix** and cached
it as the whole file — every flag below the cut then read as unset for the
life of the process, until an unrelated save happened to clear the cache.
That silently skipped four live Telegram calls with "no broker has
`BROKER_N_TG_ACTIVE=true`" on 2026-09-21 (12:08, 13:06) and 09-22 (09:18,
09:21): the prefix reached `BROKER_1_TYPE` but stopped before
`BROKER_1_TG_ACTIVE`. Now:

* `_atomic_write_lines` replaces the file (temp, fsync, `os.replace`), so a
  reader sees either the old file or the new one, never half of one;
* `_read_env_file` takes the size before and after and only trusts a read
  that accounts for the whole file — three failures return `None` and the
  caller **caches nothing** rather than caching a prefix;
* the cache is only ever replaced wholesale under `_cache_lock`;
* `take_call` treats "no eligible broker" as suspect: it clears the cache,
  re-reads the file and only then skips the call.

The cache is still only invalidated by a save, so a **hand edit** of
`env/Mine.env` needs a restart to be picked up reliably.

Tests: `tests/test_user_env_reads.py`.

## `oi_data.db` and "database is locked" (2026-12-10)

One 5.9 GB SQLite file (OI history, notifications, crossover scan, watchlists, value screener) in rollback-journal mode:
**a read blocks every write for as long as it runs**, and a writer gives up after 5 s. `oi_history` had no index, so each
read (the OI-Profile max-pain query in api.py, the IV-crush check, the latest snapshot) scanned the whole file, 6-9 s cold;
that day writes failed all through the session (notifications 500, OI snapshots, the OIX scan). `idx_oi_history_symbol_ts`
(symbol, timestamp), made by `OpenInterestService._init_db_schema`, takes them to ~2 ms. A new query on a big table here
needs an index: check `EXPLAIN QUERY PLAN` says SEARCH, not SCAN. Test: `tests/test_oi_history_index.py`.

## Candle Breakout — option legs in market hours (2026-11-24)

`_sc_price_real` (api.py) is the one path the BACKTEST and the Find Best Params board price
through. Only the newest `_sc_option_leg_cap()` trades (300 in market hours, 3,000 after) may
spend Breeze requests; **the older ones are priced from the disk cache alone**
(`cache_only=True` through `price_trades` → `attach_option_legs` → `legs_at`, and
`historical_option_window(cache_only=True)` for the 30s second-reads), never dropped. Until then a
market-hours 30s backtest read 291 trades where the board read 1,547. In market hours the board
also serves a full after-hours board of the same sessions (`_full_board_key`), even on Recalculate.
Checked on real cache: row 2 · 1:2.5 · both re-priced cache-only = 1,547 trades, +4,215.68 pts,
PF 1.34, DD 475.92 — the board's numbers exactly.

## CPR Logic page — option legs

The CPR Manual vs Chart grid lives on **`/cpr-logic`** (`templates/cpr_logic.html`,
`static/js/cpr_logic.js`; moved off the Trend page 2026-09-19, which keeps
only its `.td-*` chrome in `static/css/trend_detection.css`). The sheet
(`service/cpr_backtest_service.py`, `Backtest/cpr_manual/<SYMBOL>.json`) is
written in NIFTY points, but the order that would go out is an option, so
a second call, `GET /api/trend/cpr-backtest/options[&premium=150|200|250|300]`
(`service/cpr_option_service.py`), prices every trade's leg: **CE for a BUY,
PE for a SELL, the weekly expiry running that day**, the strike whose
premium at the entry minute was nearest the page's strike dropdown
(**default ≈200**; "Current strike" is ATM to the entry) (`pick_strike` walks the
ladder from ATM, one Breeze request per strike looked at), read off the
contract's own 1-minute candles.
The index trade is replayed on 1-minute index bars (fill from the bar after
the 5-minute setup candle, then first of target/SL) and the premium is the
option's close at those minutes; a level never reached is an estimate
(`≈`, the entry premium moved by the day's least-squares delta), never a
fill. Only Breeze serves an expired contract, so the columns need an ICICI
login and say `ICICI login` without one. One Breeze request per trade,
disk-cached per settled session (`icici_data_service.historical_option_minutes`),
so the first read of the sheet is ~70 s and later ones are instant. Tests:
`tests/test_cpr_option_service.py`.

**With no Breeze session the option legs price from the disk cache** (since 2026-11-15, when Breeze refused
sessions all day with "Unable to retrieve customer details"): `_option_minutes_fetcher` falls back to
`_cached_option_minutes_fetcher`, which reads `icici_option_slices.db` alone. A contract-session not cached raises
`OptionCacheMiss`, which `pick_strike` re-raises instead of skipping the strike — skipping it would quietly price
the trade on a different strike than a connected run picks — so that trade is left unpriced and the result says
`cache_only`. Every backtest that calls `legs_at` / `attach_option_legs` gets this. Tests:
`tests/test_option_cache_only.py`.

## Swing Momentum value graph

The 📈 icons on Live Watch (header = every config, broker row = that slot,
card title = that config) plot **Invested vs Current, one point per day**,
from `algo/swing_momentum/sm_daily_values.csv` — a tracked sheet, one row
per config per day, keyed by `(date, config_id)` and carrying the broker
slot so a removed config keeps its past. The `sm_daily_values_record` job
writes the close at **15:35 IST**; `/signal/<id>` upserts today's row every
time it prices a card (weekdays only), so the last point tracks the market
while the page is open. **Snapshot now** in the popup is the same write, by
hand. Nothing is backfilled: the graph starts the day the sheet did. The
maths (`series()` carries a config missing one day forward inside its own
span, never outside it) is in `sm_value_history.py`, tests in
`tests/test_sm_value_history*.py`; `conftest.py` points every test at a
scratch sheet because `/signal` writes as a side effect.

## EMA Confluence live mode

`algo/ema_confluence/` is a multi-day **futures** swing (NRML, carried
overnight, rolled 3 sessions before expiry). Since 2026-09-15 it places real
orders when:

```
EMA_CONFLUENCE_MODE=live        # default paper — simulated fills at the future's LTP
BROKER_N_EMA_ACTIVE=true        # per account, with BROKER_N_ACTIVE=true; zerodha/fyers ONLY
BROKER_N_EMA_LOTS=1             # per account; falls back to EMA_CONFLUENCE_LOTS
EMA_CONFLUENCE_ACTIVE=true      # the kill-switch still gates every entry
```

A flagged Dhan/Kotak/ICICI slot is refused with an error at thread start —
neither has a futures order path here. The mode is read once, at thread
start (08:30), like the other flags; a change needs the after-hours restart.

Two things are load-bearing:

* **The leg decides, not the flag.** Every live holding is a `broker_legs`
  entry on the symbol's state (broker slot, tradingsymbol, order ids, filled
  qty/price). A position with legs is flattened at the broker even after
  `EMA_CONFLUENCE_MODE` goes back to paper — and a broker whose
  `BROKER_N_EMA_ACTIVE` was turned off while holding a leg still gets a
  session for the exit. A paper position (no legs) is never sold at a broker.
* **An exit, once decided, is finished.** SL/Target set `exit_pending` on
  the symbol and the tick retries any leg the broker refused until every leg
  is flat, whatever spot does meanwhile; the trade is booked only then, at
  the qty-weighted real fill. A roll is the same on the near month, then a
  re-entry on the far one; if the far entry fails the account is flat and
  the symbol goes back to `pending_scan` with an alert.

Order failures raise `ema_confluence_order_failed` (bell + Telegram) once per
symbol per day. Tests: `tests/test_ema_confluence_live.py`.

## ST + BB + RSI live algo — removed

The three **ST + BB + RSI** tabs (NIFTY / BANKNIFTY / SENSEX) were removed on 2026-10-25: tab
and `algo_stbb.html`, the 15 `/api/algo/st-bb-rsi*` routes, the `stbb` / `stbb_bn` / `stbb_sx`
dispatcher strategies and their `_auto_sl` line, and the start of their three threads. The
**Backtest** strategy (`Backtest/st_bb_rsi_engine.py`, `/api/backtest/st-bb-rsi*`) stays.
Deliberately still there because Simple Trader subclasses it: `algo/st_bb_rsi/st_bb_rsi_algo.py`
(`StBbRsiAlgo`, `Profile`; `NIFTY` is only its default profile), `service/st_bb_rsi_live_engine.py`,
`_register_stbb_routes` (Simple Trader's routes), `static/js/algo_stbb.js` and the `stbb_start` /
`stbb_watchdog` jobs (now Simple Trader's). The `STBB_*` / `BROKER_N_STBB_*` env variables and the
`st_bb_rsi*_state/_trades_history.json` files are dead but untouched. Tests that still cover the
base: `tests/test_st_bb_rsi_live.py`, `tests/test_st_bb_rsi_engine.py`.

## Removed algos

The EMA RTP live algo (five timeframe variants, `algo/rtp_railway_track/`)
was removed on 2026-09-15, with its `/api/algo/rtp*` routes, Algo-page tab,
scheduler jobs and tests. Its **backtest** went the same evening:
`Backtest/rtp_backtest_engine.py`, the `/api/backtest/rtp*` routes and the
RTP strategy on `/backtest`. Two things kept the name: the shared optimiser
cache is still `app/utils/rtp_opt_cache.json` (2nd-Candle and other
sweeps write it; Scalp / Pivot did until 2026-11-01), and `#rtpStatsRow` is still the id of the shared Row-2
stat cards. The per-user `EMA_RTP_*` / `RTP_*_STRIKE_MODE` /
`BROKER_N_RTP_*` variables were dropped from `env/Mine.env` on 2026-10-20
(backup `scratch/Mine.env.bak-20261020-rtp`); nothing reads them. EMA Confluence (`algo/ema_confluence/`) was **not**
removed — it is a separate algo and still runs (see "EMA Confluence live
mode" above).

**2nd 30s Candle and CPR Logic, the live algos only (2026-12-10, the user's ask)**: `algo/second_candle/` and
`algo/cpr_logic/` code (`second_candle_algo.py`, `sc_live.py`, `cpr_algo.py`), `service/cpr_live_engine.py`, their /algo
tabs, ⚖ Compare readers, 📅 Events switches, dispatcher strategies (`'sc'`, `'cpr'`), jobs (`sc_algo_start|watchdog`,
`cpr_logic_start|watchdog`) and 14 routes (`/api/algo/sc/*`, `/api/algo/cpr-logic/*`, `/api/algo/<key>/strike-mode`,
`/api/algo/live-configs`; inventory 655 → 641). **Kept**: the 🕒 Candle Breakout backtest (`second_candle`, its 30-second
history job `sc_30s_backfill`, its `_sc_*` helpers in api.py) and the **/cpr-logic page** with its sheet, rule and option
pricing — neither was the live algo. The live strike picker the Simple Trader chassis borrowed from the CPR engine is now
`service/live_strike.py`. Books stay on disk, unread: `algo/second_candle/sc_trades_{history,all_history}.json`,
`algo/cpr_logic/cpr_trades_history.json` (tracked) and the two state files. Dead in `env/Mine.env`, read by nothing:
`SC_*`, `CPR_*`, `BROKER_N_SC_*`, `BROKER_N_CPR_*`, `ALGO_SC_DATA_PROVIDER`, `ALGO_CPR_DATA_PROVIDER`.
