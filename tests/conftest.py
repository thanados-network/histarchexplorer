import ipaddress
import socket
from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask.testing import FlaskClient

from histarchexplorer import app
from histarchexplorer.models.user import User
from tests.base import reset_test_database

app.config.from_pyfile("testing.py")
app.config["SESSION_COOKIE_SECURE"] = False

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_loopback_address(address: Any) -> bool:
    """Return True for Unix domain sockets and loopback TCP/UDP targets."""
    if isinstance(address, (str, bytes)):
        return True
    if not isinstance(address, tuple) or not address:
        return False
    host = address[0]
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="ignore")
    if not isinstance(host, str):
        return False
    normalized = host.split("%", 1)[0].strip().lower()
    if normalized in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _block_message(address: Any) -> str:
    return (
        f"Blocked external network connection to {address!r} during pytest. "
        "Mock external API calls instead."
    )


@pytest.fixture(scope="session", autouse=True)
def block_external_network() -> Generator[None]:
    """Block real external network egress while allowing local loopback."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def guarded_connect(sock: socket.socket, address: Any) -> None:
        if not _is_loopback_address(address):
            raise RuntimeError(_block_message(address))
        return real_connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: Any) -> int:
        if not _is_loopback_address(address):
            raise RuntimeError(_block_message(address))
        return real_connect_ex(sock, address)

    def guarded_create_connection(
        address: Any,
        *args: Any,
        **kwargs: Any,
    ) -> socket.socket:
        if not _is_loopback_address(address):
            raise RuntimeError(_block_message(address))
        return real_create_connection(address, *args, **kwargs)

    with (
        patch.object(socket.socket, "connect", guarded_connect),
        patch.object(socket.socket, "connect_ex", guarded_connect_ex),
        patch.object(socket, "create_connection", guarded_create_connection),
    ):
        yield


@pytest.fixture(scope="session", autouse=True)
def setup_database() -> None:
    reset_test_database()


@pytest.fixture(scope="session", autouse=True)
def mock_api_calls() -> Generator[MagicMock]:
    """Mock external API calls globally."""
    with patch("requests.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.side_effect = lambda: {
            "data": [],
            "counts": {},
            "results": [],
            "files": [],
            "case_study": [{"id": 1, "title": "Test Study"}],
            "view_class": [],
            "features": [{"properties": {}}],
        }
        yield mock_get


@pytest.fixture()
def app_instance() -> Flask:
    return app


@pytest.fixture()
def client() -> Generator[FlaskClient]:
    with app.test_client() as client:
        yield client


@pytest.fixture()
def authenticated_client() -> Generator[FlaskClient]:
    mock_user = MagicMock(spec=User)
    mock_user.is_authenticated = True
    mock_user.is_active = True
    mock_user.is_anonymous = False
    mock_user.id = 1
    mock_user.username = "test"
    mock_user.group = "admin"
    mock_user.real_name = "Test User"
    mock_user.get_id.return_value = "1"

    with (
        app.test_client() as client,
        patch(
            "histarchexplorer.views.login.load_user",
            return_value=mock_user,
        ),
        patch(
            "flask_login.utils._get_user",
            return_value=mock_user,
        ),
    ):
        yield client
