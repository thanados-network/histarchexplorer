from unittest.mock import patch

import pytest
from flask.testing import FlaskClient

from histarchexplorer.models.settings import Settings


def test_about(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get("/about")
    assert rv.status_code == 200
    assert b"about-hero-section" in rv.data
    assert b"citationContent" in rv.data


def test_about_with_slug(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get("/about/thanados-netzwerk")
    assert rv.status_code == 200
    assert b"THANADOS" in rv.data


def test_about_subproject_slug(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get("/about/relic")
    assert rv.status_code == 200
    assert b"RELIC" in rv.data
    assert b"data-geojson-url=" in rv.data


def test_about_invalid_slug_redirects(
    authenticated_client: FlaskClient,
) -> None:
    rv = authenticated_client.get("/about/invalid-slug")
    assert rv.status_code == 302
    assert rv.location.endswith("/about")


def test_publications_and_outcome_pages(
    authenticated_client: FlaskClient,
) -> None:
    rv_pub = authenticated_client.get("/publications")
    assert rv_pub.status_code == 200
    assert b"Publications" in rv_pub.data or b"publications" in rv_pub.data

    rv_out = authenticated_client.get("/outcome")
    assert rv_out.status_code == 200
    assert b"Outcome" in rv_out.data or b"outcome" in rv_out.data


@pytest.mark.parametrize("path", ["/about", "/outcome", "/publications"])
def test_about_blueprint_redirects_when_restricted(
    client: FlaskClient, path: str
) -> None:
    restricted = Settings(access_restriction=True)
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=restricted
    ):
        rv = client.get(path, follow_redirects=False)
        assert rv.status_code == 302
        assert "/login" in rv.location
