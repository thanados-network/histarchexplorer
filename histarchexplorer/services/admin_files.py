"""File validation, SVG sanitization, and sandboxed serving helpers."""

import os
import re
from typing import Any, Optional
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

from flask import send_from_directory
from werkzeug import Response
from werkzeug.utils import secure_filename

ALLOWED_IMAGE_EXTENSIONS = frozenset({
    '.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp', '.ico'})
ALLOWED_ASSET_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS | frozenset({
    '.pdf', '.txt', '.csv', '.json', '.zip', '.geojson',
    '.doc', '.docx', '.xls', '.xlsx', '.odt', '.ods', '.rtf', '.md'})

FILE_TYPE_CONFIG: dict[str, tuple[str, str, str]] = {
    'logo': ('logos', 'images/logos', 'sidebar-logo-management'),
    'asset': ('assets', 'assets', 'sidebar-assets'),
    'team': ('team', 'images/team', 'sidebar-team'),
    'icon': ('icons', 'images/icons', 'sidebar-icon-management')}

_DANGEROUS_SVG_TAGS = frozenset({
    'script', 'foreignobject', 'iframe', 'object',
    'embed', 'animate', 'set', 'handler', 'listener'})
_DANGEROUS_URI_SCHEMES = ('javascript:', 'vbscript:', 'data:')
_HEX_COLOR_RE = re.compile(r'^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$')


def is_valid_hex_color(value: Optional[str]) -> bool:
    """Return True if value is a valid 3- or 6-digit HEX color string."""
    return bool(value and _HEX_COLOR_RE.fullmatch(value.strip()))


def is_valid_http_url(url: Optional[str]) -> bool:
    """Return True if url uses http or https with a non-empty host."""
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() in {'http', 'https'} and bool(parsed.netloc)


def sanitize_icon_value(value: Optional[str], icon_type: str = '') -> str:
    """Sanitize CSS class or image filename for icon configuration."""
    if not value:
        return ''
    if icon_type == 'img':
        return secure_filename(value)
    return re.sub(r'[<>"\'/\\]', '', value).strip()


def is_allowed_upload(filename: str, file_type: str) -> bool:
    """Check whether filename has an allowed extension for file_type."""
    if not filename:
        return False
    ext = os.path.splitext(filename)[1].lower()
    if file_type in {'logo', 'team', 'icon'}:
        return ext in ALLOWED_IMAGE_EXTENSIONS
    if file_type == 'asset':
        return ext in ALLOWED_ASSET_EXTENSIONS
    return False


def _local_name(tag: str) -> str:
    return tag.rsplit('}', 1)[-1].lower()


def _has_unsafe_svg_element(root: ET.Element) -> bool:
    for elem in root.iter():
        if _local_name(elem.tag) in _DANGEROUS_SVG_TAGS:
            return True
        for attr_name, attr_val in elem.attrib.items():
            if _local_name(attr_name).startswith('on'):
                return True
            cleaned = re.sub(r'[\x00-\x20]+', '', attr_val).lower()
            if cleaned.startswith(_DANGEROUS_URI_SCHEMES):
                return True
    return False


def is_safe_svg(file_storage: Any) -> bool:
    """Reject malformed SVGs or SVGs with active script/URI vectors."""
    pos = file_storage.stream.tell()
    content = file_storage.stream.read()
    file_storage.stream.seek(pos)
    if isinstance(content, str):
        content = content.encode('utf-8', errors='ignore')
    lower = content.lower()
    if b'<!doctype' in lower or b'<!entity' in lower:
        return False
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return False
    return (_local_name(root.tag) == 'svg'
            and not _has_unsafe_svg_element(root))


def send_uploaded_file(
        app_root: str,
        subfolder: str,
        filename: str) -> Response:
    """Serve an uploaded file with a strict sandbox CSP header."""
    directory = os.path.abspath(
        os.path.join(app_root, '..', 'uploads', subfolder)
        if subfolder else os.path.join(app_root, '..', 'uploads'))
    response = send_from_directory(directory, filename)
    response.headers['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox")
    return response
