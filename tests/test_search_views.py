from unittest.mock import patch

from flask.testing import FlaskClient

from histarchexplorer.models.settings import Settings


def test_search_redirects_when_restricted(client: FlaskClient) -> None:
    restricted = Settings(access_restriction=True)
    with patch(
        "histarchexplorer.Settings.load_from_db", return_value=restricted
    ):
        rv = client.get("/search", follow_redirects=False)
        assert rv.status_code == 302
        assert "/login" in rv.location


def test_search_page(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get("/search?q=Thunau&startDate=700&endDate=900")
    assert rv.status_code == 200
    html = rv.get_data(as_text=True)
    assert "searchAppRoot" in html
    assert "timespanSliderMin" in html
    assert "caseStudyPills" in html
    assert "entityClassPills" in html
    assert "searchResultsTable" in html


def test_api_search_endpoint(authenticated_client: FlaskClient) -> None:
    with patch(
        "histarchexplorer.models.search.SearchService.execute_search"
    ) as mock_exec:
        mock_exec.return_value = {
            "items": [
                {
                    "id": "119152",
                    "name": "Thunau Burial Mounds",
                    "systemClass": "place",
                    "timespanDisplay": "800 – 850",
                }
            ],
            "total_items": 1,
            "page": 1,
            "limit": 50,
            "has_more": False,
        }
        rv = authenticated_client.get(
            "/api/search?search=Thunau&caseStudy=221174"
            "&entityClass=place&startDate=700&endDate=900"
        )
        assert rv.status_code == 200
        payload = rv.get_json()
        assert payload["total_items"] == 1
        assert payload["items"][0]["name"] == "Thunau Burial Mounds"
        mock_exec.assert_called_once()
        call_kwargs = mock_exec.call_args.kwargs
        assert call_kwargs["query"] == "Thunau"
        assert call_kwargs["case_study_ids"] == [221174]
        assert call_kwargs["entity_classes"] == ["place"]
        assert call_kwargs["start_date"] == "700"
        assert call_kwargs["end_date"] == "900"


def test_search_live_queries_api_and_normalizes(
    authenticated_client: FlaskClient,
) -> None:
    with patch("requests.get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            "data": [
                {
                    "id": 119152,
                    "uuid": "d77945ed-537e-476c-a716-df523982a162",
                    "name": "Thunau Burial Mounds",
                    "description": "Early medieval burial mounds.",
                    "systemClass": "place",
                    "timespan": None,
                }
            ],
            "totalItems": 1,
        }
        rv = authenticated_client.get("/search_live?search=Thunau")
        assert rv.status_code == 200
        data = rv.get_json()
        assert len(data) == 1
        assert data[0]["id"] == "119152"
        assert data[0]["name"] == "Thunau Burial Mounds"
        assert data[0]["systemClass"] == "place"
        assert data[0]["system_class"] == "place"
        called_url = mock_get.call_args.args[0]
        called_params = mock_get.call_args.kwargs["params"]
        assert called_url.endswith("/1/search")
        assert called_params["search"] == "Thunau"
        assert "entityClass" not in called_params
