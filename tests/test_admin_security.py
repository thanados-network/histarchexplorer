import io
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import requests
from flask import Flask, g
from flask.testing import FlaskClient

from histarchexplorer import connect
from histarchexplorer.api.util import get_icon_url
from histarchexplorer.database.admin import sanitize_richtext
from histarchexplorer.models.config import add_display
from histarchexplorer.models.settings import Settings
from histarchexplorer.services.admin_files import is_safe_svg
from tests.conftest import client_for_role, fake_restore_subprocess


class _FakeUploadFile:
    def __init__(self, payload: bytes) -> None:
        self.stream = io.BytesIO(payload)


def test_restore_db_rejects_sql_and_non_pgdmp(
    authenticated_client: FlaskClient,
) -> None:
    for filename, payload in [
        ("evil.sql", b"\\g |id"),
        ("fake.dump", b"SELECT 1;"),
    ]:
        data = {"sql_file": (io.BytesIO(payload), filename)}
        with patch("subprocess.run") as mock_run:
            rv = authenticated_client.post(
                "/admin/restore_db",
                data=data,
                content_type="multipart/form-data",
                follow_redirects=True,
            )
            assert rv.status_code == 200
            assert b"Invalid dump file" in rv.data
            mock_run.assert_not_called()


def test_restore_db_accepts_pgdmp_single_transaction(
    authenticated_client: FlaskClient,
) -> None:
    data = {"sql_file": (io.BytesIO(b"PGDMP\x01\x00test"), "backup.dump")}
    captured: list[tuple[list[str], str]] = []
    restore_runner = fake_restore_subprocess()

    def _recording_run(cmd: list[str], **kwargs: Any) -> Any:
        result = restore_runner(cmd, **kwargs)
        sql_head = ""
        if cmd[0] == "psql" and "-f" in cmd:
            sql_path = cmd[cmd.index("-f") + 1]
            with open(sql_path, encoding="utf-8") as handle:
                sql_head = handle.read(200)
        captured.append((list(cmd), sql_head))
        return result

    with patch("subprocess.run", side_effect=_recording_run):
        rv = authenticated_client.post(
            "/admin/restore_db",
            data=data,
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert rv.status_code == 200
        psql_calls = [
            (cmd, sql) for cmd, sql in captured if cmd and cmd[0] == "psql"
        ]
        assert len(psql_calls) == 1
        psql_cmd, psql_sql = psql_calls[0]
        assert "--single-transaction" in psql_cmd
        assert "ON_ERROR_STOP=1" in psql_cmd
        assert psql_sql.startswith(
            "DROP SCHEMA IF EXISTS tng CASCADE;\nCREATE SCHEMA tng;\n"
        )


def test_restore_db_clears_cache(authenticated_client: FlaskClient) -> None:
    data = {"sql_file": (io.BytesIO(b"PGDMP\x01\x00test"), "backup.dump")}
    with (
        patch("subprocess.run", side_effect=fake_restore_subprocess()),
        patch("histarchexplorer.views.admin.system.cache.clear") as mock_clear,
    ):
        rv = authenticated_client.post(
            "/admin/restore_db",
            data=data,
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert rv.status_code == 200
        mock_clear.assert_called_once()


def test_db_ops_require_admin_role() -> None:
    with client_for_role("manager", user_id=2, username="mgr") as mgr_client:
        assert mgr_client.post("/admin/backup_db").status_code == 403
        assert mgr_client.post("/admin/restore_db", data={}).status_code == 403
        assert mgr_client.post("/reset").status_code == 403


def test_non_manager_user_blocked_from_admin() -> None:
    with client_for_role("user", user_id=9, username="viewer") as user_client:
        assert user_client.get("/admin/").status_code == 403
        assert user_client.post("/refresh-cache/1").status_code == 403
        assert (
            user_client.post("/admin/add_publication", data={}).status_code
            == 403
        )


def test_sanitize_richtext_not_reversed_by_add_display(
    app_instance: Flask,
) -> None:
    raw = "&lt;img src=x onerror=alert(1)&gt;"
    cleaned = sanitize_richtext(raw)
    with app_instance.test_request_context():
        g.language = "en"
        g.preferred_language = "en"
        displayed = add_display({"en": cleaned}, unescape=False)
    assert (
        displayed["display"]["label"] == "&lt;img src=x onerror=alert(1)&gt;"
    )
    assert "<img" not in displayed["display"]["label"]


@pytest.mark.parametrize(
    "path",
    [
        "/logout",
        "/refresh-cache/1",
        "/admin/delete_link/1/nav-projects/1",
        "/admin/add_link/",
        "/admin/delete_entry/1/nav-projects",
        "/edit_entry",
        "/reset",
    ],
)
def test_mutating_routes_reject_get(
    authenticated_client: FlaskClient, path: str
) -> None:
    rv = authenticated_client.get(path)
    assert rv.status_code == 405


def test_admin_tab_like_mutating_paths_do_not_mutate_on_get(
    authenticated_client: FlaskClient,
) -> None:
    with (
        patch("histarchexplorer.models.admin.Admin.delete_map") as m_map,
        patch("histarchexplorer.views.admin.system.cache.clear") as m_clr,
        patch(
            "histarchexplorer.views.admin.system.trigger_cache_warmup"
        ) as m_w,
        patch(
            "histarchexplorer.views.admin.system.start_vocabulary_refresh"
        ) as m_voc,
        patch("histarchexplorer.views.admin.system.create_db_backup") as m_bk,
        patch(
            "histarchexplorer.views.admin.story.delete_publication"
        ) as m_pub,
    ):
        for path in [
            "/admin/delete_map/1",
            "/admin/clear-cache",
            "/admin/warm-entity-cache",
            "/admin/refresh-stale-entities",
            "/admin/refresh-entity-cache",
            "/admin/refresh-system-cache",
            "/admin/backup_db",
            "/admin/delete_publication/1",
        ]:
            rv = authenticated_client.get(path)
            assert rv.status_code in (404, 405)
        m_map.assert_not_called()
        m_clr.assert_not_called()
        m_w.assert_not_called()
        m_voc.assert_not_called()
        m_bk.assert_not_called()
        m_pub.assert_not_called()


def test_csrf_enforced_when_enabled(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app_instance.config, "WTF_CSRF_ENABLED", True)
    rv = authenticated_client.post("/admin/clear-cache")
    assert rv.status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<a xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'xlink:href="&#x6a;avascript:alert(1)"><text>x</text></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<foreignObject><body onload="alert(1)"/></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<animate attributeName="href" to="javascript:alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<use href="data:image/svg+xml;base64,PHN2Zz4="/></svg>',
        b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b"<style>@import url(https://evil.tld/x.css);</style></svg>",
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<feImage href="https://evil.tld/img.png"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<animateTransform attributeName="transform"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<animateMotion path="M0,0 L10,10"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><mpath/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<use href="https://evil.tld/x.svg#a"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<rect style="fill:url(https://evil.tld/x)"/></svg>',
    ],
)
def test_svg_sanitizer_blocks_unsafe_payloads(payload: bytes) -> None:
    assert is_safe_svg(_FakeUploadFile(payload)) is False


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        b'<circle cx="5" cy="5" r="4"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<defs><circle id="dot" cx="5" cy="5" r="4"/></defs>'
        b'<use href="#dot"/></svg>',
    ],
)
def test_svg_sanitizer_allows_clean_svg(payload: bytes) -> None:
    assert is_safe_svg(_FakeUploadFile(payload)) is True


def test_rename_file_blocks_extension_change(
    authenticated_client: FlaskClient, isolated_uploads: Path
) -> None:
    payload = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
    )
    rv_up = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file": (io.BytesIO(payload), "payload.txt"),
            "file_type": "asset",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert rv_up.status_code == 200
    rv_ren = authenticated_client.post(
        "/admin/rename_file",
        data={
            "old_name": "payload.txt",
            "new_name": "payload.svg",
            "file_type": "asset",
        },
        follow_redirects=True,
    )
    assert rv_ren.status_code == 200
    assert b"Cannot change file extension when renaming." in rv_ren.data
    assert (isolated_uploads / "assets" / "payload.txt").exists()
    assert not (isolated_uploads / "assets" / "payload.svg").exists()


def test_uploaded_files_include_sandbox_csp(
    client: FlaskClient, isolated_uploads: Path
) -> None:
    (isolated_uploads / "logos" / "test.svg").write_text(
        "<svg/>", encoding="utf-8"
    )
    rv = client.get("/uploads/logos/test.svg")
    try:
        assert rv.status_code == 200
        csp = rv.headers.get("Content-Security-Policy", "")
        assert "sandbox" in csp
        assert "default-src 'none'" in csp
    finally:
        rv.close()


def test_color_and_uri_validation(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post(
        "/admin/update_entity_colors",
        data={"entity_colors-places": "red; background:url(javascript:1)"},
        follow_redirects=True,
    )
    assert b"Invalid HEX code" in rv.data

    rv_lic = authenticated_client.post(
        "/admin/add_license",
        data={
            "spdx_id": "BAD-1",
            "uri": "javascript:alert(1)",
            "label": "Bad",
            "category": "LICENSE",
        },
        follow_redirects=True,
    )
    assert b"URI must use http:// or https://" in rv_lic.data

    rv_pub = authenticated_client.post(
        "/admin/add_publication",
        data={"title": "Bad Pub", "url": "javascript:alert(1)"},
        follow_redirects=True,
    )
    assert b"Publication URL must use http:// or https://" in rv_pub.data


def test_malformed_int_inputs_do_not_500(
    authenticated_client: FlaskClient,
) -> None:
    rv_edit = authenticated_client.post(
        "/admin/edit_publication",
        data={"id": "bad-id", "title": "Test"},
        follow_redirects=True,
    )
    assert rv_edit.status_code == 200
    assert b"Invalid publication input" in rv_edit.data

    rv_footer = authenticated_client.post(
        "/admin/update_footer_content",
        data={"footer_logos": ["bad"]},
        follow_redirects=True,
    )
    assert rv_footer.status_code == 200
    assert b"Invalid logo ID format" in rv_footer.data


def test_admin_page_survives_class_count_api_failure(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "histarchexplorer.api.api_access.ApiAccess."
        "get_entities_count_by_case_studies",
        side_effect=requests.RequestException("API down"),
    ):
        rv = authenticated_client.get("/admin/")
        assert rv.status_code == 200


def test_publication_crud_and_reentrant_transaction(
    authenticated_client: FlaskClient, app_instance: Flask
) -> None:
    conn = connect(app_instance.config["DATABASE_NAME"])
    pub_id: int | None = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT e.id FROM tng.entities e "
                "JOIN tng.classes c ON e.class_id = c.id "
                "WHERE c.name IN ('project', 'main-project') LIMIT 1"
            )
            row = cur.fetchone()
            project_ids = [str(row[0])] if row else []

        rv_add = authenticated_client.post(
            "/admin/add_publication",
            data={
                "title": "Reentrant Audit Pub",
                "authors": "Audit Tester",
                "year": "2026",
                "publication_type": "Article",
                "url": "https://example.org/pub",
                "projects": project_ids,
            },
            follow_redirects=True,
        )
        assert rv_add.status_code == 200
        assert b"Publication added successfully." in rv_add.data

        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM tng.publications WHERE title = %s",
                ("Reentrant Audit Pub",),
            )
            pub_row = cur.fetchone()
            assert pub_row is not None
            pub_id = pub_row[0]

        rv_edit = authenticated_client.post(
            "/admin/edit_publication",
            data={
                "id": str(pub_id),
                "title": "Updated Audit Pub",
                "authors": "Audit Tester 2",
                "year": "2025",
                "publication_type": "Works",
                "url": "https://example.org/pub2",
                "projects": project_ids,
            },
            follow_redirects=True,
        )
        assert rv_edit.status_code == 200
        assert b"Publication updated successfully." in rv_edit.data

        rv_bad_fk = authenticated_client.post(
            "/admin/add_publication",
            data={"title": "FK Fail Pub", "file_id": "999999999"},
            follow_redirects=True,
        )
        assert rv_bad_fk.status_code == 200
        assert b"Error adding publication." in rv_bad_fk.data

        rv_del = authenticated_client.post(
            f"/admin/delete_publication/{pub_id}", follow_redirects=True
        )
        assert rv_del.status_code == 200
        assert b"Publication deleted successfully." in rv_del.data
        pub_id = None
    finally:
        if pub_id is not None:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM tng.publications WHERE id = %s", (pub_id,)
                )
        conn.close()


def _seed_uploads(uploads_dir: Path) -> None:
    (uploads_dir / "logos" / "test.svg").write_text("<svg/>", encoding="utf-8")
    (uploads_dir / "assets" / "x.txt").write_text(
        "secret asset", encoding="utf-8"
    )
    (uploads_dir / "team" / "x.png").write_text("png", encoding="utf-8")
    (uploads_dir / "icons" / "x.svg").write_text("<svg/>", encoding="utf-8")


def test_access_restriction_blocks_anonymous_protected_uploads(
    client: FlaskClient, isolated_uploads: Path
) -> None:
    _seed_uploads(isolated_uploads)
    restricted = Settings(access_restriction=True)
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=restricted
    ):
        for protected in [
            "/uploads/assets/x.txt",
            "/uploads/team/x.png",
            "/uploads/icons/x.svg",
        ]:
            rv_anon = client.get(protected, follow_redirects=False)
            assert rv_anon.status_code == 302
            assert "/login" in rv_anon.location
            rv_anon.close()

        rv_logo = client.get("/uploads/logos/test.svg")
        assert rv_logo.status_code == 200
        rv_logo.close()


def test_access_restriction_allows_authenticated_protected_uploads(
    authenticated_client: FlaskClient, isolated_uploads: Path
) -> None:
    _seed_uploads(isolated_uploads)
    restricted = Settings(access_restriction=True)
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=restricted
    ):
        rv_asset = authenticated_client.get("/uploads/assets/x.txt")
        assert rv_asset.status_code == 200
        rv_asset.close()


def test_get_icon_url_blocks_path_traversal(app_instance: Flask) -> None:
    with app_instance.test_request_context():
        assert ".." not in get_icon_url("../../etc/passwd")


def test_entry_map_and_background_validation(
    authenticated_client: FlaskClient,
) -> None:
    rv_bad_url = authenticated_client.post(
        "/admin/add_entry",
        data={
            "category": "projects",
            "acronym": "BAD",
            "name_en": "Bad",
            "website": "javascript:alert(1)",
        },
        follow_redirects=True,
    )
    assert rv_bad_url.status_code == 200
    assert b"Website URL must use http:// or https://" in rv_bad_url.data

    rv_bad_cat = authenticated_client.post(
        "/admin/add_entry",
        data={"category": "../../evil", "name_en": "X"},
        follow_redirects=False,
    )
    assert rv_bad_cat.status_code == 302
    assert "evil" not in rv_bad_cat.location

    rv_bad_map = authenticated_client.post(
        "/admin/add_map",
        data={
            "name": "BadMap",
            "displayname": "Bad Map",
            "description": "javascript:alert(1)",
        },
        follow_redirects=True,
    )
    assert b"URI must use http:// or https://" in rv_bad_map.data

    rv_bad_bg = authenticated_client.post(
        "/admin/choose_index_background",
        data={"imgmap": "invalid"},
        follow_redirects=True,
    )
    assert b"Invalid background type selection." in rv_bad_bg.data

    rv_bad_img = authenticated_client.post(
        "/admin/choose_index_background",
        data={"imgmap": "image", "default_img": "javascript:alert(1)"},
        follow_redirects=True,
    )
    assert b"Invalid background image selection." in rv_bad_img.data


def test_menu_management_preserves_mandatory_items(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv = authenticated_client.post(
        "/admin/update_menu_management",
        data={
            "page_type_start_page": "individual",
            "show_about": "on",
            "page_type_about": "invalid",
        },
        follow_redirects=True,
    )
    assert rv.status_code == 200

    conn = connect(app_instance.config["DATABASE_NAME"])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT value FROM tng.system_settings "
                "WHERE key = 'menu_management'"
            )
            menu = cur.fetchone()[0]
        assert menu["start_page"]["show"] is True
        assert menu["start_page"]["page_type"] == "individual"
        assert menu["legal_notice"]["show"] is True
        assert menu["about"]["page_type"] == "default"
    finally:
        conn.close()
