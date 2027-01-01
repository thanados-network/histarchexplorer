"""Shared cache helpers for request-bootstrap config and browse lists."""

import copy
import hashlib
import json
from collections.abc import Callable
from typing import Any

from flask import current_app, has_app_context

SETTINGS_CACHE_KEY = "config_cache:settings"
BOOTSTRAP_CACHE_KEY = "config_cache:bootstrap"
CONFIG_VERSION_KEY = "config_cache:version"
BROWSE_VERSION_KEY = "browse_cache:version"
DEFAULT_CONFIG_TTL = 300
DEFAULT_BROWSE_TTL = 1800
_NONE_SENTINEL = "__BROWSE_NONE__"


def _get_cache_backend() -> Any:
    """Return the active Flask-Caching backend instance, or None."""
    if not has_app_context():
        return None
    ext = current_app.extensions.get("cache")
    if not isinstance(ext, dict) or not ext:
        return None
    return next(iter(ext.values()))


def _config_ttl() -> int:
    if not has_app_context():
        return DEFAULT_CONFIG_TTL
    return max(
        1,
        int(
            current_app.config.get("CONFIG_CACHE_TIMEOUT", DEFAULT_CONFIG_TTL)
        ),
    )


def _browse_ttl() -> int:
    if not has_app_context():
        return DEFAULT_BROWSE_TTL
    return max(
        1,
        int(
            current_app.config.get("BROWSE_CACHE_TIMEOUT", DEFAULT_BROWSE_TTL)
        ),
    )


def is_config_cache_enabled() -> bool:
    """Return True when per-request config caching should be active."""
    if not has_app_context():
        return False
    default = not current_app.config.get("TESTING", False)
    return bool(current_app.config.get("CONFIG_CACHE_ENABLED", default))


def is_browse_cache_enabled() -> bool:
    """Return True when browse-list caching should be active."""
    if not has_app_context():
        return False
    default = not current_app.config.get("TESTING", False)
    return bool(current_app.config.get("BROWSE_CACHE_ENABLED", default))


def get_config_cache_version() -> int:
    """Return current config cache version counter."""
    backend = _get_cache_backend()
    if backend is None:
        return 1
    try:
        return max(1, int(backend.get(CONFIG_VERSION_KEY) or 1))
    except Exception:
        return 1


def get_browse_cache_version() -> int:
    """Return current browse cache version counter."""
    backend = _get_cache_backend()
    if backend is None:
        return 1
    try:
        return max(1, int(backend.get(BROWSE_VERSION_KEY) or 1))
    except Exception:
        return 1


def invalidate_browse_cache() -> None:
    """Bump browse cache version so stale entity lists expire immediately."""
    backend = _get_cache_backend()
    if backend is None:
        return
    try:
        next_version = get_browse_cache_version() + 1
        version_ttl = max(_browse_ttl() * 4, 86400)
        backend.set(BROWSE_VERSION_KEY, next_version, timeout=version_ttl)
    except Exception:
        if has_app_context():
            current_app.logger.warning(
                "Browse cache invalidation failed", exc_info=True
            )


def invalidate_config_cache() -> None:
    """Clear cached request-bootstrap config and bump version counters."""
    backend = _get_cache_backend()
    if backend is None:
        return
    try:
        backend.delete(SETTINGS_CACHE_KEY)
        backend.delete(BOOTSTRAP_CACHE_KEY)
        next_version = get_config_cache_version() + 1
        version_ttl = max(_config_ttl() * 4, 86400)
        backend.set(CONFIG_VERSION_KEY, next_version, timeout=version_ttl)
    except Exception:
        if has_app_context():
            current_app.logger.warning(
                "Config cache invalidation failed", exc_info=True
            )
    invalidate_browse_cache()


def _cached_deep(key: str, ttl: int, loader: Callable[[], Any]) -> Any:
    backend = _get_cache_backend()
    if backend is None:
        return loader()
    try:
        cached = backend.get(key)
    except Exception:
        cached = None
    if cached is not None:
        return copy.deepcopy(cached)
    value = loader()
    try:
        backend.set(key, copy.deepcopy(value), timeout=ttl)
    except Exception:
        if has_app_context():
            current_app.logger.warning(
                "Cache write failed for %s", key, exc_info=True
            )
    return value


def get_cached_settings(loader: Callable[[], Any]) -> Any:
    """Load Settings from cache when enabled, else call loader directly."""
    if not is_config_cache_enabled():
        return loader()
    return _cached_deep(SETTINGS_CACHE_KEY, _config_ttl(), loader)


def get_cached_bootstrap(
    loader: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Load global config classes, properties, links, and filters."""
    if not is_config_cache_enabled():
        return loader()
    result: dict[str, Any] = _cached_deep(
        BOOTSTRAP_CACHE_KEY, _config_ttl(), loader
    )
    return result


def get_cached_config_entities(
    language: str, preferred_language: str, loader: Callable[[], Any]
) -> Any:
    """Load localized ConfigEntity list with version-scoped cache key."""
    if not is_config_cache_enabled():
        return loader()
    version = get_config_cache_version()
    key = f"config_cache:entities:{version}:{language}:{preferred_language}"
    return _cached_deep(key, _config_ttl(), loader)


def get_cached_browse_entities(
    key_parts: tuple[Any, ...], loader: Callable[[], Any]
) -> Any:
    """Cache browse-list structures including None sentinel results."""
    if not is_browse_cache_enabled():
        return loader()
    backend = _get_cache_backend()
    if backend is None:
        return loader()
    raw_key = json.dumps(key_parts, sort_keys=True, default=str)
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:24]
    key = f"browse_entities:{get_browse_cache_version()}:{digest}"
    try:
        cached = backend.get(key)
    except Exception:
        cached = None
    if cached == _NONE_SENTINEL:
        return None
    if cached is not None:
        return copy.deepcopy(cached)
    value = loader()
    payload = _NONE_SENTINEL if value is None else copy.deepcopy(value)
    try:
        backend.set(key, payload, timeout=_browse_ttl())
    except Exception:
        if has_app_context():
            current_app.logger.warning(
                "Browse cache write failed for %s", key, exc_info=True
            )
    return value
