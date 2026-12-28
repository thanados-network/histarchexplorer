import io
from pathlib import Path
from unittest.mock import patch

import psycopg2.extras
import pytest
from flask import Flask, g
from flask.testing import FlaskClient

from histarchexplorer import connect
from histarchexplorer.models.settings import Settings
from tests.conftest import client_for_role


def _load_settings_from_db(app_instance: Flask) -> Settings:
    conn = connect(app_instance.config["DATABASE_NAME"])
    try:
        with app_instance.app_context():
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            return Settings.load_from_db()
    finally:
        conn.close()


def test_admin_requires_login(client: FlaskClient) -> None:
    rv = client.get("/admin/")
    assert rv.status_code == 302
    assert "/login" in rv.location


def test_admin_page(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get("/admin/")
    assert rv.status_code == 200
    assert b"/admin/site/general" in rv.data
    assert b"/admin/story/projects" in rv.data
    assert b"/admin/data/visibility" in rv.data
    assert b"/admin/media/logos" in rv.data
    assert b"/admin/system/cache" in rv.data


def test_admin_blueprint_pages_and_legacy_redirects(
    authenticated_client: FlaskClient,
) -> None:
    blueprint_pages = [
        "/admin/site/general",
        "/admin/site/start-page",
        "/admin/site/start-page?subtab=maps",
        "/admin/site/navigation",
        "/admin/site/footer",
        "/admin/site/legal-notice",
        "/admin/story/projects",
        "/admin/story/stakeholders",
        "/admin/story/publications",
        "/admin/story/about",
        "/admin/story/outcome",
        "/admin/data/visibility",
        "/admin/data/colors",
        "/admin/data/type-divisions",
        "/admin/data/filters",
        "/admin/data/vocabulary",
        "/admin/data/identifiers",
        "/admin/data/search",
        "/admin/media/logos",
        "/admin/media/icons",
        "/admin/media/team",
        "/admin/media/assets",
        "/admin/media/licenses",
        "/admin/system/cache",
        "/admin/system/database",
    ]
    for page in blueprint_pages:
        rv = authenticated_client.get(page)
        assert rv.status_code == 200, f"Failed on {page}"

    for tab in ("general", "team", "projects", "maps", "assets", "system"):
        rv_redir = authenticated_client.get(
            f"/admin/{tab}", follow_redirects=False
        )
        assert rv_redir.status_code == 302
        rv_dest = authenticated_client.get(
            f"/admin/{tab}", follow_redirects=True
        )
        assert rv_dest.status_code == 200

    assert (
        authenticated_client.get("/admin/does-not-exist-xyz").status_code
        == 404
    )


def test_admin_database_page_hidden_and_forbidden_for_manager() -> None:
    with client_for_role("manager", user_id=2, username="mgr") as mgr_client:
        rv_dash = mgr_client.get("/admin/")
        assert rv_dash.status_code == 200
        assert b"/admin/system/database" not in rv_dash.data
        assert mgr_client.get("/admin/system/database").status_code == 403


def test_update_legal_notice_sanitizes_and_persists(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv = authenticated_client.post(
        "/admin/update_legal_notice",
        data={
            "legal_notice_de": "<p>German notice</p><script>alert(1)</script>",
            "legal_notice_en": "<p>English notice</p>",
        },
        follow_redirects=True,
    )
    assert rv.status_code == 200
    assert b"Legal notice updated successfully." in rv.data

    saved = _load_settings_from_db(app_instance)
    assert "<script>" not in saved.legal_notice.get("de", "")
    assert "German notice" in saved.legal_notice.get("de", "")
    assert "English notice" in saved.legal_notice.get("en", "")


def test_available_colors_lifecycle_and_validation(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv_bad = authenticated_client.post(
        "/admin/add_available_color",
        data={"new_color": "invalid"},
        follow_redirects=True,
    )
    assert b"Invalid HEX code" in rv_bad.data

    color = "#abcdef"
    rv_add = authenticated_client.post(
        "/admin/add_available_color",
        data={"new_color": color},
        follow_redirects=True,
    )
    assert b"Color added successfully." in rv_add.data
    assert color in _load_settings_from_db(app_instance).available_colors

    rv_dup = authenticated_client.post(
        "/admin/add_available_color",
        data={"new_color": color},
        follow_redirects=True,
    )
    assert b"Color already exists" in rv_dup.data

    rv_del = authenticated_client.post(
        "/admin/delete_available_color",
        data={"color_to_delete": color},
        follow_redirects=True,
    )
    assert b"Color deleted successfully." in rv_del.data
    assert color not in _load_settings_from_db(app_instance).available_colors


def test_update_entity_colors_and_class_visibility_persist(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv_colors = authenticated_client.post(
        "/admin/update_entity_colors",
        data={
            "entity_colors-places": "#ff0000",
            "entity_colors-types": "#00ff00",
        },
        follow_redirects=True,
    )
    assert b"Entity colors updated successfully." in rv_colors.data
    saved = _load_settings_from_db(app_instance)
    assert saved.entity_colors["places"] == "#ff0000"
    assert saved.entity_colors["types"] == "#00ff00"

    rv_vis = authenticated_client.post(
        "/admin/update_class_visibility",
        data={
            "shown_classes": ["place", "feature"],
            "hidden_classes": ["reference"],
            "shown_types": "1, 2",
            "hidden_types": "3",
        },
        follow_redirects=True,
    )
    assert b"Class visibility updated successfully." in rv_vis.data
    saved_vis = _load_settings_from_db(app_instance)
    assert saved_vis.shown_classes == ["place", "feature"]
    assert saved_vis.hidden_classes == ["reference"]
    assert saved_vis.shown_types == [1, 2]
    assert saved_vis.hidden_types == [3]

    rv_bad_vis = authenticated_client.post(
        "/admin/update_class_visibility",
        data={"shown_types": "not-an-int"},
        follow_redirects=True,
    )
    assert b"Invalid ID format" in rv_bad_vis.data


def test_update_type_divisions_rejects_invalid_id(
    authenticated_client: FlaskClient,
) -> None:
    rv = authenticated_client.post(
        "/admin/update_type_divisions",
        data={"label_1": "Test", "ids_1": "invalid"},
        follow_redirects=True,
    )
    assert b"Invalid ID format" in rv.data


def test_delete_entry_blocks_main_project(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "histarchexplorer.models.admin.Admin.get_config_class_by_id",
        return_value=5,
    ):
        rv = authenticated_client.post(
            "/admin/delete_entry/1/sidebar-team", follow_redirects=True
        )
        assert b"Main Project cannot be deleted" in rv.data


def test_add_license_persists_and_cleans_up(
    authenticated_client: FlaskClient, app_instance: Flask
) -> None:
    spdx = "TEST-AUDIT-1.0"
    conn = connect(app_instance.config["DATABASE_NAME"])
    try:
        rv = authenticated_client.post(
            "/admin/add_license",
            data={
                "spdx_id": spdx,
                "uri": "https://example.com/license",
                "category": "LICENSE",
                "label": "Test Audit License",
            },
            follow_redirects=True,
        )
        assert rv.status_code == 200
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM tng.licenses WHERE spdx_id = %s", (spdx,)
            )
            assert cur.fetchone() is not None
    finally:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tng.licenses WHERE spdx_id = %s", (spdx,))
        conn.close()


def test_order_predefined_filters_route(
    authenticated_client: FlaskClient,
) -> None:
    criteria = [{"order": "1", "id": "11"}, {"order": 2, "id": 12}]
    with patch(
        "histarchexplorer.views.admin.data.update_predefined_filter_order"
    ) as mock_update:
        rv = authenticated_client.post(
            "/admin/predefined_filters/order",
            json={"criteria": criteria},
            follow_redirects=True,
        )

    assert rv.status_code == 200
    assert rv.get_json() == {"status": "ok"}
    mock_update.assert_called_once_with(
        [{"order": 1, "id": 11}, {"order": 2, "id": 12}]
    )


def test_file_upload_rename_and_validation_isolated(
    authenticated_client: FlaskClient, isolated_uploads: Path
) -> None:
    # Missing required fields on rename
    rv_req = authenticated_client.post(
        "/admin/rename_file",
        data={"file_type": "logo"},
        follow_redirects=True,
    )
    assert b"This field is required" in rv_req.data

    # Missing original file on rename
    rv_missing = authenticated_client.post(
        "/admin/rename_file",
        data={
            "old_name": "missing.png",
            "new_name": "renamed.png",
            "file_type": "logo",
        },
        follow_redirects=True,
    )
    assert b"Original file not found" in rv_missing.data

    # Upload & rename asset inside isolated_uploads
    rv_up = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file": (io.BytesIO(b"hello asset"), "sample.txt"),
            "file_type": "asset",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert rv_up.status_code == 200
    assert (isolated_uploads / "assets" / "sample.txt").exists()

    rv_ren = authenticated_client.post(
        "/admin/rename_file",
        data={
            "old_name": "sample.txt",
            "new_name": "renamed.txt",
            "file_type": "asset",
        },
        follow_redirects=True,
    )
    assert rv_ren.status_code == 200
    assert (isolated_uploads / "assets" / "renamed.txt").exists()
    assert not (isolated_uploads / "assets" / "sample.txt").exists()

    # Logo deletion is deactivated
    rv_del = authenticated_client.post(
        "/admin/delete_file",
        data={"filename": "missing.png", "file_type": "logo"},
        follow_redirects=True,
    )
    assert b"deactivated" in rv_del.data


def test_set_favicon_validation_and_error_handling(
    authenticated_client: FlaskClient, isolated_uploads: Path
) -> None:
    rv_empty = authenticated_client.post(
        "/admin/set_favicon", data={}, follow_redirects=True
    )
    assert b"No filename specified" in rv_empty.data

    (isolated_uploads / "logos" / "corrupt.png").write_bytes(b"not-a-png")
    rv_err = authenticated_client.post(
        "/admin/set_favicon",
        data={"filename": "corrupt.png"},
        follow_redirects=True,
    )
    assert b"Error creating favicon" in rv_err.data


def test_admin_cache_routes_mock_workers(
    authenticated_client: FlaskClient,
) -> None:
    rv_clear = authenticated_client.post("/admin/clear-cache")
    assert rv_clear.status_code == 302

    with patch(
        "histarchexplorer.views.admin.system.start_vocabulary_refresh",
        return_value=True,
    ) as mock_vocab:
        rv_sys = authenticated_client.post("/admin/refresh-system-cache")
        assert rv_sys.status_code == 302
        mock_vocab.assert_called_once()

    with patch(
        "histarchexplorer.views.admin.system.trigger_cache_warmup"
    ) as mock_trigger:
        rv_ent = authenticated_client.post("/admin/refresh-entity-cache")
        assert rv_ent.status_code == 302
        mock_trigger.assert_called_once()

    with patch(
        "histarchexplorer.views.admin.system.start_entity_warmup",
        return_value=True,
    ) as mock_warm:
        rv_warm = authenticated_client.post("/admin/warm-entity-cache")
        assert rv_warm.status_code == 302
        mock_warm.assert_called_once()


@pytest.mark.parametrize(
    ("key", "raw_value", "attr", "expected"),
    [
        ("index_map", [5], "index_map", 5),
        ("shown_types", 1234, "shown_types", [1234]),
        ("legal_notice", 99, "legal_notice", {}),
    ],
)
def test_settings_load_from_db_coerces_malformed_values(
    app_instance: Flask,
    restore_system_settings: None,
    key: str,
    raw_value: object,
    attr: str,
    expected: object,
) -> None:
    conn = connect(app_instance.config["DATABASE_NAME"])
    try:
        with app_instance.app_context():
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            g.cursor.execute(
                "INSERT INTO tng.system_settings (key, value) "
                "VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, psycopg2.extras.Json(raw_value)),
            )
            loaded = Settings.load_from_db()
            assert getattr(loaded, attr) == expected
    finally:
        conn.close()
