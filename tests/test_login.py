from unittest.mock import patch

import pytest
from bcrypt import gensalt, hashpw
from flask.testing import FlaskClient

from histarchexplorer import cache
from histarchexplorer.models.user import User
from histarchexplorer.views.login import reset_login_failures


@pytest.fixture()
def sample_user() -> tuple[User, str]:
    password = "testpassword"
    hashed = hashpw(password.encode("utf-8"), gensalt()).decode("utf-8")
    user = User(
        {
            "id": 1,
            "active": 1,
            "username": "testuser",
            "password": hashed,
            "group_name": "admin",
            "real_name": "Test User",
        }
    )
    return user, password


def test_login_page(client: FlaskClient) -> None:
    rv = client.get("/login")
    assert rv.status_code == 200
    assert b'name="username"' in rv.data
    assert b'name="password"' in rv.data


def test_login_success_sets_session(
    client: FlaskClient, sample_user: tuple[User, str]
) -> None:
    user, password = sample_user
    with (
        patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=user,
        ),
        patch(
            "histarchexplorer.views.login.load_user",
            return_value=user,
        ),
    ):
        rv = client.post(
            "/login",
            data={
                "username": "testuser",
                "password": password,
                "save": "login",
            },
        )
        assert rv.status_code == 302
        assert rv.location == "/"
        with client.session_transaction() as sess:
            assert sess.get("_user_id") == "1"


@pytest.mark.parametrize(
    "evil_next",
    ["https://evil.com", "//evil.com", "/\\evil.com"],
)
def test_login_blocks_open_redirect(
    client: FlaskClient,
    sample_user: tuple[User, str],
    evil_next: str,
) -> None:
    user, password = sample_user
    with patch(
        "histarchexplorer.models.user.User.get_by_username",
        return_value=user,
    ):
        rv = client.post(
            f"/login?next={evil_next}",
            data={"username": "testuser", "password": password},
        )
        assert rv.status_code == 302
        assert rv.location == "/"


def test_login_failure_returns_uniform_error(
    client: FlaskClient, sample_user: tuple[User, str]
) -> None:
    user, password = sample_user
    inactive_user = User(
        {
            "id": 1,
            "active": 0,
            "username": "testuser",
            "password": user.password,
            "group_name": "admin",
            "real_name": "Test User",
        }
    )

    flashes: list[list[tuple[str, str]]] = []
    for lookup_user, submitted_pw in [
        (None, password),
        (user, "wrongpassword"),
        (inactive_user, password),
    ]:
        with patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=lookup_user,
        ):
            rv = client.post(
                "/login",
                data={"username": "testuser", "password": submitted_pw},
                follow_redirects=False,
            )
            assert rv.status_code == 200
            assert b"Invalid username or password." in rv.data
            with client.session_transaction() as sess:
                flashes.append(list(sess.get("_flashes", [])))
    assert flashes[0] == flashes[1] == flashes[2]


def test_login_rate_limit_persists_across_cache_clear(
    client: FlaskClient,
) -> None:
    test_user = "ratelimit_audit_user"
    try:
        with patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=None,
        ):
            for _ in range(10):
                rv = client.post(
                    "/login", data={"username": test_user, "password": "wrong"}
                )
                assert rv.status_code == 200
            rv_blocked = client.post(
                "/login", data={"username": test_user, "password": "wrong"}
            )
            assert rv_blocked.status_code == 429
            assert b"Too many failed login attempts." in rv_blocked.data

            cache.clear()
            rv_still_blocked = client.post(
                "/login", data={"username": test_user, "password": "wrong"}
            )
            assert rv_still_blocked.status_code == 429
    finally:
        for ip in ("127.0.0.1", "localhost", "unknown"):
            reset_login_failures(test_user, ip)


def test_logout_authenticated(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post("/logout")
    assert rv.status_code == 302
    assert rv.location == "/"


def test_logout_unauthenticated(client: FlaskClient) -> None:
    rv = client.post("/logout", follow_redirects=False)
    assert rv.status_code == 302
    assert "/login" in rv.location
