# Don't edit this file. To override settings please use instance/production.py
import contextlib
import os
from pathlib import Path

try:
    import redis
except ImportError:
    redis = None  # type: ignore

# Application metadata
VERSION = "0.6.0"

LANGUAGES = {
    "de": "Deutsch",
    "en": "English",
    "hu": "Magyar",
    "cs": "Čeština",
    "sl": "Slovenščina",
    "sr": "Srpski",
}  # Supported languages
PREFERRED_LANGUAGE = "en"  # Default language
DEBUG = False  # Debug mode toggle
SECRET_KEY = ""  # Auto-generated in instance/.secret_key if left empty

# Database configuration
DATABASE_NAME = "tng"  # todo: create better name
OPENATLAS_DATABASE_NAME = "openatlas_thanados"
DATABASE_USER = "openatlas"
DATABASE_HOST = "localhost"
DATABASE_PORT = 5432
DATABASE_PASS = "CHANGE ME"  # Must be changed in production

# Security settings
SESSION_COOKIE_NAME = "histarchexplorer_session"
REMEMBER_COOKIE_NAME = "histarchexplorer_remember"
SESSION_COOKIE_SECURE = None  # Auto: True unless DEBUG/TESTING
REMEMBER_COOKIE_SECURE = True  # Use HTTPS for "remember me" cookie
SESSION_COOKIE_SAMESITE = "Lax"  # CSRF protection mode
MAX_CONTENT_LENGTH = 50 * 1024 * 1024

ROOT_PATH = Path(__file__).parent.parent

# API configuration
API_URL = "https://thanados.openatlas.eu/api/"
API_PROXY = ""  # Optional proxy for API requests
API_TOKEN = ""
PUBLIC_BASE_URL = ""
MAPTILER_API_KEY = os.environ.get("MAPTILER_API_KEY", "")

CACHE_DEFAULT_TIMEOUT = 14 * 86400
ENTITY_CACHE_MAX_AGE_DAYS = 7
CACHE_KEY_PREFIX = "histarchexplorer:"
CONFIG_CACHE_TIMEOUT = 300
BROWSE_CACHE_TIMEOUT = 1800


def redis_available(url: str = "redis://127.0.0.1:6379/0") -> bool:
    if redis is None:
        return False

    client = None
    try:
        client = redis.from_url(
            url, socket_connect_timeout=1, socket_timeout=1
        )
        client.ping()
        return True
    except Exception:
        return False
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


if redis_available():
    CACHE_TYPE = "RedisCache"
    CACHE_REDIS_URL = "redis://127.0.0.1:6379/0"
else:
    _FALLBACK_CACHE_DIR = ROOT_PATH / "instance" / "flask-cache"
    _FALLBACK_CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(_FALLBACK_CACHE_DIR, 0o700)
    CACHE_TYPE = "FileSystemCache"
    CACHE_DIR = str(_FALLBACK_CACHE_DIR)
    CACHE_THRESHOLD = 200000
    CACHE_DEFAULT_TIMEOUT = 14 * 86400  # ensure fallback uses same TTL

# Data handling
CLASSES_TO_SKIP = {  # Entity classes excluded from processing
    "object_location",
    "appellation",
    "administrative_unit",
    "source_translation",
    "type_tools",
    "reference_system",
}

# Entity groups shown in views
VIEW_CLASSES = {
    "places": ("place",),
    "features": ("feature", "stratigraphic_unit"),
    "items": ("artifact", "human_remains"),
    "actors": ("person", "group"),
    "events": (
        "acquisition",
        "event",
        "activity",
        "creation",
        "move",
        "production",
        "modification",
    ),
    "sources": ("source", "bibliography", "external_reference", "edition"),
    "files": ("file",),
    "types": ("type",),
}

# # Commonly used standard entity types
# STANDARD_TYPES = [
#     'Source', 'Event', 'Actor function', 'Involvement', 'Bibliography',
#     'Edition', 'License', 'External reference',
#     'Source translation', 'Actor relation', 'Human remains', 'Artifact',
#     'Place', 'Feature', 'Stratigraphic unit']

ADD_FILES_FOR_OVERVIEW = 2

# Icons displayed in sidebar, mapped to entity IDs
SIDEBAR_ICONS = {
    "images": {
        "grave.svg": [
            26204,
            26205,
            26208,
            26206,
            26207,
            219910,
            174459,
            198713,
        ]
    },
    "css_icon_class": {
        "bi bi-geo-alt-fill": [22378, 73],
        "bi bi-house-door": [26197],
        "bi bi-geo-yelp": [13362],
        # 'bi bi-person-arms-up': [218963, 213216, 119444, 119334],
        # Anthropology
    },
}

# Sidebar menu items and order
SIDEBAR_OPTIONS = [
    {"order": 1, "route": "overview", "icon": "bi bi-info-circle"},
    {"order": 2, "route": "map", "icon": "bi bi-map"},
    {"order": 3, "route": "media", "icon": "bi bi-images"},
    {"order": 4, "route": "catalogue", "icon": "bi bi-journal-text"},
    {"order": 5, "route": "subunits", "icon": "bi bi-diagram-3"},
]
