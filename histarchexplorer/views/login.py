from typing import Optional
from urllib.parse import urlparse

from bcrypt import checkpw, gensalt, hashpw
from flask import flash, render_template, request, url_for
from flask_babel import gettext as _
from flask_login import (
    LoginManager, current_user, login_required, login_user, logout_user)
from werkzeug import Response
from werkzeug.utils import redirect

from histarchexplorer import app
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


@login_manager.user_loader
def load_user(user_id: int) -> Optional[User]:  # pragma: no cover
    return User.get_by_id(user_id)


@app.route('/login', methods=["GET", "POST"])
def login() -> str | Response:
    """Handle administrative user login.

    Validates login credentials, authenticates the user, and redirects
    to the admin dashboard or the validated next URL.
    """
    if current_user.is_authenticated:
        return redirect(url_for('admin'))

    form = LoginForm()
    if form.validate_on_submit():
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
            login_user(user)
            next_url = request.args.get('next')
            target = (
                next_url if (
                    next_url is not None and _is_safe_next_url(next_url))
                else url_for('index'))
            return redirect(target)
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
