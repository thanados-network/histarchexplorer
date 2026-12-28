from pathlib import Path
from typing import Any

import pytest
from flask import Flask, g

from histarchexplorer import create_image_icon
from histarchexplorer.api.util import (
    dict_to_camel_case,
    format_date,
    get_description_translated,
    get_divisions,
    get_icon_url,
    get_render_type,
    is_full_year_span,
    split_date_string,
    to_camel_case,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("2023-05-22T14:11:00", "22.05.2023"),
        ("-0500-01-01T00:00:00", "-01.01.500"),
        ("-0044-03-15T00:00:00", "-15.03.44"),
    ],
)
def test_split_date_string(raw: str | None, expected: str) -> None:
    assert split_date_string(raw) == expected


def test_is_full_year_span() -> None:
    assert is_full_year_span("01.01.2023", "31.12.2023") is True
    assert is_full_year_span("01.01.2023", "30.12.2023") is False


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("01.01.2023", "31.12.2023", "2023 AD"),
        ("01.01.1000", "31.12.1000", "1000 AD"),
        ("-01.01.500", "-31.12.500", "500 BC - 500 BC"),
        ("01.01.2023", "31.12.2024", "2023 AD"),
        ("01.01.2023", "30.12.2024", "2023 AD - 2024 AD"),
        ("-01.01.500", "31.12.500", "500 BC - 500 AD"),
        ("22.05.2023", "", "22.5.2023"),
        ("-22.05.2023", "", "22.5.2023 BC"),
        ("", "01.01.2000", "01.01.2000"),
    ],
)
def test_format_date(start: str, end: str, expected: str) -> None:
    assert format_date(start, end) == expected


@pytest.mark.parametrize(
    ("mime", "expected"),
    [
        (None, "unknown"),
        ("image/jpeg", "image"),
        ("image/webp", "webp"),
        ("image/svg+xml", "svg"),
        ("video/mp4", "video"),
        ("application/pdf", "pdf"),
        ("model/glb", "3d_model"),
        ("text/plain", "unknown"),
    ],
)
def test_get_render_type(mime: Any, expected: str) -> None:
    assert get_render_type(mime) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        (
            "Simple description",
            {"en": "Simple description", "de": "Simple description"},
        ),
        (
            "##en_##English##_en## ##de_##Deutsch##_de##",
            {"en": "English", "de": "Deutsch"},
        ),
        (
            "English text ##German Deutsch text",
            {"en": "English text", "de": "Deutsch text"},
        ),
    ],
)
def test_get_description_translated(
    raw: Any, expected: dict[str, str] | None
) -> None:
    assert get_description_translated(raw) == expected


def test_camel_case_conversion() -> None:
    assert to_camel_case("snake_case_string") == "snakeCaseString"
    data = {
        "first_name": "John",
        "last_name": "Doe",
        "details": {"birth_date": "1990-01-01"},
    }
    expected = {
        "firstName": "John",
        "lastName": "Doe",
        "details": {"birthDate": "1990-01-01"},
    }
    assert dict_to_camel_case(data) == expected
    assert dict_to_camel_case([data]) == [expected]
    assert dict_to_camel_case("not a dict") == "not a dict"


def test_get_icon_url_and_create_image_icon(
    app_instance: Flask, isolated_uploads: Path
) -> None:
    (isolated_uploads / "icons" / "custom.svg").write_text(
        "<svg/>", encoding="utf-8"
    )
    with app_instance.test_request_context():
        assert "/uploads/icons/custom.svg" in get_icon_url("custom.svg")
        assert "/static/" in get_icon_url("missing.svg")

        html_custom = create_image_icon("custom.svg")
        assert "/uploads/icons/custom.svg" in html_custom
        assert 'width="16"' in html_custom

        html_default = create_image_icon("missing.svg")
        assert "/static/" in html_default
        assert "missing.svg" in html_default


def test_get_divisions_legacy_mapping(app_instance: Flask) -> None:
    with app_instance.test_request_context():
        g.type_divisions = {
            "Grave": {
                "ids": [1, 2],
                "icon_type": "icon",
                "icon_value": "grave.png",
            },
            "Other": {
                "ids": [3],
                "icon_type": "bootstrap",
                "icon_value": "bi-box",
            },
            "Fallback": {"ids": [4], "icon_type": "unknown"},
        }

        res_id = get_divisions(1, [])
        assert res_id["label"] == "Grave"
        assert "grave.png" in res_id["icon_url"]

        res_hier = get_divisions(99, [{"identifier": ".../2"}])
        assert res_hier["label"] == "Grave"

        res_bs = get_divisions(3, [])
        assert res_bs["label"] == "Other"
        assert "bi-box" in res_bs["icon"]

        res_fb = get_divisions(4, [])
        assert res_fb["label"] == "Fallback"
        assert "bi-box" in res_fb["icon"]

        assert get_divisions(99, [])["label"] == "other"


def test_get_divisions_from_settings_and_html_fallback(
    app_instance: Flask,
) -> None:
    with app_instance.test_request_context():

        class _MockSettings:
            type_divisions = {
                "Grave": {
                    "ids": [10, 20],
                    "icon_type": "img",
                    "icon_value": "grave.svg",
                },
                "Building": {
                    "ids": [30],
                    "icon_type": "css",
                    "icon_value": "bi-building",
                },
            }

        g.settings = _MockSettings()
        res_img = get_divisions(10, [])
        assert res_img["label"] == "Grave"
        assert "grave.svg" in res_img["icon_url"]
        assert "grave.svg" in res_img["iconUrl"]

        res_css = get_divisions(30, [])
        assert res_css["label"] == "Building"
        assert "bi-building" in res_css["icon"]

    with app_instance.test_request_context():
        g.type_divisions = {
            100: {
                "label": "Pit",
                "icon": '<img src="/uploads/icons/pit.svg" />',
            },
            200: {
                "label": "Posthole",
                "icon": '<i class="bi bi-circle"></i>',
            },
        }
        res_pit = get_divisions(100, [])
        assert res_pit["label"] == "Pit"
        assert res_pit["icon_url"] == "/uploads/icons/pit.svg"

        res_post = get_divisions(200, [])
        assert res_post["label"] == "Posthole"
        assert "bi-circle" in res_post["icon"]
