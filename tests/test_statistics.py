from unittest.mock import MagicMock, patch

from flask import Flask, g
from flask.testing import FlaskClient

from histarchexplorer.models.settings import Settings
from histarchexplorer.services.statistics import (
    CLASS_KPI_META,
    build_dynamic_landing_sections,
    get_landing_sites_geojson,
    get_landing_statistics,
)


def test_get_landing_statistics_empty(app_instance: Flask) -> None:
    """Fallback structure when no case study IDs are provided."""
    with app_instance.app_context():
        stats = get_landing_statistics(())
        assert {"chronology", "site_types", "artifact_types", "kpis"} <= set(
            stats
        )
        assert stats["kpis"]["places"] == 0


def test_get_landing_statistics_aggregates_api_and_sql(
    app_instance: Flask,
) -> None:
    """Combine API KPI counts with SQL chronology and type charts."""
    with app_instance.test_request_context("/"):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.side_effect = [
            [{"century": 600, "count": 42}],
            [{"name": "Church", "count": 10}],
            [{"name": "vessel", "count": 15}],
        ]
        g.openatlas_cursor = mock_cursor

        with patch(
            "histarchexplorer.api.api_access.ApiAccess."
            "get_entities_count_by_case_studies",
            return_value={"place": 100, "feature": 250},
        ) as mock_counts:
            stats = get_landing_statistics((123,))

        mock_counts.assert_called_once_with((123,))
        assert stats["chronology"] == [
            {"century": "600 CE", "year": 600, "count": 42}
        ]
        assert len(stats["site_types"]) == 1
        assert len(stats["artifact_types"]) == 1
        assert stats["class_counts"] == {"place": 100, "feature": 250}
        assert stats["kpis"]["places"] == 100
        assert stats["kpis"]["features"] == 250


def test_get_landing_statistics_uses_api_without_openatlas_cursor(
    app_instance: Flask,
) -> None:
    """API KPI counts still work when g.openatlas_cursor is unavailable."""
    with app_instance.test_request_context("/"):
        g.openatlas_cursor = None
        with patch(
            "histarchexplorer.api.api_access.ApiAccess."
            "get_entities_count_by_case_studies",
            return_value={"place": 12, "artifact": 34},
        ):
            stats = get_landing_statistics((123,))

        assert stats["chronology"] == []
        assert stats["site_types"] == []
        assert stats["artifact_types"] == []
        assert stats["class_counts"] == {"place": 12, "artifact": 34}
        assert stats["kpis"]["places"] == 12
        assert stats["kpis"]["artifacts"] == 34


def test_get_landing_sites_geojson_empty(app_instance: Flask) -> None:
    """Empty GeoJSON fallback when no case studies are given."""
    with app_instance.app_context():
        geo = get_landing_sites_geojson(())
        assert geo == {"type": "FeatureCollection", "features": []}


def test_get_landing_sites_geojson_formats_coordinates_and_dating(
    app_instance: Flask,
) -> None:
    """Build GeoJSON features with formatted AD/BC dating spans."""
    with app_instance.test_request_context("/"):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            {
                "id": 48267,
                "name": "Mitterretzbach",
                "lng": 15.98,
                "lat": 48.77,
                "begin": "000000600-01-01",
                "end": "000000749-01-01",
            },
            {
                "id": 2,
                "name": "Reichertshausen",
                "lng": 11.50,
                "lat": 48.46,
                "begin": "000000779-02-20",
                "end": None,
            },
            {
                "id": 3,
                "name": "Prehistoric Site",
                "lng": 16.37,
                "lat": 48.20,
                "begin": "-000000800-01-01",
                "end": "-000000500-12-31",
            },
        ]
        g.openatlas_cursor = mock_cursor

        geo = get_landing_sites_geojson((999,))
        assert geo["type"] == "FeatureCollection"
        assert len(geo["features"]) == 3

        feat0, feat1, feat2 = geo["features"]
        assert feat0["properties"]["name"] == "Mitterretzbach"
        assert feat0["properties"]["dating"] == "600 – 749"
        assert feat0["geometry"]["coordinates"] == [15.98, 48.77]
        assert feat1["properties"]["dating"] == "20.02.779"
        assert feat2["properties"]["dating"] == "800 BC – 500 BC"


def test_landing_sites_geojson_endpoint(
    authenticated_client: FlaskClient,
) -> None:
    """API endpoint /api/landing/sites-geojson returns a FeatureCollection."""
    rv = authenticated_client.get("/api/landing/sites-geojson")
    assert rv.status_code == 200
    data = rv.get_json()
    assert data["type"] == "FeatureCollection"
    assert isinstance(data["features"], list)


def test_build_dynamic_landing_sections_respects_shown_and_predefined_filters(
    app_instance: Flask,
) -> None:
    """Verify dynamic KPI cards and predefined filter thematic cards."""
    with app_instance.test_request_context("/"):
        g.settings = Settings(
            shown_classes=["place", "person", "event", "artifact", "file"],
            hidden_classes=["artifact"],
        )
        g.view_classes = app_instance.config["VIEW_CLASSES"]
        g.language = "en"
        g.predefined_filters = [
            {
                "id": 1,
                "label": "Thanados",
                "description": "Show only Thanados entities.",
                "icon": None,
                "tabs": ["places", "features", "items"],
                "filter_parameters": {"classes": ["place", "artifact"]},
            },
            {
                "id": 2,
                "label": {"en": "Churches before 1300"},
                "description": {"en": "Medieval churches"},
                "icon": {"type": "css", "value": "bi-building"},
                "tabs": ["places"],
                "filter_parameters": {"type_ids": [285]},
            },
        ]

        landing_stats = {
            "class_counts": {
                "place": 12,
                "person": 7,
                "event": 3,
                "artifact": 99,
                "file": 0,
            }
        }
        kpi_cards, thematic_cards = build_dynamic_landing_sections(
            landing_stats, {}
        )

        kpi_classes = [c["class_name"] for c in kpi_cards]
        assert kpi_classes == ["place", "person", "event"]

        assert len(thematic_cards) == 2
        assert thematic_cards[0]["id"] == 1
        assert thematic_cards[0]["title"] == "Thanados"
        assert thematic_cards[0]["target_tab"] == "places"
        assert [b["tab"] for b in thematic_cards[0]["tab_buttons"]] == [
            "places",
            "features",
            "items",
        ]
        assert thematic_cards[0]["icon_type"] == "img"
        assert thematic_cards[0]["icon_value"].endswith("place.png")

        assert thematic_cards[1]["id"] == 2
        assert thematic_cards[1]["title"] == "Churches before 1300"
        assert thematic_cards[1]["icon_type"] == "css"
        assert thematic_cards[1]["icon_value"] == "bi bi-building"


def test_view_classes_all_have_kpi_metadata(app_instance: Flask) -> None:
    for classes in app_instance.config["VIEW_CLASSES"].values():
        for cls in classes:
            assert cls in CLASS_KPI_META
            assert CLASS_KPI_META[cls]["icon"].startswith("bi-")


def test_landing_statistics_and_geojson_do_not_cache_errors(
    app_instance: Flask,
) -> None:
    """Transient DB/API failures must not be negatively cached."""
    with app_instance.test_request_context("/"):
        broken_cursor = MagicMock()
        broken_cursor.execute.side_effect = RuntimeError("db down")
        g.openatlas_cursor = broken_cursor
        with patch(
            "histarchexplorer.api.api_access.ApiAccess."
            "get_entities_count_by_case_studies",
            return_value={"place": 5},
        ):
            first_stats = get_landing_statistics((777,))
            assert first_stats["chronology"] == []

        working_cursor = MagicMock()
        working_cursor.fetchall.side_effect = [
            [{"century": 700, "count": 9}],
            [],
            [],
        ]
        g.openatlas_cursor = working_cursor
        with patch(
            "histarchexplorer.api.api_access.ApiAccess."
            "get_entities_count_by_case_studies",
            return_value={"place": 5},
        ):
            second_stats = get_landing_statistics((777,))
        assert second_stats["chronology"][0]["count"] == 9

        g.openatlas_cursor = broken_cursor
        first_geo = get_landing_sites_geojson((777,))
        assert first_geo["features"] == []

        geo_cursor = MagicMock()
        geo_cursor.fetchall.return_value = [
            {
                "id": 1,
                "name": "Site",
                "lng": 16.0,
                "lat": 48.0,
                "begin": None,
                "end": None,
            }
        ]
        g.openatlas_cursor = geo_cursor
        second_geo = get_landing_sites_geojson((777,))
        assert len(second_geo["features"]) == 1
