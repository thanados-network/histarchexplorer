"""Chapter 5: Cache warmup dashboard and admin-only database maintenance."""

import contextlib
import os
import subprocess
import threading
from collections.abc import Iterator
from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    request,
    url_for,
)
from flask_babel import gettext as _
from flask_login import login_required
from werkzeug import Response
from werkzeug.utils import secure_filename

from histarchexplorer import app, cache, reset_initial_sync
from histarchexplorer.api.api_access import ApiAccess
from histarchexplorer.database.settings import save_settings
from histarchexplorer.services.admin_database import (
    DatabaseOperationBusy,
    create_db_backup,
    reset_database,
    restore_db_backup,
)
from histarchexplorer.services.config_cache import invalidate_config_cache
from histarchexplorer.services.entity_cache import (
    MAX_AGE_DAYS_KEY,
    STATS_KEY,
    cancel_entity_warmup,
    entity_job,
    get_cache_statistics,
    start_entity_warmup,
)
from histarchexplorer.services.statistics import (
    get_landing_sites_geojson,
    get_landing_statistics,
)
from histarchexplorer.services.vocabulary_cache import (
    cancel_vocabulary_refresh,
    get_vocabulary_cache_status,
    start_vocabulary_refresh,
)
from histarchexplorer.views.admin.common import (
    check_admin_user,
    check_manager_user,
    render_admin_page,
)

system_bp = Blueprint("admin_system", __name__)
_SYSTEM_WARMUP_LOCK = threading.Lock()
_SYSTEM_WARMUP_ACTIVE = False


class _TempFileStream:
    """Stream a temporary file in chunks and delete it on close."""

    def __init__(self, filepath: str, chunk_size: int = 65536) -> None:
        self._filepath = filepath
        self._chunk_size = chunk_size
        self._handle: Any | None = open(filepath, "rb")  # noqa: SIM115

    def __iter__(self) -> Iterator[bytes]:
        return self

    def __next__(self) -> bytes:
        if self._handle is None:
            raise StopIteration
        chunk = self._handle.read(self._chunk_size)
        if not chunk:
            self.close()
            raise StopIteration
        return chunk

    def close(self) -> None:
        """Close the underlying handle and remove the temp file."""
        if self._handle is not None:
            try:
                self._handle.close()
            finally:
                self._handle = None
        if os.path.exists(self._filepath):
            with contextlib.suppress(OSError):
                os.remove(self._filepath)

    def __del__(self) -> None:
        self.close()


@system_bp.route("/admin/system/cache")
@login_required
def cache_page() -> str:
    """Render cache statistics and background warmup controls."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/cache.html",
        "system_cache",
        vocabulary_cache_status=get_vocabulary_cache_status(),
        entity_cache_status=entity_job().status(),
        cache_statistics=get_cache_statistics(),
    )


@system_bp.route("/admin/system/database")
@login_required
def database_page() -> str:
    """Render admin-only database backup, restore, and reset tools."""
    check_admin_user()
    return render_admin_page("admin/pages/database.html", "system_database")


@system_bp.route("/admin/cache-status")
@login_required
def cache_status() -> Response:
    """Return live job progress as JSON for the cache dashboard."""
    check_manager_user()
    return jsonify(
        entities=entity_job().status(),
        vocabulary=get_vocabulary_cache_status(),
    )


def trigger_cache_warmup(mode: str = "warm") -> None:
    """Start the detached entity warm-up and report the outcome."""
    check_manager_user()
    case_study_ids = list(getattr(g, "case_study_ids", None) or [])
    try:
        if start_entity_warmup(mode, case_study_ids):
            flash(_("Entity cache warm-up started in background."), "success")
        else:
            flash(_("An entity cache warm-up is already running."), "info")
    except Exception:
        current_app.logger.exception("Failed to start entity cache warm-up")
        flash(_("Could not start entity cache warm-up."), "danger")


def _warm_system_api_cache(
    case_study_ids: list[int], api_headers: dict[str, str]
) -> None:
    """Warm core OpenAtlas API caches outside or during test requests."""
    global _SYSTEM_WARMUP_ACTIVE
    try:
        with app.app_context():
            g.api_headers = api_headers
            for fn in (
                ApiAccess.get_type_tree,
                ApiAccess.get_case_studies,
                ApiAccess.get_files_of_entities,
                ApiAccess.get_map_overlays,
                ApiAccess.get_entities_count_by_case_studies,
            ):
                try:
                    fn()
                except Exception as exc:
                    app.logger.warning("API warmup failed for %s: %s", fn, exc)
            for case_study in case_study_ids:
                try:
                    ApiAccess.get_entities_count_by_case_studies(case_study)
                except Exception as exc:
                    app.logger.warning(
                        "Case study count warmup failed for %s: %s",
                        case_study,
                        exc,
                    )
    finally:
        with _SYSTEM_WARMUP_LOCK:
            _SYSTEM_WARMUP_ACTIVE = False


@system_bp.route("/admin/clear-cache", methods=["POST"])
@login_required
def clear_cache() -> Response:
    """Flush application cache entries."""
    check_manager_user()
    cache.clear()
    flash(_("cache cleared"), "success")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/warm-entity-cache", methods=["POST"])
@login_required
def warm_entity_cache() -> Response:
    """Cache all entities that are not cached yet."""
    trigger_cache_warmup("warm")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/refresh-stale-entities", methods=["POST"])
@login_required
def refresh_stale_entities() -> Response:
    """Refetch entities older than the maximum age and cache new ones."""
    trigger_cache_warmup("stale")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/refresh-entity-cache", methods=["POST"])
@login_required
def refresh_entity_cache() -> Response:
    """Refetch every entity regardless of its age."""
    trigger_cache_warmup("refresh")
    return redirect(url_for("admin_system.cache_page"))


def refresh_system_caches(
    case_study_ids: list[int],
    api_headers: dict[str, str],
    synchronous: bool = False,
) -> None:
    """Clear system caches and warm API caches synchronously or async."""
    global _SYSTEM_WARMUP_ACTIVE
    cache.delete_memoized(ApiAccess.get_type_tree)
    cache.delete_memoized(ApiAccess.get_case_studies)
    cache.delete_memoized(ApiAccess.get_files_of_entities)
    cache.delete_memoized(ApiAccess.get_map_overlays)
    cache.delete_memoized(ApiAccess.get_system_class_count)
    cache.delete_memoized(ApiAccess.get_subunits)
    cache.delete_memoized(get_landing_statistics)
    cache.delete_memoized(get_landing_sites_geojson)
    cache.delete(STATS_KEY)
    invalidate_config_cache()

    if synchronous:
        _warm_system_api_cache(case_study_ids, api_headers)
        return

    should_start = False
    with _SYSTEM_WARMUP_LOCK:
        if not _SYSTEM_WARMUP_ACTIVE:
            _SYSTEM_WARMUP_ACTIVE = True
            should_start = True
    if should_start:
        threading.Thread(
            target=_warm_system_api_cache,
            args=(case_study_ids, api_headers),
            daemon=True,
        ).start()


@system_bp.route("/admin/refresh-system-cache", methods=["POST"])
@login_required
def refresh_system_cache() -> Response:
    """Refresh general API caches and start full vocabulary preloading."""
    check_manager_user()
    case_study_ids = list(getattr(g, "case_study_ids", []))
    api_headers = dict(getattr(g, "api_headers", {}))
    refresh_system_caches(
        case_study_ids,
        api_headers,
        synchronous=bool(current_app.config.get("TESTING")),
    )

    flash(_("system cache refreshed"), "success")
    try:
        if start_vocabulary_refresh():
            flash(
                _("Vocabulary cache preload started in background."), "success"
            )
        else:
            flash(_("Vocabulary cache preload is already running."), "info")
    except Exception:
        current_app.logger.exception(
            "Failed to start vocabulary cache preload"
        )
        flash(_("Could not start vocabulary cache preload."), "danger")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/cancel-cache-job/<job_name>", methods=["POST"])
@login_required
def cancel_cache_job(job_name: str) -> Response:
    """Cancel an active entity or vocabulary background warmup job."""
    check_manager_user()
    handlers = {
        "entities": cancel_entity_warmup,
        "vocabulary": cancel_vocabulary_refresh,
    }
    handler = handlers.get(job_name)
    if handler is None:
        abort(404)
    if handler():
        flash(_("Background cache job cancelled."), "warning")
    else:
        flash(_("No active background job to cancel."), "info")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/update-cache-settings", methods=["POST"])
@login_required
def update_cache_settings() -> Response:
    """Persist configurable entity cache max age in days."""
    check_manager_user()
    raw_days = (request.form.get("entity_cache_max_age_days") or "").strip()
    try:
        days = int(raw_days)
    except ValueError:
        flash(_("Max age must be between 1 and 365 days."), "danger")
        return redirect(url_for("admin_system.cache_page"))
    if not 1 <= days <= 365:
        flash(_("Max age must be between 1 and 365 days."), "danger")
        return redirect(url_for("admin_system.cache_page"))

    save_settings("entity_cache_max_age_days", days)
    ttl = max(
        int(current_app.config.get("CACHE_DEFAULT_TIMEOUT", 0)),
        days * 86400 * 2,
    )
    cache.set(MAX_AGE_DAYS_KEY, days, timeout=ttl)
    cache.delete(STATS_KEY)
    flash(_("Cache settings updated."), "success")
    return redirect(url_for("admin_system.cache_page"))


@system_bp.route("/admin/backup_db", methods=["POST"])
@login_required
def backup_db() -> Response:
    """Download a PostgreSQL custom-format dump of schema tng."""
    check_admin_user()
    try:
        filepath, download_name = create_db_backup(current_app.config)
        safe_name = secure_filename(download_name) or "backup.dump"
        file_size = os.path.getsize(filepath)
        stream = _TempFileStream(filepath)
        response = Response(
            stream,
            mimetype="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_name}"',
                "Content-Length": str(file_size),
            },
        )
        response.call_on_close(stream.close)
        return response
    except DatabaseOperationBusy:
        flash(
            _(
                "Another database operation is currently running. "
                "Please try again shortly."
            ),
            "warning",
        )
    except subprocess.TimeoutExpired:
        current_app.logger.error("Database backup timed out.")
        flash(
            _("Database backup timed out. Check logs for details."), "danger"
        )
    except subprocess.CalledProcessError as exc:
        current_app.logger.error("Database backup failed: %s", exc.stderr)
        flash(_("Database backup failed. Check logs for details."), "danger")
    except Exception as exc:
        current_app.logger.error("Unexpected error during backup: %s", exc)
        flash(
            _("An unexpected error occurred. Check logs for details."),
            "danger",
        )
    return redirect(url_for("admin_system.database_page"))


def _warn_pending_migrations_after_restore() -> None:
    """Flash a warning if a restored dump requires SQL upgrades."""
    try:
        from install.upgrade import get_pending_migrations

        with g.db.cursor() as cur:
            pending = get_pending_migrations(cur)
        if pending:
            versions = ", ".join(pending)
            flash(
                _(
                    "Restored database has pending schema upgrades: "
                    "%(versions)s. Run install/upgrade.py.",
                    versions=versions,
                ),
                "warning",
            )
    except Exception as exc:
        current_app.logger.warning(
            "Post-restore migration check failed: %s", exc
        )


@system_bp.route("/admin/restore_db", methods=["POST"])
@login_required
def restore_db() -> Response:
    """Restore schema tng atomically from an uploaded .dump archive."""
    check_admin_user()
    if "sql_file" not in request.files:
        flash(_("No file part"), "danger")
        return redirect(url_for("admin_system.database_page"))

    file = request.files["sql_file"]
    if not file.filename:
        flash(_("No selected file"), "danger")
        return redirect(url_for("admin_system.database_page"))

    try:
        restore_db_backup(file, current_app.config)
        cache.clear()
        invalidate_config_cache()
        reset_initial_sync()
        _warn_pending_migrations_after_restore()
        flash(_("Database restored successfully."), "success")
    except DatabaseOperationBusy:
        flash(
            _(
                "Another database operation is currently running. "
                "Please try again shortly."
            ),
            "warning",
        )
    except ValueError as exc:
        current_app.logger.warning("Rejected database restore: %s", exc)
        flash(
            _("Invalid dump file. Please upload a valid .dump backup."),
            "danger",
        )
    except subprocess.TimeoutExpired:
        current_app.logger.error("Database restore timed out.")
        flash(
            _("Database restore timed out. Check logs for details."), "danger"
        )
    except subprocess.CalledProcessError as exc:
        current_app.logger.error("Database restore failed: %s", exc.stderr)
        flash(_("Database restore failed. Check logs for details."), "danger")
    except Exception as exc:
        current_app.logger.error("Unexpected error during restore: %s", exc)
        flash(
            _("An unexpected error occurred. Check logs for details."),
            "danger",
        )
    return redirect(url_for("admin_system.database_page"))


def make_reset() -> None:
    """Reset the database when DEBUG or TESTING mode is active."""
    if not current_app.config.get("DEBUG") and not current_app.config.get(
        "TESTING"
    ):
        current_app.logger.warning(
            "Attempted to reset database outside of DEBUG/TESTING mode."
        )
        return
    reset_database(current_app.root_path, current_app.config)
    cache.clear()
    invalidate_config_cache()
    reset_initial_sync()


@system_bp.route("/reset", methods=["POST"])
@login_required
def reset() -> Response:
    """Reset database endpoint guarded by admin role and DEBUG/TESTING."""
    check_admin_user()
    if not current_app.config.get("DEBUG") and not current_app.config.get(
        "TESTING"
    ):
        flash(_("Reset is only allowed in debug or testing mode."), "danger")
        return redirect(url_for("admin_system.database_page"))
    try:
        make_reset()
        flash(_("reset database"), "info")
    except DatabaseOperationBusy:
        flash(
            _(
                "Another database operation is currently running. "
                "Please try again shortly."
            ),
            "warning",
        )
    except subprocess.TimeoutExpired:
        current_app.logger.error("Database reset timed out.")
        flash(_("Database reset timed out. Check logs for details."), "danger")
    except subprocess.CalledProcessError as exc:
        current_app.logger.error("Database reset failed: %s", exc.stderr)
        flash(_("Database reset failed. Check logs for details."), "danger")
    return redirect(url_for("admin_system.database_page"))
