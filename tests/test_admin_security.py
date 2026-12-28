import io
import os
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from bcrypt import gensalt, hashpw
from flask import g
from flask.testing import FlaskClient

from histarchexplorer import cache, connect
from histarchexplorer.api.util import get_icon_url
from histarchexplorer.database.admin import (
    sanitize_richtext,
    update_file_license,
)
from histarchexplorer.models.config import add_display
from histarchexplorer.models.settings import Settings
from histarchexplorer.models.user import User
from histarchexplorer.services.admin_database import (
    create_db_backup,
    restore_db_backup,
)
from histarchexplorer.services.admin_files import is_safe_svg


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


def _fake_restore_subprocess(cmd, **_kwargs):
    if cmd[0] == "pg_restore" and "-l" in cmd:
        return MagicMock(
            returncode=0,
            stdout=(
                "6; 2615 1 SCHEMA - tng openatlas\n"
                "220; 1259 2 TABLE tng system_settings openatlas\n"
            ),
        )
    if cmd[0] == "pg_restore" and "-f" in cmd:
        sql_path = cmd[cmd.index("-f") + 1]
        with open(sql_path, "w", encoding="utf-8") as handle:
            handle.write("CREATE TABLE tng.system_settings (key text);\n")
    return MagicMock(returncode=0)


def test_restore_db_accepts_pgdmp_single_transaction(
    authenticated_client: FlaskClient,
) -> None:
    data = {"sql_file": (io.BytesIO(b"PGDMP\x01\x00test"), "backup.dump")}
    captured: list[tuple[list[str], str]] = []

    def _recording_run(cmd, **kwargs):
        result = _fake_restore_subprocess(cmd, **kwargs)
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
        assert len(captured) == 3
        psql_cmd, psql_sql = captured[-1]
        assert psql_cmd[0] == "psql"
        assert "--single-transaction" in psql_cmd
        assert "ON_ERROR_STOP=1" in psql_cmd
        assert psql_sql.startswith(
            "DROP SCHEMA IF EXISTS tng CASCADE;\nCREATE SCHEMA tng;\n"
        )


def test_db_ops_require_admin_role(client: FlaskClient) -> None:
    manager = MagicMock(
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        id=2,
        username="mgr",
        group="manager",
    )
    with patch("flask_login.utils._get_user", return_value=manager):
        assert client.post("/admin/backup_db").status_code == 403
        assert client.post("/admin/restore_db", data={}).status_code == 403
        assert client.post("/reset").status_code == 403


def test_sanitize_richtext_not_reversed_by_add_display(app_instance) -> None:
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
    authenticated_client: FlaskClient, app_instance
) -> None:
    prev = app_instance.config.get("WTF_CSRF_ENABLED")
    app_instance.config["WTF_CSRF_ENABLED"] = True
    try:
        rv = authenticated_client.post("/admin/clear-cache")
        assert rv.status_code == 400
    finally:
        app_instance.config["WTF_CSRF_ENABLED"] = prev


def test_svg_sanitizer_blocks_bypasses_and_allows_clean() -> None:
    class _FakeFile:
        def __init__(self, payload: bytes) -> None:
            self.stream = io.BytesIO(payload)

    payloads = [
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
    ]
    for bad in payloads:
        assert is_safe_svg(_FakeFile(bad)) is False

    clean = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        b'<circle cx="5" cy="5" r="4"/></svg>'
    )
    assert is_safe_svg(_FakeFile(clean)) is True


def test_uploaded_files_include_sandbox_csp(
    client: FlaskClient, tmp_path, app_instance
) -> None:
    (tmp_path / "app").mkdir()
    logos_dir = tmp_path / "uploads" / "logos"
    logos_dir.mkdir(parents=True)
    (logos_dir / "test.svg").write_text("<svg/>", encoding="utf-8")
    with patch.object(app_instance, "root_path", str(tmp_path / "app")):
        rv = client.get("/uploads/logos/test.svg")
        assert rv.status_code == 200
        csp = rv.headers.get("Content-Security-Policy", "")
        assert "sandbox" in csp
        assert "default-src 'none'" in csp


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


def test_login_open_redirect_and_uniform_error(client: FlaskClient) -> None:
    hashed = hashpw(b"secret", gensalt()).decode("utf-8")
    user = User(
        {
            "id": 1,
            "active": 1,
            "username": "admin",
            "password": hashed,
            "group_name": "admin",
            "real_name": "Admin",
        }
    )

    for evil_next in ["https://evil.com", "//evil.com", "/\\evil.com"]:
        with patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=user,
        ):
            rv = client.post(
                f"/login?next={evil_next}",
                data={"username": "admin", "password": "secret"},
            )
            assert rv.status_code == 302
            assert rv.location == "/"

    messages = []
    for lookup_user, pw in [
        (None, "secret"),
        (user, "wrong"),
        (
            User(
                {
                    "id": 1,
                    "active": 0,
                    "username": "admin",
                    "password": hashed,
                    "group_name": "admin",
                    "real_name": "Admin",
                }
            ),
            "secret",
        ),
    ]:
        with patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=lookup_user,
        ):
            rv = client.post(
                "/login",
                data={"username": "admin", "password": pw},
                follow_redirects=True,
            )
            assert b"Invalid username or password." in rv.data
            messages.append(rv.data)
    assert len(messages) == 3


def test_non_manager_user_blocked_from_admin(client: FlaskClient) -> None:
    regular = MagicMock(
        is_authenticated=True,
        is_active=True,
        is_anonymous=False,
        id=9,
        username="viewer",
        group="user",
    )
    with patch("flask_login.utils._get_user", return_value=regular):
        assert client.get("/admin/").status_code == 403
        assert client.post("/refresh-cache/1").status_code == 403
        assert (
            client.post("/admin/add_publication", data={}).status_code == 403
        )


def test_cross_type_file_license_isolation(app_instance) -> None:
    with app_instance.test_request_context():
        g.cursor = MagicMock()
        g.cursor.fetchone.return_value = {"id": 7}
        update_file_license("same.png", 1, "Attr", file_type="asset")
        first_call = g.cursor.execute.call_args_list[0][0]
        assert "type = %s" in first_call[0]
        assert first_call[1] == ("same.png", "asset")


def test_malformed_int_inputs_do_not_500(
    authenticated_client: FlaskClient,
) -> None:
    rv_pub = authenticated_client.post(
        "/admin/add_publication",
        data={"title": "Test", "year": "not-a-year"},
        follow_redirects=True,
    )
    assert rv_pub.status_code == 200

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
    authenticated_client: FlaskClient, app_instance
) -> None:
    conn = connect(app_instance.config["DATABASE_NAME"])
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
    finally:
        conn.close()


def test_rename_file_blocks_extension_change_and_unsafe_svg(
    authenticated_client: FlaskClient, tmp_path, app_instance
) -> None:
    class _FakeFile:
        def __init__(self, payload: bytes) -> None:
            self.stream = io.BytesIO(payload)

    extra_unsafe = [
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
    ]
    for bad in extra_unsafe:
        assert is_safe_svg(_FakeFile(bad)) is False

    clean_local_use = (
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<defs><circle id="dot" cx="5" cy="5" r="4"/></defs>'
        b'<use href="#dot"/></svg>'
    )
    assert is_safe_svg(_FakeFile(clean_local_use)) is True

    (tmp_path / "app").mkdir()
    payload = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
    )
    with patch.object(app_instance, "root_path", str(tmp_path / "app")):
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
        assert (tmp_path / "uploads" / "assets" / "payload.txt").exists()
        assert not (tmp_path / "uploads" / "assets" / "payload.svg").exists()
        authenticated_client.post(
            "/admin/delete_file",
            data={"filename": "payload.txt", "file_type": "asset"},
            follow_redirects=True,
        )


def _prepare_upload_tree(tmp_path) -> None:
    (tmp_path / "app").mkdir()
    for folder, fname, content in [
        ("logos", "test.svg", "<svg/>"),
        ("assets", "x.txt", "secret asset"),
        ("team", "x.png", "png"),
        ("icons", "x.svg", "<svg/>"),
    ]:
        target_dir = tmp_path / "uploads" / folder
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / fname).write_text(content, encoding="utf-8")


def test_access_restriction_blocks_anonymous_protected_uploads(
    client: FlaskClient, tmp_path, app_instance
) -> None:
    _prepare_upload_tree(tmp_path)
    restricted = Settings(access_restriction=True)
    with (
        patch.object(app_instance, "root_path", str(tmp_path / "app")),
        patch(
            "histarchexplorer.Settings.load_from_db", return_value=restricted
        ),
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

    with app_instance.test_request_context():
        icon_url = get_icon_url("../../etc/passwd")
        assert ".." not in icon_url


def test_access_restriction_allows_authenticated_protected_uploads(
    authenticated_client: FlaskClient, tmp_path, app_instance
) -> None:
    _prepare_upload_tree(tmp_path)
    restricted = Settings(access_restriction=True)
    with (
        patch.object(app_instance, "root_path", str(tmp_path / "app")),
        patch(
            "histarchexplorer.Settings.load_from_db", return_value=restricted
        ),
    ):
        rv_asset = authenticated_client.get("/uploads/assets/x.txt")
        assert rv_asset.status_code == 200
        rv_asset.close()


def test_admin_database_uses_pgpassfile_and_timeout(tmp_path) -> None:
    cfg: dict[str, Any] = {
        "DATABASE_HOST": "localhost",
        "DATABASE_PORT": 5432,
        "DATABASE_NAME": "tng",
        "DATABASE_USER": "openatlas",
        "DATABASE_PASS": "s3cr:et\\pass",
        "DATABASE_TMP_DIR": str(tmp_path / "db-tmp"),
    }
    captured: list[dict] = []

    def _fake_run(cmd, **kwargs):
        if "PGPASSFILE" in kwargs.get("env", {}):
            passfile = kwargs["env"]["PGPASSFILE"]
            with open(passfile, encoding="utf-8") as handle:
                content = handle.read()
            captured.append(
                {
                    "env": dict(kwargs["env"]),
                    "timeout": kwargs.get("timeout"),
                    "pgpass_exists": os.path.exists(passfile),
                    "pgpass_mode": os.stat(passfile).st_mode & 0o777,
                    "pgpass_content": content,
                }
            )
        return _fake_restore_subprocess(cmd, **kwargs)

    with patch("subprocess.run", side_effect=_fake_run):
        backup_path, _name = create_db_backup(cfg)
        if os.path.exists(backup_path):
            os.remove(backup_path)
        restore_db_backup(
            MagicMock(filename="b.dump", stream=io.BytesIO(b"PGDMP\x01\x00")),
            cfg,
        )

    assert len(captured) == 2
    for call in captured:
        assert "PGPASSWORD" not in call["env"]
        assert "lock_timeout=" in call["env"]["PGOPTIONS"]
        assert call["timeout"] == 120
        assert call["pgpass_exists"] is True
        assert call["pgpass_mode"] == 0o600
        assert "s3cr\\:et\\\\pass" in call["pgpass_content"]
        assert not os.path.exists(call["env"]["PGPASSFILE"])
    assert (os.stat(cfg["DATABASE_TMP_DIR"]).st_mode & 0o777) == 0o700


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


def test_login_rate_limit(client: FlaskClient) -> None:
    from histarchexplorer.views.login import reset_login_failures

    test_user = "ratelimit_audit_user"
    try:
        with patch(
            "histarchexplorer.models.user.User.get_by_username",
            return_value=None,
        ):
            for _i in range(10):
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


def _fetch_raw_settings(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT key, value FROM tng.system_settings")
        return {r[0]: r[1] for r in cur.fetchall()}


def test_menu_management_preserves_mandatory_items(
    authenticated_client: FlaskClient, app_instance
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
        menu = _fetch_raw_settings(conn)["menu_management"]
        assert menu["start_page"]["show"] is True
        assert menu["start_page"]["page_type"] == "individual"
        assert menu["legal_notice"]["show"] is True
        assert menu["about"]["page_type"] == "default"
    finally:
        conn.close()


def test_restore_db_clears_cache(authenticated_client: FlaskClient) -> None:
    data = {"sql_file": (io.BytesIO(b"PGDMP\x01\x00test"), "backup.dump")}
    with (
        patch("subprocess.run", side_effect=_fake_restore_subprocess),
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
