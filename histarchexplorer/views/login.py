from typing import Optional
from urllib.parse import urlparse

from bcrypt import checkpw, gensalt, hashpw
from flask import flash, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import (
    LoginManager, current_user, login_required, login_user, logout_user)
from werkzeug import Response
from werkzeug.utils import redirect

from histarchexplorer import app, cache
from histarchexplorer.forms.login import LoginForm
from histarchexplorer.models.user import User


login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
_DUMMY_BCRYPT_HASH = hashpw(b'dummy-password', gensalt())


def _is_safe_next_url(target: Optional[str]) -> bool:
    """Return True only for relative same-origin redirect targets."""
    if not target or not target.startswith('/') or target.startswith('//'):
        return False
    if '\\' in target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc


def _login_rate_key(username: str) -> str:
    """Build a cache key for tracking failed logins per IP and username."""
    ip_addr = request.remote_addr or 'unknown'
    user_part = (username or '').strip().lower()
    return f'login_failures:{ip_addr}:{user_part}'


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
        rate_key = _login_rate_key(form.username.data or '')
        max_attempts = int(
            app.config.get('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', 10))
        window = int(app.config.get('LOGIN_RATE_LIMIT_WINDOW', 300))
        attempts = int(cache.get(rate_key) or 0)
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
            cache.delete(rate_key)
            login_user(user)
            next_url = request.args.get('next')
            target = (
                next_url if (
                    next_url is not None and _is_safe_next_url(next_url))
                else url_for('index'))
            return redirect(target)
        cache.set(rate_key, attempts + 1, timeout=window)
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
