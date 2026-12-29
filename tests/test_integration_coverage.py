import json
import time
from typing import Any
from unittest.mock import MagicMock, patch

import psycopg2.extras
import pytest
import requests
from flask import Flask, g
from flask.testing import FlaskClient
from flask_caching.backends.filesystemcache import FileSystemCache

from histarchexplorer import cache, connect
from histarchexplorer.api.presentation_view import (
    EntityTypeModel,
    File,
    PresentationView,
    Reference,
    Relation,
)
from histarchexplorer.database.entities import (
    get_case_study_ids,
    get_class_counts,
    get_entities_list,
    get_geometries,
)
from histarchexplorer.models.search import SearchService
from histarchexplorer.models.settings import Settings
from histarchexplorer.models.user import User
from histarchexplorer.services import config_cache
from histarchexplorer.services.entity_cache import (
    _compact_seen_registry,
    _seen_path,
    ensure_entity_fresh,
    list_entity_ids,
)
from histarchexplorer.utils.doi import fetch_doi_metadata
from histarchexplorer.utils.view_util import (
    flatten_case_studies,
    generate_bibtex,
    generate_ris,
    get_cite_button,
    get_license_info,
    get_publication_citation,
    get_refresh_button,
    get_view_class_count,
)
from histarchexplorer.views import entity as entity_views
from histarchexplorer.views.admin.data import _sync_external_identifiers
from histarchexplorer.views.login import (
    _RATE_LIMIT_STORE,
    _get_login_failures,
    _increment_login_failures,
    _is_safe_next_url,
    reset_login_failures,
)


def _sample_presentation_view(
    *,
    entity_id: int = 100,
    system_class: str = "artifact",
    with_geom: bool = True,
    with_ref: bool = True,
) -> PresentationView:
    geom = (
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [16.0, 48.0]},
                    "properties": {"title": "Main point"},
                }
            ],
        }
        if with_geom
        else None
    )
    place_rel = Relation(
        id=1,
        system_class="place",
        name="Parent Place",
        relation_types=[],
        geometries=[],
        geometry_json=geom,
    )
    feature_rel = Relation(
        id=2,
        system_class="feature",
        name="Parent Feature",
        relation_types=[{"relationTo": 3, "property": "crm:P46"}],
        geometries=[],
        geometry_json=geom,
    )
    strat_rel = Relation(
        id=3,
        system_class="stratigraphic_unit",
        name="Parent Strat",
        relation_types=[{"relationTo": entity_id, "property": "crm:P46"}],
    )
    refs = (
        [
            Reference(
                id="50",
                system_class="bibliography",
                title="Main Ref",
                citation="Doe 2024",
                pages="12-15##main",
            )
        ]
        if with_ref
        else []
    )
    return PresentationView(
        id=entity_id,
        system_class=system_class,
        view_class="items",
        title="Test Artifact",
        description={"en": "Description"},
        aliases=[],
        start=None,
        end=None,
        geometries=[],
        geometry_json=geom,
        types=[
            EntityTypeModel(
                id=999,
                title="Case Study X",
                descriptions=None,
                is_standard=False,
                type_hierarchy=[],
                value=None,
                unit=None,
                division={"label": "case_study"},
            )
        ],
        references=refs,
        files=[
            File(
                id=77,
                title="img.jpg",
                render_type="image",
                public=True,
                license="CC BY",
                url="https://example.org/img.jpg",
                iiif_base_path="https://example.org/iiif/img",
                main_image=True,
                from_super_entity=False,
            )
        ],
        relations={
            "place": [place_rel],
            "feature": [feature_rel],
            "stratigraphic_unit": [strat_rel],
        },
    )


def test_user_db_and_model_read_only_integration(
    app_instance: Flask,
) -> None:
    """Query the real OpenAtlas database read-only for missing users."""
    with app_instance.app_context():
        assert User.get_by_id(-999999) is None
        assert User.get_by_username("nonexistent_integration_user_xyz") is None


def test_openatlas_entities_db_read_only_integration(
    app_instance: Flask,
) -> None:
    """Exercise read-only SQL helpers against the OpenAtlas database."""
    with app_instance.app_context():
        counts = get_class_counts("WHERE 1=0", ())
        assert counts == []
        items = get_entities_list("WHERE 1=0", ())
        assert items is None or items == []
        geoms = get_geometries("WHERE 1=0", ())
        assert isinstance(geoms, dict)
        assert geoms["type"] == "FeatureCollection"
        ids = get_case_study_ids(-999999)
        assert ids is None or ids == []


def test_login_rate_limiter_memory_fallback_and_edge_cases(
    client: FlaskClient,
    app_instance: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise in-memory rate limiter, expiry, and login edge cases."""
    monkeypatch.setitem(app_instance.config, "CACHE_TYPE", "FileSystemCache")
    key = "login_failures:127.0.0.1:mem_fallback_user"
    try:
        reset_login_failures("mem_fallback_user", "127.0.0.1")
        assert _get_login_failures(key) == 0
        assert _increment_login_failures(key, 60) == 1
        assert _increment_login_failures(key, 60) == 2
        assert _get_login_failures(key) == 2

        # Expired entry clears automatically
        _RATE_LIMIT_STORE[key] = (5, time.monotonic() - 10)
        assert _get_login_failures(key) == 0

        # Invalid next URL with scheme/netloc
        assert _is_safe_next_url("/admin/") is True
        assert _is_safe_next_url("http://evil.com/x") is False
        assert _is_safe_next_url("/foo\\bar") is False
    finally:
        reset_login_failures("mem_fallback_user", "127.0.0.1")

    # Authenticated user visiting /login redirects to /admin/
    from tests.conftest import client_for_role

    with client_for_role("admin") as auth_client:
        rv = auth_client.get("/login", follow_redirects=False)
        assert rv.status_code == 302
        assert "/admin" in rv.location

    # Invalid stored bcrypt hash returns uniform failure (ValueError branch)
    bad_user = User(
        {
            "id": 99,
            "active": 1,
            "username": "badhash",
            "password": "not-a-bcrypt-hash",
            "group_name": "admin",
            "real_name": "Bad Hash",
        }
    )
    with patch(
        "histarchexplorer.models.user.User.get_by_username",
        return_value=bad_user,
    ):
        rv_bad = client.post(
            "/login", data={"username": "badhash", "password": "pw"}
        )
        assert rv_bad.status_code == 200
        assert b"Invalid username or password." in rv_bad.data
    reset_login_failures("badhash", "127.0.0.1")


def test_config_cache_filesystem_integration_and_fallbacks(
    app_instance: Flask,
    monkeypatch: pytest.MonkeyPatch,
    isolated_cache: FileSystemCache,
) -> None:
    """Exercise config_cache with real FileSystemCache and failure paths."""
    # Outside app context defaults
    assert config_cache._get_cache_backend() is None
    assert config_cache._config_ttl() == config_cache.DEFAULT_CONFIG_TTL
    assert config_cache._browse_ttl() == config_cache.DEFAULT_BROWSE_TTL
    assert config_cache.is_config_cache_enabled() is False
    assert config_cache.is_browse_cache_enabled() is False
    assert config_cache.get_config_cache_version() == 1
    assert config_cache.get_browse_cache_version() == 1
    config_cache.invalidate_config_cache()
    config_cache.invalidate_browse_cache()

    with app_instance.app_context():
        monkeypatch.setitem(app_instance.config, "CONFIG_CACHE_ENABLED", True)
        monkeypatch.setitem(app_instance.config, "BROWSE_CACHE_ENABLED", True)

        calls = 0

        def loader() -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return {"value": [1, 2]}

        first = config_cache.get_cached_settings(loader)
        first["value"].append(3)
        second = config_cache.get_cached_settings(loader)
        assert calls == 1
        assert second["value"] == [1, 2]

        # None sentinel cached for browse entities
        browse_calls = 0

        def none_loader() -> None:
            nonlocal browse_calls
            browse_calls += 1
            return None

        assert (
            config_cache.get_cached_browse_entities(("k", 1), none_loader)
            is None
        )
        assert (
            config_cache.get_cached_browse_entities(("k", 1), none_loader)
            is None
        )
        assert browse_calls == 1

        # Invalidation bumps versions
        v_before = config_cache.get_config_cache_version()
        config_cache.invalidate_config_cache()
        assert config_cache.get_config_cache_version() == v_before + 1

        # Broken backend gracefully falls back to loader
        class BrokenBackend:
            def get(self, _k: str) -> Any:
                raise RuntimeError("boom")

            def set(self, _k: str, _v: Any, timeout: int = 0) -> None:
                raise RuntimeError("boom")

            def delete(self, _k: str) -> None:
                raise RuntimeError("boom")

        monkeypatch.setitem(
            app_instance.extensions["cache"], cache, BrokenBackend()
        )
        assert config_cache.get_config_cache_version() == 1
        assert config_cache.get_browse_cache_version() == 1
        config_cache.invalidate_config_cache()
        assert config_cache.get_cached_settings(lambda: {"ok": True}) == {
            "ok": True
        }
        assert config_cache.get_cached_browse_entities(
            ("k", 2), lambda: [42]
        ) == [42]

        # Missing cache extension dict
        monkeypatch.setattr(app_instance, "extensions", {})
        assert config_cache._get_cache_backend() is None
        assert config_cache.get_cached_settings(lambda: "direct") == "direct"
        assert (
            config_cache.get_cached_browse_entities(("k", 3), lambda: "direct")
            == "direct"
        )


def test_view_util_citations_and_helpers(
    app_instance: Flask,
) -> None:
    """Test citation builders, license fallback, and view utility helpers."""
    assert flatten_case_studies(
        [
            "not-a-dict",  # type: ignore[list-item]
            {"name": "no id"},
            {
                "id": 1,
                "name": "Top",
                "subCaseStudies": [{"id": 2, "name": "Child"}],
            },
        ]
    ) == [{"id": 1, "name": "Top"}, {"id": 2, "name": "- Child"}]

    pub_url_only = {
        "title": "URL Paper",
        "authors": "Alice",
        "year": 2023,
        "url": "https://example.org/u",
    }
    cit = get_publication_citation(pub_url_only)
    assert "https://example.org/u" in cit["apa"]
    assert "https://example.org/u" in cit["bibtex"]
    assert "https://example.org/u" in cit["ris"]

    pub_doi = {
        "title": "DOI Paper",
        "authors": "Bob",
        "year": 2024,
        "doi": "10.1000/xyz",
    }
    cit_doi = get_publication_citation(pub_doi)
    assert "https://doi.org/10.1000/xyz" in cit_doi["bibtex"]
    assert "https://doi.org/10.1000/xyz" in cit_doi["ris"]

    view = _sample_presentation_view(with_ref=True)
    bib = generate_bibtex(
        view,
        "Proj",
        "https://example.org/e/100",
        "2026-01-01",
        view.references[0],
    )
    assert "Doe 2024 12-15" in bib
    ris = generate_ris(
        view,
        "Proj",
        "https://example.org/e/100",
        "2026-01-01",
        view.references[0],
    )
    assert "N1  -" in ris

    with app_instance.test_request_context("/"):
        g.db = connect(app_instance.config["DATABASE_NAME"])
        g.cursor = g.db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        g.settings = Settings(
            shown_classes=["place", "feature"],
            hidden_classes=["feature"],
        )
        g.all_languages = app_instance.config["LANGUAGES"]
        g.available_languages = {"en": "English", "de": "Deutsch"}
        g.preferred_language = "en"
        g.language = "en"
        g.admin_fields = app_instance.config["ADMIN_FIELDS"]
        g.additional_files_for_overview = app_instance.config[
            "ADD_FILES_FOR_OVERVIEW"
        ]
        g.predefined_filters = []
        g.config_entities = []
        g.config_classes = {"main-project": 5}
        g.view_classes = {"places": ("place",), "features": ("feature",)}

        # Unauthenticated refresh button returns None
        assert get_refresh_button(100) is None

        # License fallback works even without project match
        _ = get_license_info([])

        # Cite button with main reference and fallback project list
        cite = get_cite_button(view)
        assert "button_html" in cite
        assert "Doe 2024 12-15" in cite["modal_html"]

        with patch(
            "histarchexplorer.api.api_access.ApiAccess."
            "get_entities_count_by_case_studies",
            return_value={"place": 4, "feature": 2, "hidden_cls": 9},
        ):
            counts = get_view_class_count()
            assert counts == {
                "places": {"count": 4, "subunits": [{"place": 4}]}
            }


def test_entity_view_helpers_and_routes(
    authenticated_client: FlaskClient,
    app_instance: Flask,
) -> None:
    """Exercise hierarchy, map features, subunit adaptors, and API routes."""
    view = _sample_presentation_view(entity_id=100, system_class="artifact")
    hierarchy = entity_views.get_hierarchy(view)
    assert [r.id for r in hierarchy] == [1, 2, 3]

    features = entity_views.get_features_for_map(view, {"root": hierarchy})
    assert len(features) >= 2

    categorized = entity_views.get_categorized_types(view.types)
    assert "case_study" in categorized

    # Subunit edge cases
    assert entity_views._subunit_description("Plain text") is not None
    assert entity_views._subunit_description(123) is None
    assert entity_views._subunit_types("bad") == []
    assert entity_views._subunit_types([{"no_id": True}]) == []
    assert entity_views._subunit_block({"id": "x"}) is None
    assert (
        entity_views._subunit_block(
            {"id": 1, "title": "T", "systemClass": "unsupported_cls"}
        )
        is None
    )
    assert (
        entity_views._subunits_graph_files(
            ["bad", {"name": "no url"}, {"url": "https://x/a.jpg"}]
        )[0]["publicShareable"]
        is True
    )
    card = entity_views._subunits_graph_card(
        {
            "id": 10,
            "openatlasClassName": "feature",
            "properties": "not-a-dict",
        }
    )
    assert card is not None
    assert card["id"] == 10

    # /presentation-view and /entity-data routes
    with patch(
        "histarchexplorer.views.entity.PresentationView.from_api",
        return_value=view,
    ):
        rv_pv = authenticated_client.get("/presentation-view/100")
        assert rv_pv.status_code == 200
        assert rv_pv.get_json()["id"] == 100

        rv_ed = authenticated_client.get("/entity-data/100")
        assert rv_ed.status_code == 200
        assert rv_ed.get_json()["entity"]["id"] == 100

    # cache_related with CACHE_PROTECTION and already_queued
    app_instance.config["CACHE_PROTECTION"] = True
    try:
        rv_skip = authenticated_client.post("/api/cache-related/100")
        assert json.loads(rv_skip.data) == {"status": "skipped"}
    finally:
        app_instance.config["CACHE_PROTECTION"] = False

    with entity_views._CACHE_LOCK:
        entity_views._CACHING_IN_PROGRESS.add(100)
    try:
        rv_queued = authenticated_client.post("/api/cache-related/100")
        assert json.loads(rv_queued.data) == {"status": "already_queued"}
    finally:
        with entity_views._CACHE_LOCK:
            entity_views._CACHING_IN_PROGRESS.discard(100)

    # background_cache_relations executes directly without spawning thread
    with (
        patch(
            "histarchexplorer.views.entity.PresentationView.from_api",
            return_value=view,
        ),
        patch("histarchexplorer.views.entity.time.sleep"),
    ):
        entity_views.background_cache_relations(
            app_instance, 100, {}, "http://127.0.0.1:5000"
        )


def test_search_model_ranking_and_sorting_helpers(
    app_instance: Flask,
) -> None:
    """Verify ranking keys, sort extraction, and date/missing ordering."""
    model = SearchService(app_instance)
    assert model._rank_key("", {"name": "Alpha"}) == (0, "alpha")
    assert model._rank_key("alpha", {"name": "Alpha"}) == (0, "alpha")
    assert model._rank_key("alp", {"name": "Alpha"}) == (1, "alpha")
    assert model._rank_key("ph", {"name": "Alpha"}) == (2, "alpha")
    assert model._rank_key("zzz", {"name": "Alpha"}) == (3, "alpha")

    items = [
        {"id": 1, "name": "Beta", "startDate": {"earliest": "0500-01-01"}},
        {
            "id": 2,
            "name": "Alpha",
            "timespan": {"start": {"earliest": "-0200"}},
        },
        {"id": 3, "name": "Gamma", "startDate": "circa 600"},
        {"id": 4, "name": "Delta"},
    ]
    by_name = model._sort_merged_items(items, "", "name", "asc")
    assert [i["name"] for i in by_name] == ["Alpha", "Beta", "Delta", "Gamma"]

    by_date = model._sort_merged_items(items, "", "start_date", "asc")
    assert [i["id"] for i in by_date] == [2, 1, 3, 4]


def test_doi_metadata_parsing_and_error_paths() -> None:
    """Test Crossref DOI metadata normalization across response variants."""
    assert fetch_doi_metadata("") is None
    assert fetch_doi_metadata("not-a-doi") is None

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {
        "message": {
            "title": ["Sample Study"],
            "author": [
                {"given": "Ada", "family": "Lovelace"},
                {"family": "Anonymous"},
            ],
            "published-online": {"date-parts": [[2025, 3, 1]]},
            "URL": "https://doi.org/10.1234/abc",
        }
    }
    with patch(
        "histarchexplorer.utils.doi.requests.get", return_value=ok_resp
    ):
        result = fetch_doi_metadata("doi:10.1234/abc")
        assert result == {
            "title": "Sample Study",
            "authors": "Lovelace, Ada; Anonymous",
            "year": 2025,
            "doi": "10.1234/abc",
            "url": "https://doi.org/10.1234/abc",
        }

    not_found = MagicMock()
    not_found.status_code = 404
    with patch(
        "histarchexplorer.utils.doi.requests.get", return_value=not_found
    ):
        assert fetch_doi_metadata("10.1234/missing") is None

    with patch(
        "histarchexplorer.utils.doi.requests.get",
        side_effect=requests.RequestException("network down"),
    ):
        assert fetch_doi_metadata("10.1234/error") is None


def test_entity_cache_seen_compaction_and_list_ids(
    app_instance: Flask,
) -> None:
    """Cover seen-registry compaction and entity ID listing."""
    with app_instance.app_context():
        seen = _seen_path()
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text("10\n20\n10\n30\nbad\n", encoding="utf-8")
        _compact_seen_registry([10])
        assert seen.read_text(encoding="utf-8") == "20\n30\n"

        # ensure_entity_fresh removes stale timestamped entry
        ensure_entity_fresh(99999)

        api_resp = MagicMock()
        api_resp.raise_for_status.return_value = None
        api_resp.json.return_value = {
            "results": [
                {"features": [{"@id": "https://api.example/entity/42"}]},
                {"features": [{"@id": "https://api.example/entity/7"}]},
            ]
        }
        with (
            app_instance.test_request_context("/"),
            patch(
                "histarchexplorer.services.entity_cache.requests.get",
                return_value=api_resp,
            ),
        ):
            g.api_headers = {}
            assert list_entity_ids([1]) == [7, 42]


def test_sync_external_identifiers_with_real_openatlas_db(
    app_instance: Flask,
    restore_system_settings: None,
) -> None:
    """Sync reference systems against real OpenAtlas web.reference_system."""
    conn = connect(app_instance.config["DATABASE_NAME"])
    try:
        with app_instance.test_request_context("/"):
            g.db = conn
            g.cursor = conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            )
            g.settings = Settings(
                external_identifiers={
                    "1": {
                        "name": "Existing",
                        "resolver_url": "",
                        "website_url": "",
                        "description": "kept",
                        "disabled": False,
                        "icon_type": "",
                        "icon_value": "",
                        "is_missing": False,
                    },
                    "999999": {
                        "name": "Stale",
                        "resolver_url": "",
                        "website_url": "",
                        "description": "",
                        "disabled": False,
                        "icon_type": "",
                        "icon_value": "",
                        "is_missing": False,
                    },
                }
            )
            with patch(
                "histarchexplorer.api.api_access.ApiAccess.get_table_rows",
                return_value={
                    "results": [
                        ['<input value="1">', "Updated Name", "Desc"],
                        ['<input value="2">', "New Sys", "Desc"],
                    ]
                },
            ):
                _sync_external_identifiers()
            assert (
                g.settings.external_identifiers["1"]["name"] == "Updated Name"
            )
            assert g.settings.external_identifiers["2"]["name"] == "New Sys"
            assert (
                g.settings.external_identifiers["999999"]["is_missing"] is True
            )
            # Verify persistence in tng_test
            g.cursor.execute(
                "SELECT value FROM tng.system_settings "
                "WHERE key = 'external_identifiers'"
            )
            row = g.cursor.fetchone()
            assert row is not None
            assert "2" in json.loads(json.dumps(row["value"]))
    finally:
        conn.close()
