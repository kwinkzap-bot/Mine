"""API routes for the Index Contributors page (/index-contributors).

Its own blueprint, like multichart_api.py: one read-only feature behind one
service (service/index_contrib.py). Nothing here places or touches an order.
"""

from flask import Blueprint, jsonify, request

from trading_app.app.utils.logger import logger
from trading_app.app.utils.user_auth import require_user_auth
from trading_app.service import index_contrib as svc

index_contrib_bp = Blueprint('index_contrib', __name__)


def _run(what: str, fn):
    """400 caller error, 401 no broker, 404 no data, 500 otherwise."""
    try:
        return jsonify(fn())
    except svc.BadRequest as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except svc.ProviderUnavailable as e:
        return jsonify({'success': False, 'error': str(e), 'auth_required': True}), 401
    except LookupError as e:
        return jsonify({'success': False, 'error': str(e)}), 404
    except Exception as e:
        logger.error(f"[IndexContrib API] {what} failed: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500


@index_contrib_bp.route('/indices', methods=['GET'])
@require_user_auth
def indices():
    day = request.args.get('date')
    return _run('indices', lambda: svc.indices_payload(svc.provider_ctx(), svc.parse_date(day)))


@index_contrib_bp.route('/day/<key>', methods=['GET'])
@require_user_auth
def day(key):
    d = request.args.get('date')
    since = (request.args.get('since') or '').strip() or None
    return _run('day', lambda: svc.day_payload(svc.provider_ctx(), key.upper(), svc.parse_date(d), since))

