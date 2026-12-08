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
    from trading_app.app.utils.logger import logger
    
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
    return render_template('backtest.html', mine_live=_mine_live_tabs())


def _mine_live_tabs():
    """The ST Touch Break sub-tabs (NIFTY 8-15, SENSEX 19-31 + 69, BANKNIFTY 32-40) as the numbers a Backtest row carries, so 🔖 Saved
    can name the live tab a saved row runs as. These are the specs' numbers, not ST<n>_* overrides. A row without VWAP side /
    breakeven / lock / premium SL carries them off, so picking it clears what an earlier row set."""
    from trading_app.service.simple_trader_live_engine import MINE_TABS, SPECS, mine_serial
    out = []
    for n, key, _p in MINE_TABS:
        sp = SPECS[n]
        pr, fx = sp.params, sp.fixed
        out.append({'n': n, 'key': key, 'tab': sp.tab, 'symbol': sp.symbol, 'serial': mine_serial(n),
                    'premium': sp.premium, 'direction': fx.get('direction', 'both'),
                    'timeframe': f'{sp.bar}minute', 'st_period': pr['st_period'], 'st_mult': pr['st_mult'],
                    'modes': fx.get('modes', 'bounce'), 'stop_mode': 'touch' if pr.get('stop_touch') else 'close',
                    'min_wick_pct': pr['min_wick_pct'], 'touch_tol_pct': pr['touch_tol_pct'],
                    'min_body_pct': pr['min_body_pct'], 'outside_bar': fx.get('outside_bar', 'close'),
                    'entry_start': sp.entry_start, 'entry_end': fx.get('entry_end', '15:14'),
                    'exit_cutoff': fx.get('exit_cutoff', '15:14'), 'max_trades_per_day': sp.max_trades,
                    'vwap_side': bool(fx.get('vwap_side', False)), 'min_adx': 0, 'target_rr': 0, 'trail_atr': 0,
                    'breakeven_rr': pr.get('breakeven_rr', 0), 'lock_to_rr': pr.get('lock_to_rr', 0),
                    'sl_pct': sp.sl_pct})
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
    """Live Algo trading page (2nd candle / swing momentum / TMF / EMA Confluence / CPR / ST+BB+RSI)."""
    from trading_app.service.simple_trader_live_engine import (AR1_TABS, HULL_TABS, MINE_TABS, PORTFOLIOS, SAI_TABS, SPECS,
                                                               TST_TABS, ar1_serial, family, mine_serial, tst_serial)
    mine_tabs = [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar,
                  'symbol': SPECS[n].symbol, 'serial': mine_serial(n)}
                 for n, key, p in MINE_TABS]
    hull_tabs = [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar}
                 for n, key, p in HULL_TABS]
    tst_tabs = [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar, 'symbol': SPECS[n].symbol,
                 'serial': tst_serial(n)}
                for n, key, p in TST_TABS]
    sai_tabs = [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar}
                for n, key, p in SAI_TABS]
    # 🏆 All-round #1 (2026-12-08): 37 copies on one tab; `kind` picks the sub-tab's fields (the family's own template part).
    _grp = {'tb': 'mine', 'hs': 'hull', 'tst': 'tst'}
    ar1_tabs = [{'n': n, 'key': key, 'p': p, 'tab': SPECS[n].tab, 'bar': SPECS[n].bar, 'symbol': SPECS[n].symbol,
                 'serial': ar1_serial(n), 'family': family(SPECS[n]), 'source': SPECS[n].source,
                 'kind': 'sai' if SPECS[n].group == 'sai' else _grp.get(SPECS[n].kind, 'simple'),
                 'side': SPECS[n].fixed.get('direction') or SPECS[n].side}
                for n, key, p in AR1_TABS]
    return render_template('algo.html', mine_tabs=mine_tabs, hull_tabs=hull_tabs, tst_tabs=tst_tabs, sai_tabs=sai_tabs,
                           ar1_tabs=ar1_tabs, ar1_title=PORTFOLIOS['ar1'])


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

