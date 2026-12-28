from collections.abc import Generator
from typing import Any
from unittest.mock import patch

import pytest
import requests
from flask import Flask
from flask.testing import FlaskClient

from histarchexplorer.api.presentation_view import (
    EntityTypeModel,
    PresentationView,
    Relation,
)
from histarchexplorer.models.settings import Settings
from histarchexplorer.views import entity as entity_view_mod


def _part_of(parent_id: int) -> list[dict[str, Any]]:
    return [{"relationTo": parent_id, "property": "crm:P46i_forms_part_of"}]


def _make_pv(
    entity_id: int = 1,
    *,
    system_class: str = "Site",
    view_class: str = "site",
    title: str = "Test Site",
    description: str = "Test",
    types: list[EntityTypeModel] | None = None,
    relations: dict[str, list[Relation]] | None = None,
) -> PresentationView:
    pv = PresentationView(
        id=entity_id,
        system_class=system_class,
        view_class=view_class,
        title=title,
        description={"en": description},
        aliases=[],
        start=None,
        end=None,
    )
    pv.geometries = []
    pv.geometry_json = {}
    pv.types = types or []
    pv.relations = relations or {}
    pv.files = []
    pv.references = []
    return pv


@pytest.fixture()
def open_settings() -> Generator[Settings]:
    settings = Settings(access_restriction=False)
    with patch(
        "histarchexplorer.models.settings.Settings.load_from_db",
        return_value=settings,
    ):
        yield settings


@pytest.mark.parametrize("path", ["/entities", "/entity/1"])
def test_entity_routes_redirect_when_restricted(
    client: FlaskClient, path: str
) -> None:
    restricted = Settings(access_restriction=True)
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=restricted
    ):
        rv = client.get(path, follow_redirects=False)
        assert rv.status_code == 302
        assert "/login" in rv.location


def test_entities_browse_view(
    authenticated_client: FlaskClient, open_settings: Settings
) -> None:
    with patch(
        "histarchexplorer.database.entities.get_entities_list",
        return_value=[
            {"id": 1, "title": "E1", "openatlas_class_name": "site"}
        ],
    ):
        rv = authenticated_client.get("/entities/site")
        assert rv.status_code == 200
        assert b"E1" in rv.data


def test_entity_view_renders_title(
    authenticated_client: FlaskClient, open_settings: Settings
) -> None:
    pv = _make_pv(title="Unique Test Site")
    with patch(
        "histarchexplorer.api.presentation_view.PresentationView.from_api",
        return_value=pv,
    ):
        rv = authenticated_client.get("/entity/1")
        assert rv.status_code == 200
        assert b"Unique Test Site" in rv.data


def test_entity_data_returns_json(authenticated_client: FlaskClient) -> None:
    pv = _make_pv(1, system_class="place", title="Data Site")
    with patch(
        "histarchexplorer.api.presentation_view.PresentationView.from_api",
        return_value=pv,
    ):
        rv = authenticated_client.get("/entity-data/1")
        assert rv.status_code == 200
        payload = rv.get_json()
        assert payload["entity"]["id"] == 1
        assert payload["entity"]["title"] == "Data Site"
        assert payload["spatial"]["type"] == "FeatureCollection"


@pytest.mark.parametrize("tab", ["overview", "map", "media", "subunits"])
def test_entity_view_tabs_render(
    authenticated_client: FlaskClient, open_settings: Settings, tab: str
) -> None:
    pv = _make_pv(
        1,
        system_class="feature",
        view_class="site",
        title="Test Feature",
        relations={
            "place": [
                Relation(
                    id=2,
                    name="P",
                    system_class="place",
                    geometries=[],
                    geometry_json={},
                )
            ]
        },
    )
    with patch(
        "histarchexplorer.api.presentation_view.PresentationView.from_api",
        return_value=pv,
    ):
        rv = authenticated_client.get(f"/entity/1/{tab}")
        assert rv.status_code == 200
        assert b"Test Feature" in rv.data


@pytest.mark.parametrize("tab", ["overview", "map", "media", "subunits"])
def test_get_entity_tab_partials(
    authenticated_client: FlaskClient, open_settings: Settings, tab: str
) -> None:
    feature = _make_pv(
        1, system_class="feature", view_class="feature", title="Test Feature"
    )
    with (
        patch(
            "histarchexplorer.api.presentation_view.PresentationView.from_api",
            return_value=feature,
        ),
        patch(
            "histarchexplorer.views.entity.get_browse_list_entities",
            return_value={"counts": {}},
        ),
    ):
        rv = authenticated_client.get(f"/get_entity/1/{tab}")
        assert rv.status_code == 200


def test_get_entity_feature_tab_renders_grouped_subunits(
    authenticated_client: FlaskClient, open_settings: Settings
) -> None:
    subunits_payload = {
        "id": 100,
        "title": "Test Place",
        "systemClass": "place",
        "features": [
            {
                "id": 1,
                "title": "Test Feature",
                "systemClass": "feature",
                "description": {"en": "Feature description"},
                "types": [
                    {
                        "id": 200,
                        "title": "Grave",
                        "isStandard": True,
                        "typeHierarchy": [],
                    }
                ],
                "subunits": [
                    {
                        "id": 10,
                        "title": "SU 10",
                        "systemClass": "stratigraphic_unit",
                        "description": {"en": "Primary burial cut"},
                        "when": {
                            "start": {"earliest": "-0050-01-01"},
                            "end": {"latest": "0120-12-31"},
                        },
                        "types": [
                            {
                                "id": 101,
                                "title": "Grave fill",
                                "isStandard": False,
                                "typeHierarchy": [],
                            }
                        ],
                        "children": [
                            {
                                "id": 20,
                                "title": "Artifact A",
                                "systemClass": "artifact",
                                "description": {
                                    "en": "Bronze brooch with spiral motif"
                                },
                                "files": [
                                    {
                                        "id": 901,
                                        "title": "img",
                                        "mimetype": "image/jpeg",
                                        "license": "CC",
                                        "publicShareable": True,
                                        "url": "https://example.org/valid.jpg",
                                        "IIIFBasePath": (
                                            "https://iiif.example.org/901"
                                        ),
                                        "fromSuperEntity": False,
                                    },
                                    {
                                        "id": 902,
                                        "title": "inherited",
                                        "mimetype": "image/jpeg",
                                        "license": "CC",
                                        "publicShareable": True,
                                        "url": (
                                            "https://example.org/inherited.jpg"
                                        ),
                                        "IIIFBasePath": (
                                            "https://iiif.example.org/902"
                                        ),
                                        "fromSuperEntity": True,
                                    },
                                ],
                            },
                            {
                                "id": 30,
                                "title": "Remains R",
                                "systemClass": "human_remains",
                                "description": {
                                    "en": "Adult individual, supine position"
                                },
                            },
                        ],
                    },
                    {
                        "id": 11,
                        "title": "SU 11",
                        "systemClass": "stratigraphic_unit",
                        "description": {"en": "Secondary deposit"},
                        "children": [
                            {
                                "id": 21,
                                "title": "Artifact B",
                                "systemClass": "artifact",
                                "description": {"en": "Iron nail fragment"},
                            }
                        ],
                    },
                ],
            }
        ],
    }

    feature_main_type = EntityTypeModel(
        id=200,
        title="Grave",
        descriptions={"en": "A grave"},
        is_standard=True,
        type_hierarchy=[],
        value=None,
        unit=None,
        division=None,
    )
    feature = _make_pv(
        1,
        system_class="feature",
        view_class="feature",
        title="Test Feature",
        description="Feature description",
        types=[feature_main_type],
    )

    with (
        patch(
            "histarchexplorer.api.presentation_view.PresentationView.from_api",
            return_value=feature,
        ),
        patch(
            "histarchexplorer.views.entity.ApiAccess.get_subunits",
            return_value=subunits_payload,
        ),
    ):
        rv = authenticated_client.get("/get_entity/1/feature")
        assert rv.status_code == 200
        body = rv.data.decode("utf-8")

    for expected in (
        "Test Feature",
        "SU 10",
        "SU 11",
        "Artifact A",
        "Artifact B",
        "Remains R",
        "Bronze brooch with spiral motif",
        "Adult individual, supine position",
        "Grave",
        "50 BC",
        "120 AD",
    ):
        assert expected in body
    assert body.index("SU 10") < body.index("Artifact A") < body.index("SU 11")
    assert body.index("Remains R") < body.index("SU 11")
    assert body.index("SU 11") < body.index("Artifact B")
    assert "dummyimage.com" not in body
    assert "iiif.example.org/901" in body
    assert "iiif.example.org/902" not in body


def test_get_map_overlays(authenticated_client: FlaskClient) -> None:
    payload = [
        {"id": 112757, "name": "Plan", "bbox": [[49.0, 14.0], [49.1, 14.1]]}
    ]
    with patch(
        "histarchexplorer.api.api_access.ApiAccess.get_map_overlays",
        return_value=payload,
    ):
        rv = authenticated_client.get("/api/map-overlays")
        assert rv.status_code == 200
        assert rv.get_json() == {"images": payload}

    with patch(
        "histarchexplorer.api.api_access.ApiAccess.get_map_overlays",
        side_effect=requests.RequestException("down"),
    ):
        rv = authenticated_client.get("/api/map-overlays")
        assert rv.status_code == 200
        assert rv.get_json() == {"images": []}


def test_catalogue_tab_with_features(
    authenticated_client: FlaskClient, open_settings: Settings
) -> None:
    subunits_payload = {
        "id": 1,
        "title": "Test Place",
        "systemClass": "place",
        "features": [
            {
                "id": 2,
                "title": "Test Feature",
                "systemClass": "feature",
                "description": {"en": "Feature description"},
                "subunits": [
                    {
                        "id": 10,
                        "title": "SU 10",
                        "systemClass": "stratigraphic_unit",
                        "description": {"en": "Burial cut"},
                        "children": [],
                    }
                ],
            }
        ],
    }
    place = _make_pv(
        1,
        system_class="place",
        view_class="place",
        title="Test Place",
        relations={
            "feature": [
                Relation(
                    id=2,
                    name="Test Feature",
                    system_class="feature",
                    relation_types=_part_of(1),
                )
            ],
            "stratigraphic_unit": [
                Relation(
                    id=10,
                    name="SU 10",
                    system_class="stratigraphic_unit",
                    relation_types=_part_of(2),
                )
            ],
        },
    )
    feature = _make_pv(
        2,
        system_class="feature",
        view_class="feature",
        title="Test Feature",
        relations={
            "stratigraphic_unit": [
                Relation(
                    id=10,
                    name="SU 10",
                    system_class="stratigraphic_unit",
                    relation_types=_part_of(2),
                )
            ]
        },
    )
    views = {1: place, 2: feature}

    with (
        patch(
            "histarchexplorer.api.presentation_view.PresentationView.from_api",
            side_effect=lambda entity_id: views[entity_id],
        ),
        patch(
            "histarchexplorer.views.entity.ApiAccess.get_subunits",
            return_value=subunits_payload,
        ),
    ):
        rv_page = authenticated_client.get("/entity/1")
        assert rv_page.status_code == 200
        assert b"catalogue" in rv_page.data

        rv_tab = authenticated_client.get("/get_entity/1/catalogue")
        assert rv_tab.status_code == 200
        body = rv_tab.data.decode("utf-8")
        assert "Test Feature" in body
        assert "SU 10" in body


def test_catalogue_tab_hidden_and_404_when_no_features(
    authenticated_client: FlaskClient, open_settings: Settings
) -> None:
    place = _make_pv(
        3, system_class="place", view_class="place", title="Test Place"
    )
    with patch(
        "histarchexplorer.api.presentation_view.PresentationView.from_api",
        return_value=place,
    ):
        rv_page = authenticated_client.get("/entity/3")
        assert rv_page.status_code == 200
        assert b"catalogue" not in rv_page.data

        rv_tab = authenticated_client.get("/get_entity/3/catalogue")
        assert rv_tab.status_code == 404


def test_get_entity_subunits_handles_empty_browse_list(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "histarchexplorer.views.entity.get_browse_list_entities",
        return_value=None,
    ):
        rv = authenticated_client.get("/get_entity/999/subunits")
        assert rv.status_code == 200


def test_cache_related_requires_login(client: FlaskClient) -> None:
    assert client.post("/api/cache-related/77").status_code == 302


def test_cache_related_protection_and_deduplication(
    authenticated_client: FlaskClient,
    app_instance: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert authenticated_client.get("/api/cache-related/77").status_code == 405

    monkeypatch.setitem(app_instance.config, "CACHE_PROTECTION", True)
    rv = authenticated_client.post("/api/cache-related/77")
    assert rv.status_code == 200
    assert b"skipped" in rv.data

    monkeypatch.setitem(app_instance.config, "CACHE_PROTECTION", False)
    entity_view_mod._CACHING_IN_PROGRESS.add(88)
    try:
        rv2 = authenticated_client.post("/api/cache-related/88")
        assert rv2.status_code == 200
        assert b"already_queued" in rv2.data
    finally:
        entity_view_mod._CACHING_IN_PROGRESS.discard(88)
