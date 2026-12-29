import io
import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras
import pytest
from flask import Flask, g
from flask.testing import FlaskClient
from PIL import Image

from histarchexplorer import connect
from histarchexplorer.database.admin import (
    ALLOWED_SORT_TABLES,
    check_if_config_entry_exist,
    check_if_main_project_exist,
    get_config_class_by_id,
    update_file_license,
    update_sort_order,
)
from histarchexplorer.database.publications import get_publication_by_id
from histarchexplorer.models.settings import Settings
from histarchexplorer.services.config_cache import invalidate_config_cache


def _db_conn(app_instance: Flask) -> psycopg2.extensions.connection:
    return psycopg2.connect(
        dbname=app_instance.config["DATABASE_NAME"],
        user=app_instance.config["DATABASE_USER"],
        password=app_instance.config["DATABASE_PASS"],
        host=app_instance.config["DATABASE_HOST"],
        port=app_instance.config["DATABASE_PORT"],
    )


def _load_settings(app_instance: Flask) -> Settings:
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


def _fetch_all(
    app_instance: Flask, query: str, params: tuple[Any, ...] = ()
) -> list[dict[str, Any]]:
    conn = _db_conn(app_instance)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _execute_sql(
    app_instance: Flask, query: str, params: tuple[Any, ...] = ()
) -> None:
    conn = _db_conn(app_instance)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(query, params)
    finally:
        conn.close()


@pytest.fixture()
def restore_tng_data(app_instance: Flask) -> Generator[None]:
    """Snapshot and restore mutable tng tables touched by admin tests."""
    tables = [
        "maps",
        "predefined_filters",
        "links",
        "publication_entities",
        "publications",
        "file_licenses",
        "files",
        "licenses",
        "entities",
    ]
    conn = _db_conn(app_instance)
    snapshots: dict[str, tuple[list[str], list[tuple[Any, ...]]]] = {}
    try:
        with conn.cursor() as cur:
            for tbl in tables:
                cur.execute(f"SELECT * FROM tng.{tbl}")
                cols = [desc[0] for desc in cur.description or ()]
                snapshots[tbl] = (cols, cur.fetchall())
        yield
    finally:
        try:
            with conn, conn.cursor() as cur:
                for tbl in (
                    "publication_entities",
                    "publications",
                    "links",
                    "file_licenses",
                    "files",
                    "licenses",
                    "predefined_filters",
                    "maps",
                    "entities",
                ):
                    cur.execute(f"DELETE FROM tng.{tbl}")
                for tbl in reversed(tables):
                    cols, rows = snapshots[tbl]
                    if not rows:
                        continue
                    col_sql = ", ".join(cols)
                    placeholders = ", ".join(["%s"] * len(cols))
                    wrapped = [
                        tuple(
                            psycopg2.extras.Json(val)
                            if isinstance(val, (dict, list))
                            else val
                            for val in row
                        )
                        for row in rows
                    ]
                    cur.executemany(
                        f"INSERT INTO tng.{tbl} ({col_sql}) "
                        f"OVERRIDING SYSTEM VALUE VALUES ({placeholders})",
                        wrapped,
                    )
        finally:
            conn.close()
        invalidate_config_cache()


def _make_png_bytes(color: tuple[int, int, int] = (10, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=color).save(buf, format="PNG")
    return buf.getvalue()


def test_site_general_settings_and_background(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv = authenticated_client.post(
        "/admin/update_general_settings",
        data={
            "darkMode": "y",
            "accessRestriction": "y",
            "languageSelection": "y",
            "selectedLanguages": ["en", "de"],
            "preferredLanguage": "de",
        },
        follow_redirects=True,
    )
    assert rv.status_code == 200
    assert b"General settings updated successfully" in rv.data
    saved = _load_settings(app_instance)
    assert saved.darkmode is True
    assert saved.access_restriction is True
    assert saved.selected_languages == ["en", "de"]
    assert saved.preferred_language == "de"

    # Invalid preferred language triggers form error path
    rv_bad_lang = authenticated_client.post(
        "/admin/update_general_settings",
        data={"preferredLanguage": "zz"},
        follow_redirects=True,
    )
    assert rv_bad_lang.status_code == 200

    # Background mode validation
    rv_bad_mode = authenticated_client.post(
        "/admin/choose_index_background",
        data={"imgmap": "video"},
        follow_redirects=True,
    )
    assert b"Invalid background type selection." in rv_bad_mode.data

    # Background image traversal validation
    rv_bad_img = authenticated_client.post(
        "/admin/choose_index_background",
        data={"imgmap": "image", "default_img": "../secret.png"},
        follow_redirects=True,
    )
    assert b"Invalid background image selection." in rv_bad_img.data

    rv_bg = authenticated_client.post(
        "/admin/choose_index_background",
        data={
            "imgmap": "map",
            "default_img": "hero.jpg",
            "mapselection": "2",
            "greyscale": "on",
        },
        follow_redirects=True,
    )
    assert b"Index background updated successfully" in rv_bg.data
    saved_bg = _load_settings(app_instance)
    assert saved_bg.img_map == "map"
    assert saved_bg.index_map == 2
    assert saved_bg.index_img == "hero.jpg"
    assert saved_bg.greyscale is True


def test_site_maps_crud_and_validation(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_tng_data: None,
) -> None:
    rv_add = authenticated_client.post(
        "/admin/add_map",
        data={
            "name": "int_test_map",
            "displayname": "Integration Test Map",
            "inputorder": "7",
            "description": "https://example.org/{z}/{x}/{y}.png",
        },
        follow_redirects=True,
    )
    assert rv_add.status_code == 200
    assert b"added successfully" in rv_add.data

    rows = _fetch_all(
        app_instance,
        "SELECT id, name, display_name, sortorder FROM tng.maps "
        "WHERE name = %s",
        ("int_test_map",),
    )
    assert len(rows) == 1
    map_id = rows[0]["id"]

    # Validation errors on edit_map
    rv_no_id = authenticated_client.post(
        "/admin/edit_map",
        data={
            "name": "x",
            "displayname": "X",
            "inputorder": "1",
            "description": "https://example.org/{z}/{x}/{y}.png",
        },
        follow_redirects=True,
    )
    assert b"Map ID is required" in rv_no_id.data

    rv_bad_id = authenticated_client.post(
        "/admin/edit_map",
        data={
            "map_id": "abc",
            "name": "x",
            "displayname": "X",
            "inputorder": "1",
            "description": "https://example.org/{z}/{x}/{y}.png",
        },
        follow_redirects=True,
    )
    assert b"Invalid Map ID format" in rv_bad_id.data

    rv_missing = authenticated_client.post(
        "/admin/edit_map",
        data={
            "map_id": "999999",
            "name": "x",
            "displayname": "X",
            "inputorder": "1",
            "description": "https://example.org/{z}/{x}/{y}.png",
        },
        follow_redirects=True,
    )
    assert b"Map not found." in rv_missing.data

    rv_edit = authenticated_client.post(
        "/admin/edit_map",
        data={
            "map_id": str(map_id),
            "name": "int_test_map_upd",
            "displayname": "Updated Map",
            "inputorder": "9",
            "description": "https://example.org/upd/{z}/{x}/{y}.png",
        },
        follow_redirects=True,
    )
    assert b"Map updated successfully" in rv_edit.data
    updated = _fetch_all(
        app_instance, "SELECT * FROM tng.maps WHERE id = %s", (map_id,)
    )
    assert updated[0]["name"] == "int_test_map_upd"
    assert updated[0]["sortorder"] == 9

    # Sort maps via JSON endpoint
    rv_sort = authenticated_client.post(
        "/sortlinks",
        json={"table": "maps", "criteria": [{"id": map_id, "order": 42}]},
    )
    assert rv_sort.status_code == 200
    assert rv_sort.get_json() == {"status": "ok"}

    rv_del = authenticated_client.post(
        f"/admin/delete_map/{map_id}", follow_redirects=True
    )
    assert b"Map deleted successfully!" in rv_del.data
    assert (
        _fetch_all(
            app_instance, "SELECT id FROM tng.maps WHERE id = %s", (map_id,)
        )
        == []
    )


def test_site_menu_and_footer_settings(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    rv_menu = authenticated_client.post(
        "/admin/update_menu_management",
        data={
            "show_browse": "on",
            "page_type_browse": "default",
            "page_type_outcome": "invalid_type",
        },
        follow_redirects=True,
    )
    assert b"Menu settings updated successfully." in rv_menu.data
    saved = _load_settings(app_instance)
    assert saved.menu_management["start_page"]["show"] is True
    assert saved.menu_management["outcome"]["page_type"] == "default"

    rv_bad_logo = authenticated_client.post(
        "/admin/update_footer_content",
        data={"footer_logos": ["not-an-int"]},
        follow_redirects=True,
    )
    assert b"Invalid logo ID format." in rv_bad_logo.data

    rv_footer = authenticated_client.post(
        "/admin/update_footer_content",
        data={
            "footer_logos": ["1", "2", "3"],
            "footer_logo_order": json.dumps([3, 1]),
        },
        follow_redirects=True,
    )
    assert b"Footer logos updated successfully." in rv_footer.data
    assert _load_settings(app_instance).footer_logos == [3, 1, 2]

    rv_footer_bad_json = authenticated_client.post(
        "/admin/update_footer_content",
        data={
            "footer_logos": ["4", "5"],
            "footer_logo_order": "{broken",
        },
        follow_redirects=True,
    )
    assert b"Footer logos updated successfully." in rv_footer_bad_json.data
    assert _load_settings(app_instance).footer_logos == [4, 5]


def test_story_entities_and_links_lifecycle(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_tng_data: None,
) -> None:
    # Ensure we test against empty entities table or known main-project state
    _execute_sql(app_instance, "DELETE FROM tng.links")
    _execute_sql(app_instance, "DELETE FROM tng.publication_entities")
    _execute_sql(app_instance, "DELETE FROM tng.entities")

    # Invalid category
    rv_bad_cat = authenticated_client.post(
        "/admin/add_entry",
        data={"category": "unknown-cat"},
        follow_redirects=True,
    )
    assert b"Invalid category." in rv_bad_cat.data

    # Invalid website URL
    rv_bad_url = authenticated_client.post(
        "/admin/add_entry",
        data={"category": "projects", "website": "javascript:alert(1)"},
        follow_redirects=True,
    )
    assert b"http:// or https://" in rv_bad_url.data

    # Add main project
    rv_main = authenticated_client.post(
        "/admin/add_entry",
        data={
            "category": "main-project",
            "name_en": "Main Integration Project",
            "name_de": "Hauptprojekt",
            "description_en": "<p>Desc</p><script>bad()</script>",
            "acronym": "MIP",
            "website": "https://example.org",
            "email": "info@example.org",
        },
        follow_redirects=True,
    )
    assert rv_main.status_code == 200
    assert b"Entry added successfully!" in rv_main.data

    # Second main project must fail with TooManyMainProjects
    rv_dup_main = authenticated_client.post(
        "/admin/add_entry",
        data={"category": "main-project", "name_en": "Second Main"},
        follow_redirects=True,
    )
    assert b"Only one main project allowed" in rv_dup_main.data

    # Add sub-project and person
    rv_proj = authenticated_client.post(
        "/admin/add_entry",
        data={
            "category": "projects",
            "name_en": "Sub Project Alpha",
            "acronym": "SPA",
            "case_study": "123",
        },
        follow_redirects=True,
    )
    assert b"Entry added successfully!" in rv_proj.data

    rv_person = authenticated_client.post(
        "/admin/add_entry",
        data={
            "category": "persons",
            "name": "Ada Lovelace",
            "description": "<p>Bio</p>",
            "orcid_id": "0000-0001-2345-6789",
        },
        follow_redirects=True,
    )
    assert b"Entry added successfully!" in rv_person.data

    entities = _fetch_all(
        app_instance,
        "SELECT id, class_id, name, description FROM tng.entities",
    )
    assert len(entities) == 3
    main_id = next(e["id"] for e in entities if e["class_id"] == 5)
    proj_id = next(e["id"] for e in entities if e["class_id"] == 1)
    person_id = next(e["id"] for e in entities if e["class_id"] == 2)
    main_desc = next(e["description"] for e in entities if e["id"] == main_id)
    assert "<script>" not in json.dumps(main_desc)

    with app_instance.app_context():
        conn = connect(app_instance.config["DATABASE_NAME"])
        try:
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            assert check_if_main_project_exist() is True
            assert check_if_config_entry_exist(proj_id) is True
            assert get_config_class_by_id(main_id) == 5
            with pytest.raises(ValueError):
                update_sort_order("nonexistent_table", [])
            assert "links" in ALLOWED_SORT_TABLES
        finally:
            conn.close()

    # Edit entry missing config_id
    rv_edit_missing = authenticated_client.post(
        "/edit_entry", data={}, follow_redirects=True
    )
    assert b"Configuration ID is required" in rv_edit_missing.data

    # Edit entry without current_tab resolves tab from DB class_id
    rv_edit_auto = authenticated_client.post(
        "/edit_entry",
        data={
            "config_id": str(proj_id),
            "name_en": "Sub Project Alpha Updated",
            "name_de": "",
            "acronym": "SPA2",
        },
        follow_redirects=True,
    )
    assert b"updated successfully" in rv_edit_auto.data

    # Edit person with single non-suffixed translatable key
    rv_edit_person = authenticated_client.post(
        "/edit_entry",
        data={
            "config_id": str(person_id),
            "current_tab": "nav-persons",
            "name": "Ada Byron",
            "description": "<p>Updated bio</p>",
        },
        follow_redirects=True,
    )
    assert b"updated successfully" in rv_edit_person.data

    # Edit with invalid URL
    rv_edit_bad_url = authenticated_client.post(
        "/edit_entry",
        data={
            "config_id": str(proj_id),
            "current_tab": "nav-projects",
            "website": "ftp://example.org",
        },
        follow_redirects=True,
    )
    assert b"http:// or https://" in rv_edit_bad_url.data

    # Links CRUD and sort validation
    rv_bad_link = authenticated_client.post(
        "/admin/add_link/",
        data={"domain": str(main_id), "tab": "nav-main-project"},
        follow_redirects=True,
    )
    assert b"Failed to add link" in rv_bad_link.data

    props = _fetch_all(app_instance, "SELECT id FROM tng.properties LIMIT 1")
    prop_id = props[0]["id"]
    rv_add_link = authenticated_client.post(
        "/admin/add_link/",
        data={
            "domain": str(main_id),
            "range": str(proj_id),
            "property": str(prop_id),
            "role": "0",
            "tab": "nav-main-project",
            "entry": f"nav-main-project{main_id}",
        },
        follow_redirects=True,
    )
    assert b"Link added successfully" in rv_add_link.data
    links = _fetch_all(app_instance, "SELECT id FROM tng.links")
    assert len(links) == 1
    link_id = links[0]["id"]

    # Sort links validation errors & success
    assert authenticated_client.post("/sortlinks", json={}).status_code == 400
    assert (
        authenticated_client.post(
            "/sortlinks", json={"table": "entities", "criteria": []}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/sortlinks", json={"table": "links", "criteria": "bad"}
        ).status_code
        == 400
    )
    assert (
        authenticated_client.post(
            "/sortlinks",
            json={"table": "links", "criteria": [{"id": "bad"}]},
        ).status_code
        == 400
    )
    rv_sort_ok = authenticated_client.post(
        "/sortlinks",
        json={"table": "links", "criteria": [{"id": link_id, "order": 3}]},
    )
    assert rv_sort_ok.status_code == 200

    # Delete link
    rv_del_link = authenticated_client.post(
        f"/admin/delete_link/{link_id}/nav-main-project/nav-main-project{main_id}",
        follow_redirects=True,
    )
    assert b"Link deleted successfully" in rv_del_link.data

    # Delete main project blocked, sub-project allowed
    rv_del_main = authenticated_client.post(
        f"/admin/delete_entry/{main_id}/nav-main-project",
        follow_redirects=True,
    )
    assert b"Main Project cannot be deleted" in rv_del_main.data

    rv_del_proj = authenticated_client.post(
        f"/admin/delete_entry/{proj_id}/nav-projects",
        follow_redirects=True,
    )
    assert b"Entry deleted successfully!" in rv_del_proj.data


def test_publications_admin_and_public_filtering(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_tng_data: None,
    restore_system_settings: None,
) -> None:
    _execute_sql(app_instance, "DELETE FROM tng.publication_entities")
    _execute_sql(app_instance, "DELETE FROM tng.publications")

    # Create a project to link against
    authenticated_client.post(
        "/admin/add_entry",
        data={
            "category": "projects",
            "name_en": "Pub Linked Project",
            "acronym": "PLP",
        },
    )
    proj_id = _fetch_all(
        app_instance,
        "SELECT id FROM tng.entities WHERE acronym = 'PLP'",
    )[0]["id"]

    # Reject invalid URL
    rv_bad_url = authenticated_client.post(
        "/admin/add_publication",
        data={
            "title": "Bad URL",
            "authors": "A",
            "url": "javascript:alert(1)",
        },
        follow_redirects=True,
    )
    assert b"http:// or https://" in rv_bad_url.data

    # Add valid publication
    rv_add = authenticated_client.post(
        "/admin/add_publication",
        data={
            "title": "Archaeology of Integration Testing",
            "authors": "Jane Doe, John Smith",
            "year": "2024",
            "publication_type": "Article",
            "doi": "10.1234/test-pub",
            "url": "https://example.org/paper",
            "projects": [str(proj_id)],
        },
        follow_redirects=True,
    )
    assert b"Publication added successfully." in rv_add.data

    pubs = _fetch_all(app_instance, "SELECT id, title FROM tng.publications")
    assert len(pubs) == 1
    pub_id = pubs[0]["id"]

    # Verify DB helper get_publication_by_id & linked entities
    with app_instance.app_context():
        conn = connect(app_instance.config["DATABASE_NAME"])
        try:
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            loaded = get_publication_by_id(pub_id)
            assert loaded is not None
            assert loaded["title"] == "Archaeology of Integration Testing"
            assert [e["id"] for e in loaded["entities"]] == [proj_id]
        finally:
            conn.close()

    # Public /publications page with filters
    rv_all = authenticated_client.get("/publications")
    assert rv_all.status_code == 200
    assert b"Archaeology of Integration Testing" in rv_all.data

    rv_match = authenticated_client.get(
        f"/publications?project={proj_id}&type=Article&year=2024&q=doe"
    )
    assert b"Archaeology of Integration Testing" in rv_match.data

    rv_miss_proj = authenticated_client.get("/publications?project=999999")
    assert b"Archaeology of Integration Testing" not in rv_miss_proj.data
    rv_miss_type = authenticated_client.get("/publications?type=Book")
    assert b"Archaeology of Integration Testing" not in rv_miss_type.data
    rv_miss_year = authenticated_client.get("/publications?year=1999")
    assert b"Archaeology of Integration Testing" not in rv_miss_year.data
    rv_miss_q = authenticated_client.get("/publications?q=nomatchxyz")
    assert b"Archaeology of Integration Testing" not in rv_miss_q.data

    # Edit validation errors
    rv_no_id = authenticated_client.post(
        "/admin/edit_publication", data={}, follow_redirects=True
    )
    assert b"No publication ID provided." in rv_no_id.data

    rv_bad_id = authenticated_client.post(
        "/admin/edit_publication",
        data={"id": "xyz", "title": "x"},
        follow_redirects=True,
    )
    assert b"Invalid publication input." in rv_bad_id.data

    rv_edit = authenticated_client.post(
        "/admin/edit_publication",
        data={
            "id": str(pub_id),
            "title": "Updated Paper Title",
            "authors": "Jane Doe",
            "year": "2025",
            "publication_type": "Book",
            "doi": "10.1234/test-pub-2",
            "url": "https://example.org/paper2",
            "projects": [],
        },
        follow_redirects=True,
    )
    assert b"Publication updated successfully." in rv_edit.data

    # Update publication types
    rv_types = authenticated_client.post(
        "/admin/update_publication_types",
        data={"publication_types": "Article, Monograph, Thesis"},
        follow_redirects=True,
    )
    assert b"Publication types updated successfully." in rv_types.data
    assert _load_settings(app_instance).publication_types == [
        "Article",
        "Monograph",
        "Thesis",
    ]

    # Import DOI with empty/invalid value returns 400
    rv_doi = authenticated_client.post("/admin/import_doi", data={"doi": ""})
    assert rv_doi.status_code == 400

    # Delete publication
    rv_del = authenticated_client.post(
        f"/admin/delete_publication/{pub_id}", follow_redirects=True
    )
    assert b"Publication deleted successfully." in rv_del.data
    assert _fetch_all(app_instance, "SELECT id FROM tng.publications") == []


def test_data_predefined_filters_and_divisions_and_identifiers(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    restore_tng_data: None,
    restore_system_settings: None,
) -> None:
    _execute_sql(app_instance, "DELETE FROM tng.predefined_filters")

    # Predefined filter validation errors
    rv_no_label = authenticated_client.post(
        "/admin/predefined_filters/add",
        data={"type_ids": "1,2"},
        follow_redirects=True,
    )
    assert b"A label is required" in rv_no_label.data

    rv_bad_types = authenticated_client.post(
        "/admin/predefined_filters/add",
        data={"label_en": "Filter", "type_ids": "abc"},
        follow_redirects=True,
    )
    assert b"Type IDs must be comma-separated integers." in rv_bad_types.data

    rv_bad_cs = authenticated_client.post(
        "/admin/predefined_filters/add",
        data={"label_en": "Filter", "case_study_ids": ["abc"]},
        follow_redirects=True,
    )
    assert b"Case study IDs must be integers." in rv_bad_cs.data

    rv_bad_date = authenticated_client.post(
        "/admin/predefined_filters/add",
        data={"label_en": "Filter", "begin_from": "2020/01/01"},
        follow_redirects=True,
    )
    assert b"YYYY-MM-DD" in rv_bad_date.data

    # Add two predefined filters
    for label, icon_type, icon_val in [
        ("Early Sites", "css", "bi bi-geo"),
        ("Late Graves", "img", "grave.svg"),
    ]:
        rv_add = authenticated_client.post(
            "/admin/predefined_filters/add",
            data={
                "label_en": label,
                "description_en": f"{label} desc",
                "type_ids": "10, 20",
                "case_study_ids": ["1"],
                "include_subtypes": "on",
                "classes": ["place"],
                "tabs": ["map", "list"],
                "begin_from": "0500-01-01",
                "icon_type": icon_type,
                "icon_value": icon_val,
            },
            follow_redirects=True,
        )
        assert b"Predefined filter added successfully." in rv_add.data

    filters = _fetch_all(
        app_instance,
        "SELECT id, sortorder FROM tng.predefined_filters ORDER BY sortorder",
    )
    assert len(filters) == 2
    fid1, fid2 = filters[0]["id"], filters[1]["id"]

    # Edit filter (and verify invalid input path)
    rv_edit_bad = authenticated_client.post(
        f"/admin/predefined_filters/{fid1}/edit",
        data={"label_en": ""},
        follow_redirects=True,
    )
    assert b"A label is required" in rv_edit_bad.data

    rv_edit = authenticated_client.post(
        f"/admin/predefined_filters/{fid1}/edit",
        data={
            "label_en": "Early Sites Updated",
            "type_ids": "10",
            "tabs": ["map"],
        },
        follow_redirects=True,
    )
    assert b"Predefined filter updated successfully." in rv_edit.data

    # Reorder filters + error cases
    assert (
        authenticated_client.post(
            "/admin/predefined_filters/order",
            json={"criteria": "not-a-list"},
        ).status_code
        == 400
    )
    rv_order = authenticated_client.post(
        "/admin/predefined_filters/order",
        json={
            "criteria": [
                {"id": fid2, "order": 1},
                {"id": fid1, "order": 2},
            ]
        },
    )
    assert rv_order.status_code == 200
    reordered = _fetch_all(
        app_instance,
        "SELECT id FROM tng.predefined_filters ORDER BY sortorder",
    )
    assert [r["id"] for r in reordered] == [fid2, fid1]

    # Delete filters
    rv_del = authenticated_client.post(
        f"/admin/predefined_filters/{fid1}/delete", follow_redirects=True
    )
    assert b"Predefined filter deleted successfully." in rv_del.data

    # Type divisions valid update
    rv_div = authenticated_client.post(
        "/admin/update_type_divisions",
        data={
            "label_1": "Graves",
            "ids_1": "101, 102",
            "icon_type_1": "css",
            "icon_value_1": "bi bi-star",
            "label_2": "",
        },
        follow_redirects=True,
    )
    assert b"Type divisions updated successfully." in rv_div.data
    assert _load_settings(app_instance).type_divisions["Graves"]["ids"] == [
        101,
        102,
    ]

    # Vocabulary settings valid and invalid
    rv_vocab_bad = authenticated_client.post(
        "/admin/update_vocabulary_settings",
        data={"include_ids": "1, 2", "exclude_ids": "2"},
        follow_redirects=True,
    )
    assert b"only one filter list" in rv_vocab_bad.data

    rv_vocab_ok = authenticated_client.post(
        "/admin/update_vocabulary_settings",
        data={"title": "Project Vocab", "include_ids": "1, 2"},
        follow_redirects=True,
    )
    assert b"Vocabulary settings updated successfully." in rv_vocab_ok.data
    assert _load_settings(app_instance).vocabulary_title == "Project Vocab"

    # External identifiers update (seed one active and one missing)
    conn = _db_conn(app_instance)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO tng.system_settings (key, value) "
                "VALUES ('external_identifiers', %s::jsonb) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (
                    json.dumps(
                        {
                            "10": {
                                "name": "GeoNames",
                                "resolver_url": "https://geonames.org/",
                                "website_url": "https://geonames.org",
                                "is_missing": False,
                            },
                            "20": {
                                "name": "OldSys",
                                "resolver_url": "",
                                "website_url": "",
                                "is_missing": True,
                            },
                        }
                    ),
                ),
            )
    finally:
        conn.close()
    invalidate_config_cache()

    rv_ext = authenticated_client.post(
        "/admin/update_external_identifiers",
        data={
            "description_10": "Geographic database",
            "disabled_10": "on",
            "icon_type_10": "css",
            "icon_value_10": "bi bi-globe",
        },
        follow_redirects=True,
    )
    assert b"External identifiers updated successfully." in rv_ext.data
    saved_ext = _load_settings(app_instance).external_identifiers
    assert "10" in saved_ext
    assert saved_ext["10"]["disabled"] is True
    assert "20" not in saved_ext


def test_media_upload_rename_license_favicon_and_delete(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    isolated_uploads: Path,
    restore_tng_data: None,
    restore_system_settings: None,
) -> None:
    png_bytes = _make_png_bytes()

    # Invalid file type
    rv_bad_type = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file_type": "invalid",
            "file": (io.BytesIO(png_bytes), "x.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Invalid file type." in rv_bad_type.data

    # Invalid extension
    rv_bad_ext = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file_type": "logo",
            "file": (io.BytesIO(b"hello"), "bad.exe"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Invalid file extension." in rv_bad_ext.data

    # Unsafe SVG rejected
    rv_bad_svg = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file_type": "logo",
            "file": (
                io.BytesIO(b"<svg><script>alert(1)</script></svg>"),
                "evil.svg",
            ),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Unsafe SVG content detected." in rv_bad_svg.data

    # Valid upload
    rv_up = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file_type": "logo",
            "file": (io.BytesIO(png_bytes), "int_logo.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"uploaded successfully" in rv_up.data
    assert (isolated_uploads / "logos" / "int_logo.png").exists()

    # Duplicate upload rejected
    rv_dup = authenticated_client.post(
        "/admin/upload_file",
        data={
            "file_type": "logo",
            "file": (io.BytesIO(png_bytes), "int_logo.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"already exists" in rv_dup.data

    # Rename validation errors
    rv_ren_ext = authenticated_client.post(
        "/admin/rename_file",
        data={
            "file_type": "logo",
            "old_name": "int_logo.png",
            "new_name": "int_logo.jpg",
        },
        follow_redirects=True,
    )
    assert b"Cannot change file extension" in rv_ren_ext.data

    rv_ren_missing = authenticated_client.post(
        "/admin/rename_file",
        data={
            "file_type": "logo",
            "old_name": "ghost.png",
            "new_name": "ghost2.png",
        },
        follow_redirects=True,
    )
    assert b"Original file not found." in rv_ren_missing.data

    # Valid rename
    rv_ren = authenticated_client.post(
        "/admin/rename_file",
        data={
            "file_type": "logo",
            "old_name": "int_logo.png",
            "new_name": "int_logo_renamed.png",
        },
        follow_redirects=True,
    )
    assert b"renamed from" in rv_ren.data
    assert (isolated_uploads / "logos" / "int_logo_renamed.png").exists()

    # Set main logo and favicon
    rv_no_logo = authenticated_client.post(
        "/admin/set_main_logo", data={}, follow_redirects=True
    )
    assert b"No filename specified." in rv_no_logo.data

    rv_main_logo = authenticated_client.post(
        "/admin/set_main_logo",
        data={"filename": "int_logo_renamed.png"},
        follow_redirects=True,
    )
    assert b"Main logo updated successfully." in rv_main_logo.data
    assert _load_settings(app_instance).nav_logo == "int_logo_renamed.png"

    rv_no_fav = authenticated_client.post(
        "/admin/set_favicon", data={}, follow_redirects=True
    )
    assert b"No filename specified." in rv_no_fav.data

    rv_fav = authenticated_client.post(
        "/admin/set_favicon",
        data={"filename": "int_logo_renamed.png"},
        follow_redirects=True,
    )
    assert b"Favicon updated successfully." in rv_fav.data
    assert (isolated_uploads / "favicon.ico").exists()

    # Add license, assign to file, clear assignment, delete license
    rv_add_lic = authenticated_client.post(
        "/admin/add_license",
        data={
            "spdx_id": "CC-BY-TEST-INT",
            "uri": "https://creativecommons.org/licenses/by/4.0/",
            "label": "CC BY Integration",
            "category": "LICENSE",
        },
        follow_redirects=True,
    )
    assert b"License added successfully." in rv_add_lic.data
    lic_id = _fetch_all(
        app_instance,
        "SELECT id FROM tng.licenses WHERE spdx_id = 'CC-BY-TEST-INT'",
    )[0]["id"]

    rv_assign_lic = authenticated_client.post(
        "/admin/update_file_license",
        data={
            "file_type": "logo",
            "filename": "int_logo_renamed.png",
            "license_id": str(lic_id),
            "attribution": "Test Author",
        },
        follow_redirects=True,
    )
    assert b"license updated successfully." in rv_assign_lic.data

    # Clear license via DB helper (exercises delete branch + None file_type)
    with app_instance.app_context():
        conn = connect(app_instance.config["DATABASE_NAME"])
        try:
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            update_file_license("int_logo_renamed.png", None, "", None)
            conn.commit()
        finally:
            conn.close()

    rv_del_lic = authenticated_client.post(
        f"/admin/delete_license/{lic_id}", follow_redirects=True
    )
    assert b"License deleted successfully." in rv_del_lic.data

    # Delete uploaded file
    rv_del_file = authenticated_client.post(
        "/admin/delete_file",
        data={"file_type": "logo", "filename": "int_logo_renamed.png"},
        follow_redirects=True,
    )
    assert b"deleted successfully." in rv_del_file.data
    assert not (isolated_uploads / "logos" / "int_logo_renamed.png").exists()

    # Deactivate non-existing upload (default static file branch)
    rv_deact = authenticated_client.post(
        "/admin/delete_file",
        data={"file_type": "logo", "filename": "default_missing.png"},
        follow_redirects=True,
    )
    assert b"deactivated." in rv_deact.data
