"""Build the app's URL map without starting anything.

`create_app()` is off limits here: it calls `init_extensions` ->
`init_scheduler`, which registers 19 cron jobs and immediately restarts the
live algos (`app/__init__.py:27` -> `extensions.py:96` ->
`scheduler.py:978`). Importing this module during market hours would place
real orders.

A bare `Flask()` with the eight blueprints registered at their real prefixes
produces an identical URL map, plus the `before_request` hooks and blueprint
error handlers, and starts no threads. It mirrors
`trading_app/app/routes/__init__.py:register_blueprints` — keep the two in
sync.
"""

from flask import Flask


def build_route_app():
    """A Flask app carrying the real URL map and nothing else."""
    from trading_app.app.routes.api import api_bp
    from trading_app.app.routes.auth import auth_bp
    from trading_app.app.routes.oi_crossover_api import oi_crossover_bp
    from trading_app.app.routes.order_placement_api import order_placement_bp
    from trading_app.app.routes.pages import pages_bp
    from trading_app.app.routes.watchlist_api import watchlist_bp
    from trading_app.app.routes.multichart_api import multichart_bp
    from trading_app.app.routes.trend_api import trend_bp
    from trading_app.app.routes.index_contrib_api import index_contrib_bp

    app = Flask(__name__)
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp, url_prefix="/api")
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(oi_crossover_bp, url_prefix="/api/oi-crossover")
    app.register_blueprint(order_placement_bp, url_prefix="/api/order-placement")
    app.register_blueprint(watchlist_bp, url_prefix="/api/watchlist")
    app.register_blueprint(multichart_bp, url_prefix="/api/multichart")
    app.register_blueprint(trend_bp, url_prefix="/api/trend")
    app.register_blueprint(index_contrib_bp, url_prefix="/api/index-contrib")
    return app


def render_inventory(app):
    """One sorted line per URL rule.

    `strict_slashes` is part of the contract, not decoration: 22 rules rely on
    it being False, and `str(rule)` alone does not capture it.
    """
    lines = []
    for rule in app.url_map.iter_rules():
        methods = ",".join(sorted(rule.methods))
        lines.append(f"{rule.rule}\t{rule.endpoint}\t{methods}\t{rule.strict_slashes}")
    return "\n".join(sorted(lines)) + "\n"
