"""Modular admin Blueprint package with dashboard and legacy redirects."""

from typing import Any

from flask import Blueprint, Flask, abort, g, redirect, url_for
from flask_babel import gettext as _
from flask_login import login_required
from werkzeug import Response

from histarchexplorer.models.admin import Admin
from histarchexplorer.services.entity_cache import (
    entity_job,
    get_cache_statistics,
)
from histarchexplorer.services.vocabulary_cache import (
    get_vocabulary_cache_status,
)
from histarchexplorer.views.admin.common import (
    check_admin_user,
    check_manager_user,
    render_admin_page,
    resolve_legacy_url,
)
from histarchexplorer.views.admin.data import data_bp
from histarchexplorer.views.admin.media import media_bp
from histarchexplorer.views.admin.site import site_bp
from histarchexplorer.views.admin.story import story_bp
from histarchexplorer.views.admin.system import system_bp
from histarchexplorer.views.admin.uploads import register_upload_routes

admin_bp = Blueprint("admin_core", __name__)


def _build_readiness_checklist(
    summary: dict[str, Any],
) -> list[dict[str, Any]]:
    lang_count = len(getattr(g, "available_languages", {}))
    footer_count = len(getattr(g.settings, "footer_logos", []))
    nav_logo = bool(getattr(g.settings, "nav_logo", ""))
    pending_upgrades = list(getattr(g, "pending_upgrades", []))
    entity_status = entity_job().status()
    cache_warmed = entity_status.get("state") in {
        "completed",
        "partial",
        "running",
        "queued",
    }
    return [
        {
            "label": _("Main project configured"),
            "ok": summary["has_main_project"],
            "detail": (
                _("Ready")
                if summary["has_main_project"]
                else _("No main project entry yet")
            ),
            "url": url_for("admin_story.projects", tab="nav-main-project"),
        },
        {
            "label": _("Navbar logo selected"),
            "ok": nav_logo,
            "detail": (
                g.settings.nav_logo if nav_logo else _("Not configured")
            ),
            "url": url_for("admin_media.logos"),
        },
        {
            "label": _("Active portal languages"),
            "ok": lang_count >= 1,
            "detail": _("%(count)d active", count=lang_count),
            "url": url_for("admin_site.general"),
        },
        {
            "label": _("Footer partner logos"),
            "ok": footer_count > 0,
            "detail": (
                _("%(count)d selected", count=footer_count)
                if footer_count
                else _("None selected")
            ),
            "url": url_for("admin_site.footer"),
        },
        {
            "label": _("Entity cache status"),
            "ok": cache_warmed,
            "detail": str(entity_status.get("state", "idle")),
            "url": url_for("admin_system.cache_page"),
        },
        {
            "label": _("Database schema status"),
            "ok": not pending_upgrades,
            "detail": (
                _("Up to date")
                if not pending_upgrades
                else _(
                    "%(count)d upgrade(s) pending", count=len(pending_upgrades)
                )
            ),
            "url": url_for("admin_system.cache_page"),
        },
    ]


@admin_bp.route("/admin/")
@login_required
def dashboard() -> str:
    """Render the narrative portal overview dashboard."""
    check_manager_user()
    summary = Admin.get_dashboard_summary()
    chapter_stats = {
        "site": f"{summary['maps_count']} {_('maps')}",
        "story": (
            f"{summary['projects_count']} {_('projects')} · "
            f"{summary['publications_count']} {_('publications')}"
        ),
        "data": f"{summary['filters_count']} {_('filters')}",
        "media": (
            f"{summary['files_count']} {_('files')} · "
            f"{summary['licenses_count']} {_('licenses')}"
        ),
        "system": str(get_cache_statistics()["backend"].get("type", "Cache")),
    }
    return render_admin_page(
        "admin/dashboard.html",
        "dashboard",
        summary=summary,
        checklist=_build_readiness_checklist(summary),
        chapter_stats=chapter_stats,
        cache_statistics=get_cache_statistics(),
        entity_cache_status=entity_job().status(),
        vocabulary_cache_status=get_vocabulary_cache_status(),
    )


@admin_bp.route("/admin/<legacy_tab>")
@admin_bp.route("/admin/<legacy_tab>/<entry>")
@login_required
def legacy_redirect(legacy_tab: str, entry: str | None = None) -> Response:
    """Redirect known legacy /admin/<tab> URLs to the new Blueprint pages."""
    check_manager_user()
    target = resolve_legacy_url(legacy_tab, entry)
    if target is None:
        abort(404)
    return redirect(target)


def register_admin_blueprints(flask_app: Flask) -> None:
    """Register all modular admin Blueprints and compatibility aliases."""
    flask_app.register_blueprint(admin_bp)
    flask_app.register_blueprint(site_bp)
    flask_app.register_blueprint(story_bp)
    flask_app.register_blueprint(data_bp)
    flask_app.register_blueprint(media_bp)
    flask_app.register_blueprint(system_bp)
    register_upload_routes(flask_app)
    if "admin" not in flask_app.view_functions:
        flask_app.add_url_rule(
            "/admin/", endpoint="admin", view_func=dashboard
        )


__all__ = [
    "check_admin_user",
    "check_manager_user",
    "register_admin_blueprints",
]
