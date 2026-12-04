"""Routes package."""
from flask import Blueprint

def register_blueprints(app):
    """Register all blueprints with the Flask app."""
    # Import blueprints
    from trading_app.app.routes.pages import pages_bp
    from trading_app.app.routes.api import api_bp
    from trading_app.app.routes.auth import auth_bp
    from trading_app.app.routes.oi_crossover_api import oi_crossover_bp
    from trading_app.app.routes.order_placement_api import order_placement_bp
    from trading_app.app.routes.watchlist_api import watchlist_bp
    from trading_app.app.routes.multichart_api import multichart_bp
    from trading_app.app.routes.trend_api import trend_bp
    from trading_app.app.routes.index_contrib_api import index_contrib_bp

    # Register blueprints
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(oi_crossover_bp, url_prefix='/api/oi-crossover')
    app.register_blueprint(order_placement_bp, url_prefix='/api/order-placement')
    app.register_blueprint(watchlist_bp, url_prefix='/api/watchlist')
    app.register_blueprint(multichart_bp, url_prefix='/api/multichart')
    app.register_blueprint(trend_bp, url_prefix='/api/trend')
    app.register_blueprint(index_contrib_bp, url_prefix='/api/index-contrib')
