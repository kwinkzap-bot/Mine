"""Page routes for rendering templates."""
from flask import Blueprint, render_template, session, redirect, url_for, jsonify, send_from_directory, current_app, request
from functools import wraps
import os
from trading_app.app.utils.user_auth import require_user_auth

pages_bp = Blueprint('pages', __name__)

def login_required(f):
    """
    Decorator to require Zerodha API login for a page.
    This checks for broker API access token.
    Note: This is separate from user authentication (username/password).
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        from flask import request as flask_request
        # Check session first, then fallback to environment variable
        access_token = session.get('access_token') or os.getenv('ACCESS_TOKEN')
        
        if not access_token:
            # For API requests, return JSON error instead of redirect
            if flask_request.path.startswith('/api'):
                return jsonify({
                    'success': False,
                    'error': 'Zerodha API authentication required. Please login first.',
                    'auth_error': True
                }), 401
            # For page requests, redirect to Zerodha login
            return redirect(url_for('auth.login'))
        
        # Ensure session has the token for consistency
        if 'access_token' not in session:
            session['access_token'] = access_token
            session.permanent = True
        
        return f(*args, **kwargs)
    return decorated_function

@pages_bp.route('/')
@require_user_auth
def index():
    """Home page - requires user authentication."""
    return render_template('index.html')

@pages_bp.route('/debug/status')
@require_user_auth
def debug_status():
    """Debug status endpoint - requires user auth."""
    
    access_token = session.get('access_token') or os.getenv('ACCESS_TOKEN')
    env_token = os.getenv('ACCESS_TOKEN')
    
    return jsonify({
        'status': 'ok',
        'session_token': access_token[:20] + '...' if access_token else None,
        'env_token': env_token[:20] + '...' if env_token else None,
        'message': 'Flask app is running - use /auth/login if you see 403 errors'
    })

@pages_bp.route('/cpr-filter')
@require_user_auth
@login_required
def cpr_filter():
    """CPR filter page."""
    return render_template('cpr_filter.html')

@pages_bp.route('/scanners')
@require_user_auth
@login_required
def scanners():
    """Scanners page — same CPR-based filter view, under its own dedicated route."""
    return render_template('cpr_filter.html')

@pages_bp.route('/options-chart')
@require_user_auth
def options_chart():
    """Options chart page."""
    return render_template('options_chart.html')

@pages_bp.route('/open-interest')
@require_user_auth
@login_required
def open_interest():
    """Open interest chart page - displays options OI data."""
    return render_template('open_interest_chart.html')

@pages_bp.route('/oi-profile')
@require_user_auth
@login_required
def oi_profile():
    """OI Profile – NIFTY candlestick chart + OI profile bars."""
    return render_template('oi_profile.html')

@pages_bp.route('/oi-crossover')
@require_user_auth
@login_required
def oi_crossover():
    """OI Crossover scanner – now a Dashboard tab (it was an Algo tab before).

    Kept as a redirect rather than deleted: it was a top-level nav entry, so
    bookmarks and any link out to it still land on the scanner.
    """
    return redirect(url_for('pages.dashboard') + '#oi-crossover')

@pages_bp.route('/orderplacement')
@require_user_auth
@login_required
def order_placement():
    """Order Placement — hand-fired option orders to the OP-enabled brokers.

    Its own page rather than another panel on OI Profile: the orders it places
    route on their own flag (BROKER_N_OP_ACTIVE), and the page they are placed
    from is where they stay visible and editable until they fill.
    """
    return render_template('order_placement.html')

@pages_bp.route('/ema-rsi-filter')
@require_user_auth
@login_required
def ema_rsi_filter():
    """EMA/RSI Filter is now merged into CPR Filter - redirect there."""
    return redirect(url_for('pages.cpr_filter', tab='ema'))

@pages_bp.route('/dashboard')
@require_user_auth
@login_required
def dashboard():
    """Dashboard — PCR, FII Sector, Swing Trade and the embedded pages."""
    return render_template('dashboard.html')

@pages_bp.route('/backtest')
@require_user_auth
@login_required
def backtest():
    """Backtest Strategy page."""
    from trading_app.service import one_min_scalp_set as oss, overnight_momentum_set as oms
    from trading_app.service.fno_contracts import index_lots
    from trading_app.Backtest.st_bb_rsi_engine import LIVE_ORDER_DELAY
    return render_template('backtest.html', mine_live=_mine_live_tabs(), pf_own=_pf_own_rows(), bm_live={'name': oms.NAME, 'since': oms.SINCE, 'rows': oms.ROWS},
                           msc_live={'name': oss.NAME, 'since': oss.SINCE, 'rows': oss.ROWS}, index_lots=index_lots(),
                           order_delay=True, live_order_delay=LIVE_ORDER_DELAY,        # this server reads `order_delay`; the page hides the box from an older one
                           st_full=3)       # this server reads the extra boxes of ⛏️ Mine → 🎓 Simple Trader


def _mine_live_tabs():
    """The ST Touch Break sub-tabs (NIFTY 8-15, SENSEX 19-31 + 69, BANKNIFTY 32-40) as the numbers a Backtest row carries, so 🔖 Saved
    can name the live tab a saved row runs as. These are the specs' numbers, not ST<n>_* overrides. A row without VWAP side /
    breakeven / lock / premium SL carries them off, so picking it clears what an earlier row set."""
    from trading_app.service.simple_trader_live_engine import MINE_TABS, RETIRED, SPECS, mine_serial
    out = []
    for n, key, _p in MINE_TABS:
        sp = SPECS.get(n) or RETIRED[n]        # retired from /algo on 2026-12-08; the 🧲 rows still read them
        out.append(dict(_touch_break_row(sp), key=key, serial=mine_serial(n)))
    return out


def _touch_break_row(sp):
    """One ST Touch Break spec as the numbers the Backtest form carries."""
    pr, fx = sp.params, sp.fixed
    return {'n': sp.n, 'tab': sp.tab, 'symbol': sp.symbol,
            'premium': sp.premium, 'direction': fx.get('direction', 'both'),
            'timeframe': f'{sp.bar}minute', 'st_period': pr['st_period'], 'st_mult': pr['st_mult'],
            'modes': fx.get('modes', 'bounce'), 'stop_mode': 'touch' if pr.get('stop_touch') else 'close',
            'min_wick_pct': pr['min_wick_pct'], 'touch_tol_pct': pr['touch_tol_pct'],
            'min_body_pct': pr['min_body_pct'], 'outside_bar': fx.get('outside_bar', 'close'),
            'entry_start': sp.entry_start, 'entry_end': fx.get('entry_end', '15:14'),
            'exit_cutoff': fx.get('exit_cutoff', '15:14'), 'max_trades_per_day': sp.max_trades,
            'vwap_side': bool(fx.get('vwap_side', False)), 'min_adx': 0, 'target_rr': 0, 'trail_atr': 0,
            'breakeven_rr': pr.get('breakeven_rr', 0), 'lock_to_rr': pr.get('lock_to_rr', 0),
            'sl_pct': sp.sl_pct}


def _pf_own_rows():
    """The portfolio tabs whose rows are numbers of their own (📈 Highest return #1, 2026-12-10) for /backtest's group of
    that name: {id: {title, rows}}, each row read off its live spec, so the backtest of a row IS what /algo trades.
    `kind` = which form it fills: 'stb' ST Touch Break, 'sai' ALL Indicators, 'hs' Hull Suite, 'stf' 🎓 Simple Trader,
    'st' the old Simple Trader `st` (1-7). 🏆 / ⭐ (hand-kept lists in backtest.js) send only their 🎓 Simple Trader rows."""
    from trading_app.service.simple_trader_live_engine import MAX_OPEN, OWN_PF, PF_TABS, PORTFOLIOS, SPECS, family, pf_serial
    gates = (('st', 'ST'), ('rsi', 'RSI'), ('bb', 'BB'), ('wr', '%R'), ('cci', 'CCI'), ('ema', 'EMA'), ('pivot', 'PP'),
             ('cpr_narrow', 'CPR'))
    out = {}
    for pf in PF_TABS:
        rows = []
        for n, _key, _p in PF_TABS[pf]:
            sp = SPECS[n]
            if pf not in OWN_PF and sp.group != 'stf':
                continue
            fx = sp.fixed
            if sp.kind == 'tb':
                kind, t = 'stb', _touch_break_row(sp)
            else:
                t = {'n': n, 'tab': sp.tab, 'symbol': sp.symbol, 'premium': sp.premium, 'direction': sp.side,
                     'timeframe': 'minute' if sp.bar == 1 else f'{sp.bar}minute', **sp.params,
                     'sl_pct': sp.sl_pct, 'tsl_x': sp.tsl_x, 'tsl_y': sp.tsl_y,
                     'entry_start': sp.entry_start, 'entry_end': fx.get('entry_end', '15:14'),
                     'exit_cutoff': fx.get('exit_cutoff', '15:14'), 'max_trades_per_day': sp.max_trades}
                if sp.kind == 'hs':
                    kind = 'hs'
                    t.update(direction=fx['direction'], slow_slope=fx['slow_slope'], stop_mode=fx['stop_mode'])
                elif sp.group in ('sai', 'stf'):
                    kind = sp.group
                    if kind == 'stf':       # 🎓 Simple Trader's own boxes
                        t.update({k: fx[k] for k in ('avg5', 'stop_after_win', 'max_prev_range', 'min_ema_atr')},
                                 full=True, exit_on='st', prem_be_pct=0, prem_lock_pct=0)
                    t.update(gates='+'.join(lab for g, lab in gates if fx.get('use_' + g)), stop_mode=fx.get('stop_mode', 'close'))
                else:
                    kind = 'st'
            rows.append({'kind': kind, 'st': sp.strategy if kind == 'st' else None, 'serial': pf_serial(n),
                         'family': family(sp), 'spec_kind': sp.group if sp.group in ('sai', 'stf') else sp.kind,
                         't': dict(t, start='2020-01-01')})
        out[pf] = {'title': PORTFOLIOS[pf], 'rows': rows, 'max_open': MAX_OPEN.get(pf, 0)}
    return out

@pages_bp.route('/contracts')
@require_user_auth
@login_required
def contracts():
    """Active Contracts — a Dashboard tab; only served standalone when embedded."""
    if not request.args.get('embed'):
        return redirect(url_for('pages.dashboard') + '#contracts')
    return render_template('contracts.html')

@pages_bp.route('/historic-oi')
@require_user_auth
@login_required
def historic_oi():
    """Historic OI — a Dashboard tab; only served standalone when embedded."""
    if not request.args.get('embed'):
        return redirect(url_for('pages.dashboard') + '#historic-oi')
    return render_template('historic_oi.html')

@pages_bp.route('/multichart')
@require_user_auth
def multichart():
    """Multichart — one symbol on four live timeframes with the Mine CPR set.

    No @login_required: the data comes from Fyers, not Kite, and the page's own
    API answers 401 (auth_required) when that adapter is missing, which the
    page turns into a banner instead of bouncing to the Zerodha login.
    """
    return render_template('multichart.html')

@pages_bp.route('/index-contributors')
@require_user_auth
def index_contributors():
    """Index Contributors — points per stock, advance/decline, weightage, sector rotation.

    No @login_required: the data comes from the symbol-speaking provider
    (Fyers/ICICI); the page's API answers 401 without one.
    """
    return render_template('index_contrib.html')

@pages_bp.route('/replay')
@require_user_auth
@login_required
def oi_replay():
    """Replay — its own page rather than a Dashboard tab.

    Its markup and its two scripts (oi_indicators.js, oi_replay.js) were
    loaded on every Dashboard visit even though the other ten panels never
    touch them, and the LightweightCharts canvas could not size itself until
    the hidden panel was switched to. Standalone, it lays out on first paint.
    """
    return render_template('oi_replay.html')

@pages_bp.route('/orders')
@require_user_auth
@login_required
def orders():
    """Order management page — IndexedDB-backed order book with limit order monitoring."""
    return render_template('orders.html')

@pages_bp.route('/portfolio')
@require_user_auth
def portfolio():
    """Portfolio page — positions and holdings across all logged-in brokers."""
    return render_template('portfolio.html')

@pages_bp.route('/watchlist')
@require_user_auth
def watchlist():
    """Watchlist — a Dashboard tab; only served standalone when embedded.

    User-defined tabs of stocks/indices with 52-week range and PE.

    No @login_required: the page's own data comes from the fundamentals cache
    and the public symbol master, so it builds and reads without a broker
    session. A live token only upgrades the price column from delayed to live.
    """
    if not request.args.get('embed'):
        return redirect(url_for('pages.dashboard') + '#watchlist')
    return render_template('watchlist.html')

@pages_bp.route('/markets')
@require_user_auth
@login_required
def markets():
    """Markets overview page."""
    return render_template('markets.html')

@pages_bp.route('/trend-detection')
@require_user_auth
@login_required
def trend_detection():
    """Market regime trend detection page."""
    return render_template('trend_detection.html')

@pages_bp.route('/cpr-logic')
@require_user_auth
@login_required
def cpr_logic():
    """CPR Manual vs Chart: the hand-analysed CPR sheet beside the chart's
    reading and the option leg behind every trade."""
    return render_template('cpr_logic.html')

@pages_bp.route('/algo')
@require_user_auth
@login_required
def algo():
    """Live Algo trading page (Simple Trader, the portfolio tabs, TMF, ATM Straddle, EMA Confluence, swing momentum)."""
    from trading_app.service.simple_trader_live_engine import PF_TABS, PORTFOLIOS, SPECS, family, pf_serial
    # ST Touch Break, Hull Suite, 3 SuperTrend and ALL Indicators had their own top tabs until 2026-12-08 (retired: SPECS
    # no longer holds them; simple_trader_live_engine.RETIRED). Their copies on the portfolio tabs below are unchanged.
    mine_tabs = []
    # Portfolio tabs (2026-12-08: 🏆 All-round #1, ⭐ Best score #1; 12-10: 📈 Highest return #1): copies on one tab each; `kind` picks the sub-tab's
    # fields (the family's own template part).
    _grp = {'tb': 'mine', 'hs': 'hull', 'tst': 'tst'}
    pf_sets = [{'id': pf, 'title': PORTFOLIOS[pf],
                'tabs': [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar, 'symbol': SPECS[n].symbol,
                          'serial': pf_serial(n), 'family': family(SPECS[n]), 'source': SPECS[n].source,
                          'kind': 'sai' if SPECS[n].group in ('sai', 'stf') else _grp.get(SPECS[n].kind, 'simple'),
                          'side': SPECS[n].fixed.get('direction') or SPECS[n].side}
                         for n, key, p in tabs]}
               for pf, tabs in PF_TABS.items() if tabs]
    try:            # one sub-tab per Stock Option set; an unreadable file must not take the page down with it
        from trading_app.service import stock_option_set as sos
        so_sets = [{'id': x['id'], 'name': x['name'], 'count': len(x['rows'])} for x in sos.sets(session.get('username') or os.getenv('MONITORING_USERNAME', 'Mine'))]
    except Exception as e:
        current_app.logger.error(f'[algo] Stock Option sets unreadable: {e}')
        so_sets = []
    from trading_app.service.fno_contracts import index_lots
    from trading_app.Backtest.st_bb_rsi_engine import LIVE_ORDER_DELAY
    return render_template('algo.html', live_order_delay=LIVE_ORDER_DELAY, mine_tabs=mine_tabs, pf_sets=pf_sets, so_sets=so_sets, index_lots=index_lots())


@pages_bp.route('/trading')
@require_user_auth
@login_required
def trading():
    """Trading terminal — Zerodha-style customizable, resizable floating panels."""
    if not request.args.get('embed'):
        return redirect(url_for('pages.dashboard') + '#trading')
    return render_template('trading.html')


@pages_bp.route('/login')
def login():
    """Login page - redirects to user login."""
    from flask import redirect, url_for
    return redirect(url_for('auth.user_login'))

# ── PWA routes ────────────────────────────────────────────────────────────────

@pages_bp.route('/manifest.json')
def pwa_manifest():
    """Web app manifest — must be served from root for PWA scope to cover all pages."""
    return send_from_directory(current_app.static_folder, 'manifest.json',
                               mimetype='application/manifest+json')

