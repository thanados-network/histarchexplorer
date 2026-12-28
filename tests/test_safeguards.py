from unittest.mock import patch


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
