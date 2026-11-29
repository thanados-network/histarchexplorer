import threading
import time
from typing import Any, Optional
from urllib.parse import urlparse

from bcrypt import checkpw, gensalt, hashpw
from flask import flash, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import (
    LoginManager, current_user, login_required, login_user, logout_user)
from werkzeug import Response
from werkzeug.utils import redirect

try:
    import redis
except ImportError:
    redis = None  # type: ignore[assignment]

from histarchexplorer import app
from histarchexplorer.forms.login import LoginForm
from histarchexplorer.models.user import User


login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
_DUMMY_BCRYPT_HASH = hashpw(b'dummy-password', gensalt())

_AUTH_RATE_PREFIX = 'histarchexplorer_auth:'
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_STORE: dict[str, tuple[int, float]] = {}
_REDIS_RATE_CLIENTS: dict[str, Any] = {}


def _is_safe_next_url(target: Optional[str]) -> bool:
    """Return True only for relative same-origin redirect targets."""
    if not target or not target.startswith('/') or target.startswith('//'):
        return False
    if '\\' in target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc


def _login_rate_key(
        username: str, ip_addr: Optional[str] = None) -> str:
    """Build a key for tracking failed logins per IP and username."""
    addr = ip_addr if ip_addr is not None else (
        request.remote_addr or 'unknown')
    user_part = (username or '').strip().lower()
    return f'login_failures:{addr}:{user_part}'


def _get_rate_redis() -> Any:
    """Return a cached Redis client isolated from CACHE_KEY_PREFIX."""
    if (redis is None
            or app.config.get('CACHE_TYPE') != 'RedisCache'
            or not app.config.get('CACHE_REDIS_URL')):
        return None
    url = str(app.config['CACHE_REDIS_URL'])
    with _RATE_LIMIT_LOCK:
        client = _REDIS_RATE_CLIENTS.get(url)
        if client is None:
            client = redis.Redis.from_url(
                url, socket_connect_timeout=1, socket_timeout=1)
            _REDIS_RATE_CLIENTS[url] = client
        return client


def _get_login_failures(rate_key: str) -> int:
    client = _get_rate_redis()
    if client is not None:
        try:
            return int(client.get(f'{_AUTH_RATE_PREFIX}{rate_key}') or 0)
        except Exception:
            pass
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        entry = _RATE_LIMIT_STORE.get(rate_key)
        if entry is None:
            return 0
        count, expires_at = entry
        if expires_at <= now:
            _RATE_LIMIT_STORE.pop(rate_key, None)
            return 0
        return count


def _increment_login_failures(rate_key: str, window: int) -> int:
    client = _get_rate_redis()
    if client is not None:
        try:
            full_key = f'{_AUTH_RATE_PREFIX}{rate_key}'
            count = int(client.incr(full_key))
            if count == 1:
                client.expire(full_key, window)
            return count
        except Exception:
            pass
    now = time.monotonic()
    with _RATE_LIMIT_LOCK:
        entry = _RATE_LIMIT_STORE.get(rate_key)
        if entry is None or entry[1] <= now:
            count = 1
        else:
            count = entry[0] + 1
        _RATE_LIMIT_STORE[rate_key] = (count, now + window)
        return count


def reset_login_failures(
        username: str, ip_addr: Optional[str] = None) -> None:
    """Clear login failure rate-limit state for a username and IP."""
    rate_key = _login_rate_key(username, ip_addr)
    client = _get_rate_redis()
    if client is not None:
        try:
            client.delete(f'{_AUTH_RATE_PREFIX}{rate_key}')
        except Exception:
            pass
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_STORE.pop(rate_key, None)


@login_manager.user_loader
def load_user(user_id: int) -> Optional[User]:  # pragma: no cover
    return User.get_by_id(user_id)


@app.route('/login', methods=["GET", "POST"])
def login() -> str | Response | tuple[str, int]:
    """Handle administrative user login.

    Validates login credentials, authenticates the user, and redirects
    to the admin dashboard or the validated next URL.
    """
    if current_user.is_authenticated:
        return redirect(url_for('admin'))

    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data or ''
        rate_key = _login_rate_key(username)
        max_attempts = int(
            app.config.get('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 10))
        window = int(app.config.get('LOGIN_RATE_LIMIT_WINDOW', 300))
        attempts = _get_login_failures(rate_key)
        if attempts >= max_attempts:
            flash(
                _('Too many failed login attempts. '
                  'Please try again later.'),
                'error')
            return render_template('login.html', form=form), 429

        user = User.get_by_username(form.username.data)
        password_bytes = (form.password.data or '').encode('utf-8')
        stored_hash = (
            user.password.encode('utf-8') if user else _DUMMY_BCRYPT_HASH)
        valid_password = False
        try:
            valid_password = checkpw(password_bytes, stored_hash)
        except ValueError:
            valid_password = False
        if user and valid_password and user.active:
            reset_login_failures(username)
            login_user(user)
            next_url = request.args.get('next')
            target = (
                next_url if (
                    next_url is not None and _is_safe_next_url(next_url))
                else url_for('index'))
            return redirect(target)
        _increment_login_failures(rate_key, window)
        flash(_('Invalid username or password.'), 'error')
    return render_template('login.html', form=form)


@app.route('/logout', methods=['POST'])
@login_required
def logout() -> Response:
    """Log out the current user and redirect to the landing page.

    Terminates the active user session.
    """
    logout_user()
    return redirect('/')
