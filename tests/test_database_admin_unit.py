from unittest.mock import MagicMock

import pytest
from flask import Flask, g

from histarchexplorer import _load_or_generate_secret_key
from histarchexplorer.database.admin import (
    sanitize_richtext,
    update_file_license,
    update_predefined_filter_order,
    update_sort_order,
)
from histarchexplorer.utils.doi import fetch_doi_metadata


def test_sanitize_richtext() -> None:
    html = "<p>Test <script>alert(1)</script> <b>Bold</b></p>"
    sanitized = sanitize_richtext(html)
    assert "<script>" not in sanitized
    assert "<b>Bold</b>" in sanitized


def test_update_sort_order_whitelists_tables(app_instance: Flask) -> None:
    with app_instance.test_request_context():
        g.cursor = MagicMock()
        update_sort_order("tng.entities", [{"id": 1, "order": 1}])
        assert g.cursor.executemany.called
        with pytest.raises(ValueError, match="Invalid table for sort order"):
            update_sort_order("tng.users", [{"id": 1, "order": 1}])


def test_update_file_license_null_delete_and_type_isolation(
    app_instance: Flask,
) -> None:
    with app_instance.test_request_context():
        g.cursor = MagicMock()
        g.cursor.fetchone.return_value = {"id": 42}
        # license_id=0 and empty attribution -> deletes license entry
        update_file_license("logo.png", 0, "", file_type="asset")
        first_sql, first_params = g.cursor.execute.call_args_list[0][0]
        assert "type = %s" in first_sql
        assert first_params == ("logo.png", "asset")
        assert any(
            "DELETE FROM tng.file_licenses" in str(call.args[0])
            for call in g.cursor.execute.call_args_list
        )

        g.cursor.reset_mock()
        g.cursor.fetchone.return_value = {"id": 42}
        # license_id=0 with attribution -> stores None for license_id
        update_file_license("logo.png", 0, "CC Author")
        last_args = g.cursor.execute.call_args[0][1]
        assert last_args["license_id"] is None
        assert last_args["attribution"] == "CC Author"


def test_update_predefined_filter_order_uses_two_phase_update(
    app_instance: Flask,
) -> None:
    with app_instance.test_request_context():
        g.cursor = MagicMock()
        g.cursor.fetchone.return_value = {"max_sortorder": 2}
        params = [{"id": 1, "order": 2}, {"id": 2, "order": 1}]

        update_predefined_filter_order(params)

        assert g.cursor.executemany.call_count == 2
        first_params = g.cursor.executemany.call_args_list[0][0][1]
        second_params = g.cursor.executemany.call_args_list[1][0][1]
        assert len({p["temp_order"] for p in first_params}) == 2
        assert all(p["temp_order"] > 2 for p in first_params)
        assert second_params == params


@pytest.mark.parametrize(
    "bad_doi",
    ["../../etc/passwd", "10.1000/../secret", "not-a-doi"],
)
def test_fetch_doi_metadata_rejects_invalid_doi(bad_doi: str) -> None:
    assert fetch_doi_metadata(bad_doi) is None


def test_load_or_generate_secret_key(tmp_path) -> None:
    dummy_app = Flask(__name__, instance_path=str(tmp_path))
    dummy_app.config["SECRET_KEY"] = "CHANGE ME"

    generated = _load_or_generate_secret_key(dummy_app)
    assert len(generated) == 64
    key_file = tmp_path / ".secret_key"
    assert key_file.exists()
    assert (key_file.stat().st_mode & 0o777) == 0o600
    assert _load_or_generate_secret_key(dummy_app) == generated
