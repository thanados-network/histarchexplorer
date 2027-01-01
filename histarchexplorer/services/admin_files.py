"""File validation, SVG sanitization, and sandboxed serving helpers."""

import os
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlparse

from flask import current_app, send_from_directory, url_for
from werkzeug import Response
from werkzeug.utils import secure_filename

ALLOWED_IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico"}
)
ALLOWED_ASSET_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS | frozenset(
    {
        ".pdf",
        ".txt",
        ".csv",
        ".json",
        ".zip",
        ".geojson",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".odt",
        ".ods",
        ".rtf",
        ".md",
    }
)

FILE_TYPE_CONFIG: dict[str, tuple[str, str, str]] = {
    "logo": ("logos", "images/logos", "sidebar-logo-management"),
    "asset": ("assets", "assets", "sidebar-assets"),
    "team": ("team", "images/team", "sidebar-team"),
    "icon": ("icons", "images/icons", "sidebar-icon-management"),
}

_DANGEROUS_SVG_TAGS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "animate",
        "animatetransform",
        "animatemotion",
        "mpath",
        "set",
        "handler",
        "listener",
        "style",
        "feimage",
        "meta",
        "link",
        "base",
    }
)
_DANGEROUS_URI_SCHEMES = ("javascript:", "vbscript:", "data:")
_REF_SVG_TAGS = frozenset({"use", "image"})
_UNSAFE_CSS_RE = re.compile(
    r"(url\s*\(|expression\s*\(|@import)", re.IGNORECASE
)
_HEX_COLOR_RE = re.compile(r"^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$")


def is_valid_hex_color(value: str | None) -> bool:
    """Return True if value is a valid 3- or 6-digit HEX color string."""
    return bool(value and _HEX_COLOR_RE.fullmatch(value.strip()))


def is_valid_http_url(url: str | None) -> bool:
    """Return True if url uses http or https with a non-empty host."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def sanitize_icon_value(value: str | None, icon_type: str = "") -> str:
    """Sanitize CSS class or image filename for icon configuration."""
    if not value:
        return ""
    if icon_type == "img":
        return secure_filename(value)
    return re.sub(r'[<>"\'/\\]', "", value).strip()


def is_allowed_upload(filename: str, file_type: str) -> bool:
    """Check whether filename has an allowed extension for file_type."""
    if not filename:
        return False
    ext = os.path.splitext(filename)[1].lower()
    if file_type in {"logo", "team", "icon"}:
        return ext in ALLOWED_IMAGE_EXTENSIONS
    if file_type == "asset":
        return ext in ALLOWED_ASSET_EXTENSIONS
    return False


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _has_unsafe_svg_element(root: ET.Element) -> bool:
    for elem in root.iter():
        tag_name = _local_name(elem.tag)
        if tag_name in _DANGEROUS_SVG_TAGS:
            return True
        for attr_name, attr_val in elem.attrib.items():
            local_attr = _local_name(attr_name)
            if local_attr.startswith("on"):
                return True
            cleaned = re.sub(r"[\x00-\x20]+", "", attr_val).lower()
            if cleaned.startswith(_DANGEROUS_URI_SCHEMES):
                return True
            if local_attr == "style" and _UNSAFE_CSS_RE.search(attr_val):
                return True
            if (
                tag_name in _REF_SVG_TAGS
                and local_attr in {"href", "src"}
                and cleaned
                and not cleaned.startswith("#")
            ):
                return True
    return False


def is_safe_svg_bytes(content: bytes) -> bool:
    """Reject malformed SVGs or SVGs with active script/URI vectors."""
    lower = content.lower()
    if b"<!doctype" in lower or b"<!entity" in lower:
        return False
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return False
    return _local_name(root.tag) == "svg" and not _has_unsafe_svg_element(root)


def is_safe_svg(file_storage: Any) -> bool:
    """Check whether an uploaded FileStorage SVG is free of active content."""
    pos = file_storage.stream.tell()
    content = file_storage.stream.read()
    file_storage.stream.seek(pos)
    if isinstance(content, str):
        content = content.encode("utf-8", errors="ignore")
    return is_safe_svg_bytes(content)


def is_safe_svg_file(filepath: str) -> bool:
    """Read an SVG file on disk and validate it with is_safe_svg_bytes."""
    with open(filepath, "rb") as handle:
        return is_safe_svg_bytes(handle.read())


def get_icon_url(filename: str) -> str:
    """Return a sanitized upload or static URL for an icon filename."""
    safe_name = secure_filename(filename or "")
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", "icons"
    )
    entity_icon_path = os.path.join(
        current_app.static_folder or "", "images", "entity_icons", safe_name
    )
    if safe_name and os.path.exists(os.path.join(uploads_path, safe_name)):
        return url_for("uploaded_icon", filename=safe_name)
    if safe_name and os.path.exists(entity_icon_path):
        return url_for("static", filename=f"images/entity_icons/{safe_name}")
    return url_for("static", filename=f"images/icons/{safe_name}")


def get_logo_url(filename: str) -> str:
    """Return a sanitized upload or static URL for a logo filename."""
    safe_name = secure_filename(filename or "")
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", "logos"
    )
    if safe_name and os.path.exists(os.path.join(uploads_path, safe_name)):
        return url_for("uploaded_logo", filename=safe_name)
    return url_for("static", filename=f"images/logos/{safe_name}")


def get_asset_url(filename: str) -> str:
    """Return a sanitized upload or static URL for an asset filename."""
    safe_name = secure_filename(filename or "")
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", "assets"
    )
    if safe_name and os.path.exists(os.path.join(uploads_path, safe_name)):
        return url_for("uploaded_asset", filename=safe_name)
    return url_for("static", filename=f"assets/{safe_name}")


def get_team_url(filename: str) -> str:
    """Return a sanitized upload or static URL for a team image filename."""
    safe_name = secure_filename(filename or "")
    uploads_path = os.path.join(current_app.root_path, "..", "uploads", "team")
    if safe_name and os.path.exists(os.path.join(uploads_path, safe_name)):
        return url_for("uploaded_team", filename=safe_name)
    return url_for("static", filename=f"images/team/{safe_name}")


def send_uploaded_file(
    app_root: str, subfolder: str, filename: str
) -> Response:
    """Serve an uploaded file with a strict sandbox CSP header."""
    directory = os.path.abspath(
        os.path.join(app_root, "..", "uploads", subfolder)
        if subfolder
        else os.path.join(app_root, "..", "uploads")
    )
    response = send_from_directory(directory, filename)
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    )
    return response
