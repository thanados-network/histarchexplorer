"""Shared guards, navigation registry, and rendering helpers for admin."""

from typing import Any

from flask import abort, flash, render_template, url_for
from flask_babel import lazy_gettext as _l
from flask_login import current_user
from requests import RequestException

from histarchexplorer.forms.admin import FileLicenseForm

API_FETCH_ERRORS = (RequestException, ValueError)


def check_manager_user() -> None:
    """Abort with 403 unless the current user is admin or manager."""
    if current_user.group not in ["admin", "manager"]:
        abort(403)


def check_admin_user() -> None:
    """Abort with 403 unless the current user has the admin role."""
    if current_user.group != "admin":
        abort(403)


def flash_form_errors(form: Any) -> None:
    """Flash WTForms validation errors using field labels."""
    for field, errors in form.errors.items():
        for error in errors:
            flash(f"{getattr(form, field).label.text}: {error}", "danger")


def build_file_license_form(licenses: list[dict[str, Any]]) -> FileLicenseForm:
    """Build a FileLicenseForm populated with current license choices."""
    form = FileLicenseForm()
    form.license_id.choices = [(lic["id"], lic["label"]) for lic in licenses]
    form.license_id.choices.insert(0, (0, _l("Select License...")))
    return form


ADMIN_CHAPTERS: list[dict[str, Any]] = [
    {
        "id": "site",
        "number": "1",
        "title": _l("Appearance & Navigation"),
        "description": _l(
            "Define languages, access control, landing page, base maps, "
            "menu structure, and legal footer."
        ),
        "icon": "bi-window-desktop",
        "is_system": False,
        "items": [
            {
                "id": "site_general",
                "endpoint": "admin_site.general",
                "label": _l("General Settings"),
                "icon": "bi-sliders",
                "intro": _l(
                    "Configure site languages, theme defaults, and whether "
                    "visitors must log in before browsing."
                ),
                "live_endpoint": "index",
                "live_label": _l("Open portal"),
            },
            {
                "id": "site_start_page",
                "endpoint": "admin_site.start_page",
                "label": _l("Start Page & Maps"),
                "icon": "bi-house-gear",
                "intro": _l(
                    "Choose how the landing page introduces the portal and "
                    "manage the available base map layers."
                ),
                "live_endpoint": "index",
                "live_label": _l("View start page"),
            },
            {
                "id": "site_navigation",
                "endpoint": "admin_site.navigation",
                "label": _l("Navigation & Menu"),
                "icon": "bi-list-check",
                "intro": _l(
                    "Show or hide top-level portal sections and select "
                    "whether they use default or individual layouts."
                ),
                "live_endpoint": "index",
                "live_label": _l("View navigation"),
            },
            {
                "id": "site_footer",
                "endpoint": "admin_site.footer",
                "label": _l("Footer"),
                "icon": "bi-layout-text-window-reverse",
                "intro": _l(
                    "Select and order the partner and institution logos "
                    "shown in the public footer."
                ),
                "live_endpoint": "index",
                "live_label": _l("View footer"),
            },
            {
                "id": "site_legal",
                "endpoint": "admin_site.legal_notice",
                "label": _l("Legal Notice"),
                "icon": "bi-shield-check",
                "intro": _l(
                    "Maintain the multilingual legal notice and imprint "
                    "text for all active languages."
                ),
                "live_endpoint": None,
            },
        ],
    },
    {
        "id": "story",
        "number": "2",
        "title": _l("Project Story & Team"),
        "description": _l(
            "Curate the main project, sub-projects, team members, partner "
            "institutions, and scholarly publications."
        ),
        "icon": "bi-journal-richtext",
        "is_system": False,
        "items": [
            {
                "id": "story_projects",
                "endpoint": "admin_story.projects",
                "label": _l("Projects"),
                "icon": "bi-folder2-open",
                "intro": _l(
                    "Describe the main research project and its sub-projects "
                    "and connect them to case studies."
                ),
                "live_endpoint": "about",
                "live_label": _l("View About page"),
            },
            {
                "id": "story_stakeholders",
                "endpoint": "admin_story.stakeholders",
                "label": _l("Team & Partners"),
                "icon": "bi-people",
                "intro": _l(
                    "Manage people, partner institutions, and roles that "
                    "appear in your project narrative."
                ),
                "live_endpoint": "about",
                "live_label": _l("View About page"),
            },
            {
                "id": "story_publications",
                "endpoint": "admin_story.publications",
                "label": _l("Publications"),
                "icon": "bi-book",
                "intro": _l(
                    "Add scholarly publications, import metadata via DOI, "
                    "and link them to projects and PDFs."
                ),
                "live_endpoint": "publications",
                "live_label": _l("View Publications"),
            },
            {
                "id": "story_about",
                "endpoint": "admin_story.about_placeholder",
                "label": _l("About Page"),
                "icon": "bi-info-circle",
                "intro": _l(
                    "Overview of how the About page composes project, team, "
                    "and partner entries."
                ),
                "live_endpoint": "about",
                "live_label": _l("View About page"),
            },
            {
                "id": "story_outcome",
                "endpoint": "admin_story.outcome_placeholder",
                "label": _l("Outcome"),
                "icon": "bi-graph-up-arrow",
                "intro": _l(
                    "Status and navigation shortcuts for the Outcome portal "
                    "section."
                ),
                "live_endpoint": "outcome",
                "live_label": _l("View Outcome page"),
            },
        ],
    },
    {
        "id": "data",
        "number": "3",
        "title": _l("Data & Discovery"),
        "description": _l(
            "Control which OpenAtlas classes, colors, filters, vocabularies, "
            "and external identifiers visitors explore."
        ),
        "icon": "bi-compass",
        "is_system": False,
        "items": [
            {
                "id": "data_visibility",
                "endpoint": "admin_data.visibility",
                "label": _l("Visibility"),
                "icon": "bi-eye",
                "intro": _l(
                    "Choose which OpenAtlas classes, types, and entity IDs "
                    "are shown or hidden publicly."
                ),
                "live_endpoint": "entities",
                "live_label": _l("Browse entities"),
            },
            {
                "id": "data_colors",
                "endpoint": "admin_data.colors",
                "label": _l("Class Colors"),
                "icon": "bi-palette",
                "intro": _l(
                    "Assign colors to entity groups and maintain the "
                    "shared portal palette."
                ),
                "live_endpoint": "entities",
                "live_label": _l("Browse entities"),
            },
            {
                "id": "data_divisions",
                "endpoint": "admin_data.type_divisions",
                "label": _l("Type Divisions"),
                "icon": "bi-diagram-3",
                "intro": _l(
                    "Group OpenAtlas type hierarchies into labelled thematic "
                    "divisions with custom icons."
                ),
                "live_endpoint": "entities",
                "live_label": _l("Browse entities"),
            },
            {
                "id": "data_filters",
                "endpoint": "admin_data.filters",
                "label": _l("Predefined Filters"),
                "icon": "bi-funnel",
                "intro": _l(
                    "Build curated filter cards for the landing page and "
                    "entity exploration views."
                ),
                "live_endpoint": "entities",
                "live_label": _l("Browse entities"),
            },
            {
                "id": "data_vocabulary",
                "endpoint": "admin_data.vocabulary",
                "label": _l("Vocabulary"),
                "icon": "bi-diagram-2",
                "intro": _l(
                    "Customize the vocabulary page heading and include or "
                    "exclude hierarchy roots."
                ),
                "live_endpoint": "vocabulary",
                "live_label": _l("View Vocabulary"),
            },
            {
                "id": "data_identifiers",
                "endpoint": "admin_data.identifiers",
                "label": _l("External Identifiers"),
                "icon": "bi-link-45deg",
                "intro": _l(
                    "Configure icons and descriptions for synced OpenAtlas "
                    "reference systems."
                ),
                "live_endpoint": "entities",
                "live_label": _l("Browse entities"),
            },
            {
                "id": "data_search",
                "endpoint": "admin_data.search_placeholder",
                "label": _l("Search"),
                "icon": "bi-search",
                "intro": _l(
                    "Overview of search discovery settings and quick links "
                    "to related filters."
                ),
                "live_endpoint": "search",
                "live_label": _l("Open Search"),
            },
        ],
    },
    {
        "id": "media",
        "number": "4",
        "title": _l("Media Library & Rights"),
        "description": _l(
            "Upload and organize logos, icons, team portraits, publication "
            "assets, and license attributions."
        ),
        "icon": "bi-images",
        "is_system": False,
        "items": [
            {
                "id": "media_logos",
                "endpoint": "admin_media.logos",
                "label": _l("Logos & Favicon"),
                "icon": "bi-badge-tm",
                "intro": _l(
                    "Upload partner and portal logos, choose the navbar "
                    "logo, and generate the browser favicon."
                ),
                "live_endpoint": None,
            },
            {
                "id": "media_icons",
                "endpoint": "admin_media.icons",
                "label": _l("Icons"),
                "icon": "bi-stars",
                "intro": _l(
                    "Upload SVG or raster icons used by type divisions, "
                    "filters, and external identifiers."
                ),
                "live_endpoint": None,
            },
            {
                "id": "media_team",
                "endpoint": "admin_media.team",
                "label": _l("Team Images"),
                "icon": "bi-person-bounding-box",
                "intro": _l(
                    "Upload and license portrait images linked to team "
                    "member profiles."
                ),
                "live_endpoint": "about",
                "live_label": _l("View About page"),
            },
            {
                "id": "media_assets",
                "endpoint": "admin_media.assets",
                "label": _l("Assets"),
                "icon": "bi-file-earmark-richtext",
                "intro": _l(
                    "Manage downloadable PDFs, datasets, and background "
                    "images for pages and publications."
                ),
                "live_endpoint": None,
            },
            {
                "id": "media_licenses",
                "endpoint": "admin_media.licenses",
                "label": _l("Licenses"),
                "icon": "bi-award",
                "intro": _l(
                    "Register SPDX licenses and rights statements that can "
                    "be assigned to media and entries."
                ),
                "live_endpoint": None,
            },
        ],
    },
    {
        "id": "system",
        "number": "5",
        "title": _l("System & Operations"),
        "description": _l(
            "Monitor OpenAtlas cache warming and perform administrative "
            "database backups or restores."
        ),
        "icon": "bi-cpu",
        "is_system": True,
        "items": [
            {
                "id": "system_cache",
                "endpoint": "admin_system.cache_page",
                "label": _l("Cache & Warmup"),
                "icon": "bi-lightning-charge",
                "intro": _l(
                    "Inspect cached OpenAtlas entities and vocabularies or "
                    "start background refresh jobs."
                ),
                "live_endpoint": None,
            },
            {
                "id": "system_database",
                "endpoint": "admin_system.database_page",
                "label": _l("Database"),
                "icon": "bi-database-gear",
                "intro": _l(
                    "Download schema backups or restore a PostgreSQL custom "
                    "dump (admin role required)."
                ),
                "live_endpoint": None,
                "admin_only": True,
            },
        ],
    },
]

LEGACY_TAB_REDIRECTS: dict[str, tuple[str, dict[str, str]]] = {
    "general": ("admin_site.general", {}),
    "sidebar-general": ("admin_site.general", {}),
    "sidebar-general-settings-group": ("admin_site.general", {}),
    "sidebar-index-page-options": ("admin_site.start_page", {}),
    "maps": ("admin_site.start_page", {"subtab": "maps"}),
    "sidebar-maps": ("admin_site.start_page", {"subtab": "maps"}),
    "sidebar-content-group": ("admin_site.navigation", {}),
    "sidebar-menu-management": ("admin_site.navigation", {}),
    "sidebar-footer-content": ("admin_site.footer", {}),
    "sidebar-legal-notice": ("admin_site.legal_notice", {}),
    "projects": ("admin_story.projects", {}),
    "sidebar-projects-content": ("admin_story.projects", {}),
    "nav-main-project": ("admin_story.projects", {"tab": "nav-main-project"}),
    "nav-projects": ("admin_story.projects", {"tab": "nav-projects"}),
    "team": ("admin_story.stakeholders", {}),
    "sidebar-stakeholders-content": ("admin_story.stakeholders", {}),
    "nav-persons": ("admin_story.stakeholders", {"tab": "nav-persons"}),
    "nav-institutions": (
        "admin_story.stakeholders",
        {"tab": "nav-institutions"},
    ),
    "nav-attributes": ("admin_story.stakeholders", {"tab": "nav-attributes"}),
    "sidebar-about-content": ("admin_story.about_placeholder", {}),
    "sidebar-outcome": ("admin_story.outcome_placeholder", {}),
    "sidebar-about-publications": ("admin_story.publications", {}),
    "sidebar-publications": ("admin_story.publications", {}),
    "sidebar-visibility-settings": ("admin_data.visibility", {}),
    "sidebar-class-visibility": ("admin_data.visibility", {}),
    "sidebar-case-studies": ("admin_data.visibility", {}),
    "sidebar-colors": ("admin_data.colors", {}),
    "sidebar-type-divisions": ("admin_data.type_divisions", {}),
    "sidebar-predefined-filters": ("admin_data.filters", {}),
    "sidebar-vocabulary-settings": ("admin_data.vocabulary", {}),
    "sidebar-external-identifiers": ("admin_data.identifiers", {}),
    "sidebar-search-content": ("admin_data.search_placeholder", {}),
    "sidebar-file-management-group": ("admin_media.logos", {}),
    "sidebar-logo-management": ("admin_media.logos", {}),
    "sidebar-icon-management": ("admin_media.icons", {}),
    "sidebar-team": ("admin_media.team", {}),
    "sidebar-team-management": ("admin_media.team", {}),
    "assets": ("admin_media.assets", {}),
    "sidebar-assets": ("admin_media.assets", {}),
    "sidebar-licenses": ("admin_media.licenses", {}),
    "system": ("admin_system.cache_page", {}),
    "sidebar-system": ("admin_system.cache_page", {}),
    "sidebar-cache-options": ("admin_system.cache_page", {}),
    "sidebar-database": ("admin_system.database_page", {}),
}


def resolve_legacy_url(tab: str, entry: str | None = None) -> str | None:
    """Resolve an old /admin/<tab> identifier to its Blueprint URL."""
    target = LEGACY_TAB_REDIRECTS.get(tab)
    if target is None:
        return None
    endpoint, params = target
    merged: dict[str, Any] = dict(params)
    if entry:
        merged["entry"] = entry
    return url_for(endpoint, **merged)


def get_visible_chapters() -> list[dict[str, Any]]:
    """Return navigation chapters filtered by the current user role."""
    is_admin = getattr(current_user, "group", None) == "admin"
    visible: list[dict[str, Any]] = []
    for chapter in ADMIN_CHAPTERS:
        items = [
            item
            for item in chapter["items"]
            if not item.get("admin_only") or is_admin
        ]
        if items:
            visible.append({**chapter, "items": items})
    return visible


def _find_page_meta(
    chapters: list[dict[str, Any]], active_page: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    for chapter in chapters:
        for item in chapter["items"]:
            if item["id"] == active_page:
                live_ep = item.get("live_endpoint")
                live_url = url_for(live_ep) if live_ep else None
                return chapter, {
                    **item,
                    "live_url": live_url,
                    "chapter_title": chapter["title"],
                    "chapter_number": chapter["number"],
                }
    return None, {
        "id": "dashboard",
        "title": _l("Portal Overview"),
        "label": _l("Overview"),
        "icon": "bi-speedometer2",
        "intro": _l(
            "Check portal readiness and jump into the editorial or technical "
            "sections below."
        ),
        "live_url": url_for("index"),
        "live_label": _l("Open portal"),
        "chapter_title": None,
        "chapter_number": None,
    }


def render_admin_page(template: str, active_page: str, **context: Any) -> str:
    """Render an admin template with shared navigation and narrative meta."""
    chapters = get_visible_chapters()
    active_chapter, page_meta = _find_page_meta(chapters, active_page)
    return render_template(
        template,
        admin_chapters=chapters,
        active_page=active_page,
        active_chapter=active_chapter,
        page_meta=page_meta,
        **context,
    )
