import subprocess
from unittest.mock import patch

import pytest

from histarchexplorer import app
from tests.base import reset_test_database


@pytest.mark.parametrize(
    "database_name",
    ["tng", "host=localhost dbname=tng_test", "tng_test;DROP SCHEMA tng"],
)
def test_reset_database_rejects_unsafe_database_name(
    database_name: str,
) -> None:
    with (
        patch.dict(app.config, {"DATABASE_NAME": database_name}),
        patch("tests.base.subprocess.run") as mock_run,
        patch("tests.base.psycopg2.connect") as mock_connect,
        pytest.raises(RuntimeError, match="simple name ending in '_test'"),
    ):
        reset_test_database()

    mock_run.assert_not_called()
    mock_connect.assert_not_called()


def test_reset_database_stops_on_psql_error() -> None:
    error = subprocess.CalledProcessError(
        1, ["psql"], stderr="syntax error in test schema"
    )
    with (
        patch.dict(app.config, {"DATABASE_NAME": "tng_test"}),
        patch("tests.base.subprocess.run", side_effect=error) as mock_run,
        patch("tests.base.psycopg2.connect") as mock_connect,
        pytest.raises(RuntimeError, match="syntax error in test schema"),
    ):
        reset_test_database()

    args = mock_run.call_args.args[0]
    assert args[args.index("-v") + 1] == "ON_ERROR_STOP=1"
    mock_connect.assert_not_called()


def test_reset_database_seeds_after_successful_psql() -> None:
    with (
        patch.dict(app.config, {"DATABASE_NAME": "tng_test"}),
        patch("tests.base.subprocess.run") as mock_run,
        patch("tests.base.psycopg2.connect") as mock_connect,
        patch("tests.base.seed_migrations") as mock_seed,
    ):
        reset_test_database()

    args = mock_run.call_args.args[0]
    assert args[args.index("-v") + 1] == "ON_ERROR_STOP=1"
    mock_connect.assert_called_once()
    mock_seed.assert_called_once()


def test_reset_safeguard_no_debug_no_testing(
    authenticated_client, app_instance
) -> None:
    """Block /reset when neither DEBUG nor TESTING is enabled."""
    with (
        patch.dict(app_instance.config, {"DEBUG": False, "TESTING": False}),
        patch(
            "histarchexplorer.views.admin.system.make_reset"
        ) as mock_make_reset,
    ):
        response = authenticated_client.post("/reset", follow_redirects=True)
        assert (
            b"Reset is only allowed in debug or testing mode." in response.data
        )
        mock_make_reset.assert_not_called()


def test_reset_safeguard_with_testing(
    authenticated_client, app_instance
) -> None:
    """Allow /reset when TESTING is enabled."""
    with (
        patch.dict(app_instance.config, {"TESTING": True}),
        patch(
            "histarchexplorer.views.admin.system.make_reset"
        ) as mock_make_reset,
    ):
        response = authenticated_client.post("/reset", follow_redirects=True)
        assert response.status_code == 200
        mock_make_reset.assert_called_once()
