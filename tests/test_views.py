from unittest.mock import patch

from flask.testing import FlaskClient

from histarchexplorer.models.settings import Settings


def test_index_renders_hero_and_quick_search(
    authenticated_client: FlaskClient,
) -> None:
    rv = authenticated_client.get("/")
    assert rv.status_code == 200
    html = rv.get_data(as_text=True)
    assert "Lorem ipsum" not in html
    assert "hero-section" in html
    assert "landingStats" in html
    assert "heroSearchDropdown" in html


def test_index_hides_quick_search_when_disabled(
    authenticated_client: FlaskClient,
) -> None:
    settings = Settings()
    settings.menu_management["search"]["show"] = False
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=settings
    ):
        rv = authenticated_client.get("/")
    assert rv.status_code == 200
    assert b"heroSearchDropdown" not in rv.data


def test_index_access_restriction(client: FlaskClient) -> None:
    with patch(
        "histarchexplorer.Settings.load_from_db",
        return_value=Settings(access_restriction=True),
    ):
        rv = client.get("/", follow_redirects=False)
        assert rv.status_code == 302
        assert "/login" in rv.location

    with patch(
        "histarchexplorer.Settings.load_from_db",
        return_value=Settings(access_restriction=False),
    ):
        rv_open = client.get("/")
        assert rv_open.status_code == 200


def test_set_language_updates_session_and_redirects(
    authenticated_client: FlaskClient,
) -> None:
    rv = authenticated_client.get(
        "/language=de", headers={"Referer": "/about"}, follow_redirects=False
    )
    assert rv.status_code == 302
    assert rv.location.endswith("/about")
    with authenticated_client.session_transaction() as sess:
        assert sess.get("language") == "de"

    rv_no_ref = authenticated_client.get(
        "/language=en", follow_redirects=False
    )
    assert rv_no_ref.status_code == 302
    assert rv_no_ref.location.endswith("/")


def test_api_proxy_routes_return_json(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "histarchexplorer.api.api_access.ApiAccess.get_type_tree",
        return_value={"tree": [{"id": 1}]},
    ):
        rv_tree = authenticated_client.get("/type-tree")
        assert rv_tree.status_code == 200
        assert rv_tree.get_json() == {"tree": [{"id": 1}]}

    with patch(
        "histarchexplorer.api.api_access.ApiAccess.get_files_of_entities",
        return_value={"files": [{"id": 2}]},
    ):
        rv_files = authenticated_client.get("/files-of-entities")
        assert rv_files.status_code == 200
        assert rv_files.get_json() == {"files": [{"id": 2}]}

    with patch(
        "histarchexplorer.api.api_access.ApiAccess."
        "get_entities_count_by_case_studies",
        return_value={"place": 5},
    ):
        rv_count = authenticated_client.get("/entities-count")
        assert rv_count.status_code == 200
        assert rv_count.get_json() == {"place": 5}


def test_refresh_cache(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post("/refresh-cache/1")
    assert rv.status_code == 302
    assert "/entity/1" in rv.location


def test_refresh_cache_error_hides_details(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "histarchexplorer.cache.delete_memoized",
        side_effect=Exception("Test Error"),
    ):
        rv = authenticated_client.post("/refresh-cache/1")
        assert rv.status_code == 500
        assert b"Test Error" not in rv.data
        assert b"Failed to clear cache." in rv.data
