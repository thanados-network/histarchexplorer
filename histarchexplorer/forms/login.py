from flask_babel import gettext as _
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import InputRequired


class LoginForm(FlaskForm):
    username = StringField(
        _("username"), [InputRequired()], render_kw={"autofocus": True}
    )
    password = PasswordField(_("password"), [InputRequired()])
    show_passwords = BooleanField(_("show password"))
    save = SubmitField(_("login"))
