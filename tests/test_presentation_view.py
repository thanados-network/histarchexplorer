import json
from typing import Any
from unittest.mock import patch

import pytest
import requests
from flask import Flask, g

from histarchexplorer.api.presentation_view import (
    ExternalReferenceModel,
    PresentationView,
    Reference,
)


@pytest.fixture()
def mock_g_divisions(app_instance: Flask):
    with app_instance.test_request_context():
        g.type_divisions = {
            "Grave": {
                "ids": [1],
                "icon_type": "icon",
                "icon_value": "grave.png",
            },
            "Building": {
                "ids": [2],
                "icon_type": "bootstrap",
                "icon_value": "bi-house",
            },
        }
        yield


def test_to_json() -> None:
    pv = PresentationView(
        id=1,
        system_class="Site",
        view_class="site",
        title="Test Site",
        description={"en": "Test"},
        aliases=["Test"],
        start="2023",
        end="2024",
    )
    data = json.loads(pv.to_json())
    assert data["id"] == 1
    assert data["systemClass"] == "Site"
    assert data["title"] == "Test Site"


def test_parse_geometries() -> None:
    geom_data = {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [10, 20]},
        "properties": {
            "locationId": 1,
            "entityId": 2,
            "title": "T",
            "description": "D",
            "shapeType": "S",
        },
    }
    res = PresentationView.parse_geometries(geom_data, "Site")
    assert len(res) == 1
    assert res[0].geometry.type == "Point"

    collection = {"type": "FeatureCollection", "features": [geom_data]}
    assert len(PresentationView.parse_geometries(collection, "Site")) == 1
    assert PresentationView.parse_geometries(None, "Site") == []
    assert PresentationView.parse_geometries({}, "Site") == []


def test_parse_time_range() -> None:
    when = {
        "start": {"earliest": "2023", "latest": "2023"},
        "end": {"earliest": "2024", "latest": "2024"},
    }
    res = PresentationView.parse_time_range(when)
    assert res is not None
    assert res.start is not None and res.start.earliest == "2023"
    assert res.end is not None and res.end.earliest == "2024"
    none_input: Any = None
    assert PresentationView.parse_time_range(none_input) is None


def test_parse_types(mock_g_divisions: None) -> None:
    types_data = [
        {
            "id": 1,
            "title": "Grave",
            "isStandard": True,
            "typeHierarchy": [
                {
                    "identifier": "types/1",
                    "label": "Grave",
                    "descriptions": "D",
                }
            ],
        }
    ]
    res = PresentationView.parse_types(types_data)
    assert len(res) == 1
    assert res[0].id == 1
    assert res[0].division is not None
    assert res[0].division["label"] == "Grave"


def test_parse_relations() -> None:
    raw_relations = {
        "Site": [
            {
                "id": 1,
                "title": "Related",
                "systemClass": "Site",
                "relationTypes": ["child"],
                "description": "Desc",
                "standardType": {"id": 1, "title": "Type"},
            }
        ]
    }
    res = PresentationView.parse_relations(raw_relations)
    assert len(res["Site"]) == 1
    assert res["Site"][0].id == 1
    assert PresentationView.parse_relations({}) == {}


def test_parse_file_image_and_missing_iiif_manifest(
    app_instance: Flask,
) -> None:
    with app_instance.test_request_context():
        files = PresentationView.parse_file(
            [
                {
                    "id": 1,
                    "title": "file.jpg",
                    "mimetype": "image/jpeg",
                    "license": "CC-BY",
                    "publicShareable": True,
                },
                {
                    "id": 10,
                    "title": "No IIIF",
                    "publicShareable": True,
                    "license": "CC-BY",
                    "url": "https://example.org/file.pdf",
                    "mimetype": "application/pdf",
                },
            ]
        )
        assert len(files) == 2
        assert files[0].title == "file.jpg"
        assert files[0].render_type == "image"
        assert files[1].id == 10
        assert files[1].iiif_manifest is None


def test_merge_references_combines_pages() -> None:
    ref_data = [
        {"id": 1, "reference": "Ref 1", "pages": "10"},
        {"id": 1, "reference": "Ref 1", "pages": "20"},
        {"id": 2, "reference": "Ref 2", "pages": "5"},
    ]
    res = PresentationView.merge_references(ref_data)
    assert len(res) == 2
    merged_one = next(item for item in res if item["id"] == 1)
    assert "10" in str(merged_one["pages"])
    assert "20" in str(merged_one["pages"])


def test_external_reference_and_reference_from_dict() -> None:
    er = ExternalReferenceModel.from_dict(
        {
            "id": "1",
            "type": "T",
            "identifier": "I",
            "referenceSystem": "S",
            "resolverURL": "R",
            "referenceURL": "U",
        }
    )
    assert (er.id, er.identifier, er.reference_system) == ("1", "I", "S")

    ref = Reference.from_dict(
        {
            "id": "1",
            "title": "T",
            "systemClass": "C",
            "type": "Y",
            "typeId": 2,
            "citation": "Ci",
            "pages": "P",
        }
    )
    assert (ref.id, ref.title, ref.citation, ref.pages) == (
        "1",
        "T",
        "Ci",
        "P",
    )


def test_from_api_propagates_errors(app_instance: Flask) -> None:
    with app_instance.test_request_context():
        g.api_headers = {}
        with patch("requests.get") as mock_get:
            mock_get.side_effect = requests.exceptions.HTTPError("404")
            with pytest.raises(requests.exceptions.HTTPError):
                PresentationView.from_api(1)

            mock_get.side_effect = None
            mock_get.return_value.json.side_effect = ValueError("JSON error")
            with pytest.raises(ValueError):
                PresentationView.from_api(1)
