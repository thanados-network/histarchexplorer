import pytest
from flask.testing import FlaskClient


@pytest.mark.parametrize(
    "render_type",
    ["image", "3d_model", "video", "pdf", "svg", "unknown"],
)
def test_view_media_render_types(
    authenticated_client: FlaskClient, render_type: str
) -> None:
    rv = authenticated_client.get(f"/view/{render_type}/1")
    assert rv.status_code == 200


def test_view_media_escapes_render_type_xss(
    authenticated_client: FlaskClient,
) -> None:
    rv = authenticated_client.get("/view/<img src=x onerror=alert(1)>/1")
    assert rv.status_code == 200
    assert b"<img src=x" not in rv.data
    assert b"&lt;img src=x" in rv.data
