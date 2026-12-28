import contextlib
import ipaddress
import os
import socket
import subprocess
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import psycopg2
import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask_caching.backends.filesystemcache import FileSystemCache

from histarchexplorer import app, cache
from histarchexplorer.models.user import User
from tests.base import reset_test_database

app.config.from_pyfile("testing.py")
app.config["SESSION_COOKIE_SECURE"] = False

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_BLOCKED_WORKER_SCRIPTS = frozenset(
    {"warm_vocabulary_cache.py", "warm_entity_cache.py"}
)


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


def _targets_blocked_worker(cmd: Any) -> bool:
    parts = [cmd] if isinstance(cmd, (str, os.PathLike)) else list(cmd or ())
    return any(
        os.path.basename(str(part)) in _BLOCKED_WORKER_SCRIPTS
        for part in parts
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
def block_background_workers() -> Generator[None]:
    """Prevent accidental spawning of detached cache-warmer subprocesses."""
    real_popen = subprocess.Popen

    def guarded_popen(args: Any, *pargs: Any, **kwargs: Any) -> Any:
        if _targets_blocked_worker(args):
            raise RuntimeError(
                f"Blocked unmocked background worker subprocess {args!r} "
                "during pytest. Mock worker startup or subprocess.Popen."
            )
        return real_popen(args, *pargs, **kwargs)

    with patch.object(subprocess, "Popen", guarded_popen):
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


@pytest.fixture(autouse=True)
def isolated_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[FileSystemCache]:
    """Isolate Flask-Caching and worker job directories per test."""
    backend = FileSystemCache(str(tmp_path / "cache"), default_timeout=1234)
    monkeypatch.setitem(app.extensions["cache"], cache, backend)
    monkeypatch.setitem(app.config, "CACHE_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setitem(
        app.config, "VOCABULARY_REFRESH_DIR", str(tmp_path / "vocab_jobs")
    )
    yield backend


def make_mock_user(
    group: str = "admin",
    *,
    user_id: int = 1,
    username: str = "test",
    real_name: str = "Test User",
) -> MagicMock:
    mock_user = MagicMock(spec=User)
    mock_user.is_authenticated = True
    mock_user.is_active = True
    mock_user.is_anonymous = False
    mock_user.id = user_id
    mock_user.username = username
    mock_user.group = group
    mock_user.real_name = real_name
    mock_user.get_id.return_value = str(user_id)
    return mock_user


@contextlib.contextmanager
def client_for_role(
    group: str = "admin",
    *,
    user_id: int = 1,
    username: str = "test",
) -> Generator[FlaskClient]:
    mock_user = make_mock_user(group=group, user_id=user_id, username=username)
    with (
        app.test_client() as test_client,
        patch(
            "histarchexplorer.views.login.load_user",
            return_value=mock_user,
        ),
        patch(
            "flask_login.utils._get_user",
            return_value=mock_user,
        ),
    ):
        yield test_client


def fake_restore_subprocess(
    captured: list[list[str]] | None = None,
    toc: str = (
        "6; 2615 1 SCHEMA - tng openatlas\n"
        "220; 1259 2 TABLE tng system_settings openatlas\n"
    ),
    sql: str = "CREATE TABLE tng.system_settings (key text);\n",
) -> Callable[..., Any]:
    """Return a fake subprocess.run callable for pg_restore/psql tests."""

    def _run(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if captured is not None:
            captured.append(list(cmd))
        stdout = ""
        if cmd[0] == "pg_restore" and "-l" in cmd:
            stdout = toc
        elif cmd[0] == "pg_restore" and "-f" in cmd:
            sql_path = cmd[cmd.index("-f") + 1]
            with open(sql_path, "w", encoding="utf-8") as handle:
                handle.write(sql)
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=stdout, stderr=""
        )

    return _run


@pytest.fixture()
def app_instance() -> Flask:
    return app


@pytest.fixture()
def client() -> Generator[FlaskClient]:
    with app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def authenticated_client() -> Generator[FlaskClient]:
    with client_for_role("admin") as test_client:
        yield test_client


@pytest.fixture()
def isolated_uploads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect app.root_path so upload routes write only into tmp_path."""
    fake_app_dir = tmp_path / "app"
    fake_app_dir.mkdir()
    uploads_dir = tmp_path / "uploads"
    for sub in ("logos", "assets", "icons", "team"):
        (uploads_dir / sub).mkdir(parents=True)
    monkeypatch.setattr(app, "root_path", str(fake_app_dir))
    return uploads_dir


@pytest.fixture()
def restore_system_settings() -> Generator[None]:
    """Snapshot and restore tng.system_settings around DB-mutating tests."""
    conn = psycopg2.connect(
        dbname=app.config["DATABASE_NAME"],
        user=app.config["DATABASE_USER"],
        password=app.config["DATABASE_PASS"],
        host=app.config["DATABASE_HOST"],
        port=app.config["DATABASE_PORT"],
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT key, value::text FROM tng.system_settings")
            snapshot = cur.fetchall()
        yield
    finally:
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM tng.system_settings")
                cur.executemany(
                    "INSERT INTO tng.system_settings (key, value) "
                    "VALUES (%s, %s::jsonb)",
                    snapshot,
                )
        finally:
            conn.close()
