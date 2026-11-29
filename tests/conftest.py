from unittest.mock import patch, MagicMock

import pytest
from flask.testing import FlaskClient

from histarchexplorer import app
from histarchexplorer.models.user import User
from tests.base import reset_test_database

app.config.from_pyfile('testing.py')
app.config['SESSION_COOKIE_SECURE'] = False


@pytest.fixture(scope='session', autouse=True)
def setup_database() -> None:
    reset_test_database()


@pytest.fixture(scope='session', autouse=True)
def mock_api_calls():
    """Mock external API calls globally."""
    with patch('requests.get') as mock_get:
        # Default mock response
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.side_effect = lambda: {
            'data': [],
            'counts': {},
            'results': [],
            'files': [],
            'case_study': [{'id': 1, 'title': 'Test Study'}],
            'view_class': [],
            'features': [{'properties': {}}]}
        yield mock_get


@pytest.fixture()
def app_instance():
    return app

@pytest.fixture()
def client() -> FlaskClient:
    with app.test_client() as client:
        yield client


@pytest.fixture()
def authenticated_client() -> FlaskClient:
    mock_user = MagicMock(spec=User)
    mock_user.is_authenticated = True
    mock_user.is_active = True
    mock_user.is_anonymous = False
    mock_user.id = 1
    mock_user.username = 'test'
    mock_user.group = 'admin'
    mock_user.real_name = 'Test User'
    mock_user.get_id.return_value = '1'

    with app.test_client() as client:
        with patch(
            'histarchexplorer.views.login.load_user',
            return_value=mock_user
        ), patch(
            'flask_login.utils._get_user',
            return_value=mock_user
        ):
            yield client
