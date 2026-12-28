import contextlib
import html
import os
import secrets
import threading
from pathlib import Path
from typing import Any

import psycopg2.extras
import psycopg2.pool
from flask import Flask, g, redirect, request, session, url_for
from flask_babel import Babel
from flask_caching import Cache
from flask_login import current_user
from flask_wtf.csrf import CSRFProtect
from psycopg2 import DatabaseError
from psycopg2.extensions import connection
from werkzeug import Response

from histarchexplorer.database.admin import (
    get_predefined_filters,
    synchronize_assets_with_db,
    synchronize_icons_with_db,
    synchronize_logos_with_db,
    synchronize_teams_with_db,
)
from histarchexplorer.models.admin import Admin
from histarchexplorer.models.config import (
    ConfigEntity,
    Link,
    Properties,
    get_config_classes,
)
from histarchexplorer.models.search import SearchService
from histarchexplorer.models.settings import Settings
from histarchexplorer.services.admin_files import (
    get_asset_url,
    get_icon_url,
    get_logo_url,
    get_team_url,
)
from histarchexplorer.services.config_cache import (
    get_cached_bootstrap,
    get_cached_config_entities,
    get_cached_settings,
)

_PLACEHOLDER_KEYS = {"", "secretkey", "CHANGE ME"}


def _load_or_generate_secret_key(flask_app: Flask) -> str:
    """Return a valid SECRET_KEY from ENV, config, or instance/.secret_key."""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and env_key not in _PLACEHOLDER_KEYS:
        return env_key

    configured = str(flask_app.config.get("SECRET_KEY") or "").strip()
    if configured and configured not in _PLACEHOLDER_KEYS:
        return configured

    instance_dir = Path(flask_app.instance_path)
    instance_dir.mkdir(parents=True, exist_ok=True)
    key_file = instance_dir / ".secret_key"

    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored and stored not in _PLACEHOLDER_KEYS:
            return stored

    new_key = secrets.token_hex(32)
    try:
        fd = os.open(
            str(key_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_key)
        return new_key
    except FileExistsError:
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored and stored not in _PLACEHOLDER_KEYS:
            return stored
        key_file.write_text(new_key, encoding="utf-8")
        os.chmod(key_file, 0o600)
        return new_key


app: Flask = Flask(__name__, instance_relative_config=True)
app.config.from_object("config.default")
app.config.from_object("config.admin_fields")
app.config.from_pyfile("production.py")
app.config["SECRET_KEY"] = _load_or_generate_secret_key(app)
if app.config.get("SESSION_COOKIE_SECURE") is None:
    app.config["SESSION_COOKIE_SECURE"] = not (
        app.config.get("DEBUG") or app.config.get("TESTING")
    )


def get_locale() -> str:
    if "language" in session:
        return session["language"]
    settings = getattr(g, "settings", None)
    if settings:
        if settings.language_selector:
            return settings.preferred_language or "en"
        selected = settings.selected_languages or ["en"]
        return request.accept_languages.best_match(selected) or "en"
    return request.accept_languages.best_match(app.config["LANGUAGES"]) or "en"


babel = Babel(app, locale_selector=get_locale)
cache: Cache = Cache(app)
csrf = CSRFProtect(app)
_INITIAL_SYNC_DONE = False


def reset_initial_sync() -> None:
    """Reset startup sync flag so media/DB sync runs on next request."""
    global _INITIAL_SYNC_DONE
    _INITIAL_SYNC_DONE = False


_DB_POOLS: dict[str, psycopg2.pool.ThreadedConnectionPool] = {}
_POOL_LOCK = threading.Lock()
_NO_DB_ENDPOINTS = frozenset({"static", "uploaded_logo", "uploaded_favicon"})
_PROTECTED_UPLOAD_ENDPOINTS = frozenset(
    {"uploaded_asset", "uploaded_team", "uploaded_icon"}
)
_PUBLIC_API_CACHE_ENDPOINTS = frozenset(
    {
        "vocabulary_tree",
        "vocabulary_detail",
        "get_map_overlays",
        "get_files_of_entities",
        "get_entities_count_by_case_study",
        "type_tree",
        "landing_sites_geojson",
    }
)
_PUBLIC_MEDIA_ENDPOINTS = frozenset({"uploaded_logo", "uploaded_favicon"})


def _get_pool(db_name: str) -> psycopg2.pool.ThreadedConnectionPool:
    """Return or lazily create a connection pool for db_name."""
    with _POOL_LOCK:
        pool = _DB_POOLS.get(db_name)
        if pool is None or pool.closed:
            pool = psycopg2.pool.ThreadedConnectionPool(
                1,
                20,
                database=db_name,
                user=app.config["DATABASE_USER"],
                password=app.config["DATABASE_PASS"],
                port=app.config["DATABASE_PORT"],
                host=app.config["DATABASE_HOST"],
            )
            _DB_POOLS[db_name] = pool
        return pool


def connect(db_name: str) -> connection:
    try:
        pool = _get_pool(db_name)
        connection_ = pool.getconn()
        if getattr(connection_, "closed", 0):
            pool.putconn(connection_, close=True)
            connection_ = pool.getconn()
        connection_.autocommit = True
        return connection_
    except DatabaseError as e:  # pragma: no cover
        raise DatabaseError("Database connection error.") from e


def _release_connection(db_name: str, conn: Any) -> None:
    """Return a pooled connection or close a standalone one."""
    pool = _DB_POOLS.get(db_name)
    if pool is not None and not pool.closed:
        try:
            pool.putconn(conn, close=bool(getattr(conn, "closed", False)))
            return
        except (psycopg2.pool.PoolError, AttributeError):
            pass
    with contextlib.suppress(Exception):
        conn.close()


def get_openatlas_cursor() -> Any:
    """Lazily open the OpenAtlas DB connection and cursor on first use."""
    if "openatlas_cursor" in g:
        return g.openatlas_cursor
    g.openatlas_db = connect(app.config["OPENATLAS_DATABASE_NAME"])
    g.openatlas_cursor = g.openatlas_db.cursor(
        cursor_factory=psycopg2.extras.RealDictCursor
    )
    return g.openatlas_cursor


from histarchexplorer.api.api_access import ApiAccess  # noqa: F401
from histarchexplorer.views import (  # noqa: F401
    about,
    admin,
    entities,
    entity,
    login,
    media,
    outcome,
    publication,
    search,
    views,
    vocabulary,
)

admin.register_admin_blueprints(app)
csrf.exempt(app.view_functions["search"])


def create_icon(css_class: str) -> str:
    return f'<i class="{html.escape(css_class, quote=True)}"></i>'


def create_image_icon(file_name: str) -> str:
    url = get_icon_url(file_name)
    safe_alt = html.escape(file_name, quote=True)
    return f'<img src="{url}" width="16" height="16" alt="{safe_alt}"/>'


def get_sidebar_icons() -> dict[int, str]:
    type_icons = app.config["SIDEBAR_ICONS"]
    icons = {}
    for image, ids in type_icons["images"].items():
        image_tag = create_image_icon(image)
        for id_ in ids:
            icons[id_] = image_tag
    for icon, ids in type_icons["css_icon_class"].items():
        icon_tag = create_icon(icon)
        for id_ in ids:
            icons[id_] = icon_tag
    icons["other"] = '<i class="bi bi-box-arrow-left"></i>'
    return icons


def get_type_divisions() -> dict[Any, dict[str, Any]]:
    out = {}
    for label, value in g.settings.type_divisions.items():
        icon = ""
        if value["icon_type"] and value["icon_value"]:
            if value["icon_type"] == "img":
                icon = create_image_icon(value["icon_value"])
            if value["icon_type"] == "css":
                icon = create_icon(value["icon_value"])
        for id_ in value["ids"]:
            out[id_] = {"label": label, "icon": icon}
    return out


@app.before_request
def before_request() -> Response | None:
    if request.endpoint in _NO_DB_ENDPOINTS:
        return None

    g.db = connect(app.config["DATABASE_NAME"])
    g.cursor = g.db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    if request.path.startswith("/reset") or request.endpoint in {
        "cache_status",
        "admin_system.cache_status",
    }:
        return None

    g.settings = get_cached_settings(Settings.load_from_db)
    if request.endpoint in _PROTECTED_UPLOAD_ENDPOINTS:
        if g.settings.access_restriction and not current_user.is_authenticated:
            return redirect(url_for("login"))
        return None

    global _INITIAL_SYNC_DONE
    if not _INITIAL_SYNC_DONE:
        synchronize_logos_with_db()
        synchronize_assets_with_db()
        synchronize_teams_with_db()
        synchronize_icons_with_db()
        _INITIAL_SYNC_DONE = True

    # Todo: move somewhere else but be aware of circular imports
    if (
        g.settings.access_restriction
        and not current_user.is_authenticated
        and request.endpoint != "login"
    ):
        return redirect(url_for("login"))

    from flask_babel import get_locale as babel_get_locale

    g.all_languages = app.config["LANGUAGES"]
    selected = g.settings.selected_languages or ["en"]
    if "en" not in selected:
        selected.append("en")
    g.available_languages = {
        k: v for k, v in g.all_languages.items() if k in selected
    }
    g.language = str(babel_get_locale())
    session["language"] = g.language
    if g.settings.preferred_language not in g.available_languages:
        g.settings.preferred_language = "en"
    g.preferred_language = g.settings.preferred_language
    g.view_classes = app.config["VIEW_CLASSES"]
    g.admin_fields = app.config["ADMIN_FIELDS"]
    g.additional_files_for_overview = app.config["ADD_FILES_FOR_OVERVIEW"]

    g.api_headers = {}
    if app.config["API_TOKEN"]:
        g.api_headers["Authorization"] = f"Bearer {app.config['API_TOKEN']}"

    g.sidebar_icons = get_sidebar_icons()
    g.type_divisions = get_type_divisions()
    bootstrap = get_cached_bootstrap(
        lambda: {
            "config_classes": get_config_classes(),
            "config_properties": Properties.get_all(),
            "config_links": Link.get_all(),
            "predefined_filters": get_predefined_filters(),
        }
    )
    g.config_classes = bootstrap["config_classes"]
    g.config_properties = bootstrap["config_properties"]
    g.config_links = bootstrap["config_links"]
    g.config_classes_map = {
        "projects": 1,  # option for config_class=2 project vs 1=main_project?
        "persons": 2,
        "institutions": 4,
        "attributes": 3,
        "main-project": 5,
    }
    g.config_entities = get_cached_config_entities(
        g.language, g.preferred_language, ConfigEntity.get_all_localized
    )
    g.case_study_ids = [
        config.case_study for config in g.config_entities if config.case_study
    ]
    g.search_service = SearchService(app)
    g.predefined_filters = bootstrap["predefined_filters"]
    for predefined_filter in g.predefined_filters:
        for key in ("label", "description"):
            values = predefined_filter[key]
            predefined_filter[f"{key}_values"] = values
            predefined_filter[key] = (
                values.get(g.language)
                or values.get(g.preferred_language)
                or values.get("en")
                or next(iter(values.values()), "")
            )

    g.pending_upgrades = []
    if current_user.is_authenticated:
        try:
            from install.upgrade import get_pending_migrations

            if app.config.get("TESTING"):
                with g.db.cursor() as cur:
                    g.pending_upgrades = get_pending_migrations(cur)
            else:
                cached_upgrades = cache.get("tng_pending_upgrades")
                if cached_upgrades is None:
                    with g.db.cursor() as cur:
                        cached_upgrades = get_pending_migrations(cur)
                    cache.set(
                        "tng_pending_upgrades", cached_upgrades, timeout=60
                    )
                g.pending_upgrades = cached_upgrades
        except Exception as exc:
            app.logger.warning("Pending migration check failed: %s", exc)

    return None


def _get_cached_logo_map() -> dict[int, str]:
    logo_map = cache.get("logo_id_to_filename_map")
    if logo_map is None:
        logo_map = Admin.get_logo_id_to_filename_map()
        cache.set("logo_id_to_filename_map", logo_map, timeout=3600)
    return logo_map


def _get_favicon_meta() -> tuple[bool, int]:
    """Return cached (has_favicon, mtime) instead of busting per second."""
    meta = cache.get("favicon_meta")
    if meta is not None:
        return bool(meta[0]), int(meta[1])
    favicon_path = os.path.join(app.root_path, "..", "uploads", "favicon.ico")
    if os.path.exists(favicon_path):
        resolved = (True, int(os.path.getmtime(favicon_path)))
    else:
        resolved = (False, 0)
    cache.set("favicon_meta", resolved, timeout=3600)
    return resolved


@app.context_processor
def inject_globals() -> dict[str, Any]:
    has_favicon, favicon_ver = _get_favicon_meta()
    return {
        "settings": g.settings,
        "nav_logo": g.settings.nav_logo,
        "all_languages": g.all_languages,
        "available_languages": g.available_languages,
        "preferred_language": g.preferred_language,
        "current_language": g.language,
        "darkmode_override": g.settings.darkmode,
        "language_override": g.settings.language_selector,
        "view_classes": g.view_classes,
        "admin_fields": g.admin_fields,
        "additional_files_for_overview": g.additional_files_for_overview,
        "predefined_filters": g.predefined_filters,
        "count": 0,
        "pending_upgrades": getattr(g, "pending_upgrades", []),
        "system_class_map": {
            "place": "places",
            "feature": "places",
            "stratigraphic_unit": "places",
            "move": "events",
            "acquisition": "events",
            "modification": "events",
            "activity": "events",
            "group": "actors",
            "person": "actors",
            "event": "events",
            "artifact": "items",
            "source": "sources",
            "file": "files",
            "type": "types",
        },
        "logo_id_to_filename_map": _get_cached_logo_map(),
        "favicon_version": favicon_ver,
        "get_logo_url": get_logo_url,
        "get_asset_url": get_asset_url,
        "get_team_url": get_team_url,
        "get_icon_url": get_icon_url,
        "has_uploaded_favicon": has_favicon,
    }


@app.after_request
def apply_caching(response: Response) -> Response:
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    if "Cache-Control" not in response.headers:
        settings = getattr(g, "settings", None)
        restricted = bool(getattr(settings, "access_restriction", False))
        endpoint = request.endpoint or ""
        if request.path.startswith("/admin") or endpoint in {
            "login",
            "logout",
        }:
            response.headers["Cache-Control"] = "no-store"
        elif request.method in {"GET", "HEAD"} and response.status_code == 200:
            if endpoint in _PUBLIC_API_CACHE_ENDPOINTS:
                response.headers["Cache-Control"] = (
                    "private, no-store"
                    if restricted
                    else "public, max-age=300, stale-while-revalidate=600"
                )
            elif endpoint in _PUBLIC_MEDIA_ENDPOINTS:
                response.headers["Cache-Control"] = "public, max-age=3600"
            elif endpoint in _PROTECTED_UPLOAD_ENDPOINTS:
                response.headers["Cache-Control"] = (
                    "private, no-store"
                    if restricted
                    else "public, max-age=3600"
                )
    return response


@app.teardown_request
def teardown_request(exception: BaseException | None) -> None:
    db = getattr(g, "db", None)
    if db is not None:
        _release_connection(app.config["DATABASE_NAME"], db)

    oa_db = getattr(g, "openatlas_db", None)
    if oa_db is not None:
        _release_connection(app.config["OPENATLAS_DATABASE_NAME"], oa_db)
