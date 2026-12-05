"""Shared, fail-closed login throttling; no database or proxy-header trust."""
import hashlib
import hmac
from flask import request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from limits.errors import StorageError


def install_login_throttling(app):
    def account_key():
        # Match login normalization and avoid storing raw usernames in Redis.
        username = request.form.get('username', '').strip().lower()[:80]
        return hmac.new(app.secret_key.encode(), username.encode(), hashlib.sha256).hexdigest()

    limiter = Limiter(
        key_func=get_remote_address, default_limits=[], strategy='moving-window',
        storage_uri=app.config['LOGIN_RATE_LIMIT_STORAGE_URI'],
        storage_options=({'socket_connect_timeout': 2, 'socket_timeout': 2,
                          'ssl_cert_reqs': 'required', 'wrap_exceptions': True}
                         if app.config['PRODUCTION'] else {}),
        key_prefix='retail-login-v1', headers_enabled=True,
        swallow_errors=False, in_memory_fallback_enabled=False,
        enabled=app.config['LOGIN_RATE_LIMIT_ENABLED'],
    )
    limiter.init_app(app)
    # Count every submitted login, successful or unsuccessful. A global account
    # budget limits distributed guessing; IP budget limits username spraying.
    app.view_functions['login'] = limiter.limit('30 per minute')(
        limiter.limit('5 per minute', key_func=account_key)(app.view_functions['login']))

    @app.errorhandler(429)
    def too_many_attempts(_):
        return 'Too many login attempts. Wait at least 60 seconds before retrying.', 429

    @app.errorhandler(StorageError)
    def throttle_unavailable(_):
        app.logger.warning('Login throttling backend unavailable; login denied.')
        return 'Login is temporarily unavailable. Please retry later.', 503

    return limiter
