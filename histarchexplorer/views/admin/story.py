"""Chapter 2: Projects, stakeholders, publications, and story pages."""

from typing import Any

from flask import (
    Blueprint,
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

from histarchexplorer.api.api_access import ApiAccess
from histarchexplorer.database.admin import transaction, update_sort_order
from histarchexplorer.database.publications import (
    add_publication,
    delete_publication,
    get_all_projects,
    get_publications,
    link_publication_to_entities,
    update_publication,
)
from histarchexplorer.models.admin import Admin
from histarchexplorer.services.admin_files import is_valid_http_url
from histarchexplorer.utils.doi import fetch_doi_metadata
from histarchexplorer.utils.view_util import flatten_case_studies
from histarchexplorer.views.admin.common import (
    API_FETCH_ERRORS,
    check_manager_user,
    render_admin_page,
    resolve_legacy_url,
)

story_bp = Blueprint("admin_story", __name__)


def _project_tabs() -> list[dict[str, Any]]:
    return [
        {
            "label": _("main-project"),
            "target": "nav-main-project",
            "id": g.config_classes["main-project"],
        },
        {
            "label": _("projects"),
            "target": "nav-projects",
            "id": g.config_classes["project"],
        },
    ]


def _stakeholder_tabs() -> list[dict[str, Any]]:
    return [
        {
            "label": _("persons"),
            "target": "nav-persons",
            "id": g.config_classes["person"],
        },
        {
            "label": _("institutions"),
            "target": "nav-institutions",
            "id": g.config_classes["institution"],
        },
        {
            "label": _("attributes"),
            "target": "nav-attributes",
            "id": g.config_classes["attribute"],
        },
    ]


def _activate_subtab(
    tabs: list[dict[str, Any]], active_target: str | None
) -> None:
    matched = False
    for item in tabs:
        item["is_active"] = item["target"] == active_target
        if item["is_active"]:
            matched = True
    if not matched and tabs:
        tabs[0]["is_active"] = True


def _redirect_entity_tab(tab: str, entry: str | None = None) -> Response:
    if tab in {"nav-main-project", "nav-projects"}:
        params: dict[str, Any] = {"tab": tab}
        if entry:
            params["entry"] = entry
        return redirect(url_for("admin_story.projects", **params))
    if tab in {"nav-persons", "nav-institutions", "nav-attributes"}:
        params = {"tab": tab}
        if entry:
            params["entry"] = entry
        return redirect(url_for("admin_story.stakeholders", **params))
    legacy = resolve_legacy_url(tab, entry)
    return redirect(legacy or url_for("admin"))


def _load_case_study_children() -> list[dict[str, Any]]:
    try:
        return flatten_case_studies(ApiAccess.get_case_studies())
    except API_FETCH_ERRORS as exc:
        current_app.logger.error(
            "Error loading case studies from API: %s", exc
        )
        return []


@story_bp.route("/admin/story/projects")
@login_required
def projects() -> str:
    """Render main project and sub-projects management page."""
    check_manager_user()
    project_tabs = _project_tabs()
    active_tab = request.args.get("tab")
    entry = request.args.get("entry")
    _activate_subtab(project_tabs, active_tab)
    all_tabs = project_tabs + _stakeholder_tabs()
    admin_instance = Admin()
    return render_admin_page(
        "admin/pages/projects.html",
        "story_projects",
        admin_instance=admin_instance,
        project_tabs=project_tabs,
        tabs=project_tabs,
        processed_entities_by_tab=admin_instance.process_entities_by_tab(
            project_tabs, entry
        ),
        processed_links_by_entity=admin_instance.process_links_by_entity(),
        processed_properties_by_tab=admin_instance.process_properties_by_tab(
            all_tabs
        ),
        processed_roles=admin_instance.process_roles(),
        processed_target_nodes=admin_instance.process_target_nodes(),
        case_study_children=_load_case_study_children(),
        licenses=admin_instance.licenses,
        all_logos=admin_instance.logos_with_ids,
        all_team=admin_instance.teams_with_ids,
        all_assets=admin_instance.assets_with_ids,
        all_languages=current_app.config.get("LANGUAGES", {}),
        settings=g.settings,
    )


@story_bp.route("/admin/story/stakeholders")
@login_required
def stakeholders() -> str:
    """Render persons, institutions, and attributes management page."""
    check_manager_user()
    stakeholder_tabs = _stakeholder_tabs()
    active_tab = request.args.get("tab")
    entry = request.args.get("entry")
    _activate_subtab(stakeholder_tabs, active_tab)
    all_tabs = _project_tabs() + stakeholder_tabs
    admin_instance = Admin()
    return render_admin_page(
        "admin/pages/stakeholders.html",
        "story_stakeholders",
        admin_instance=admin_instance,
        stakeholder_tabs=stakeholder_tabs,
        tabs=stakeholder_tabs,
        processed_entities_by_tab=admin_instance.process_entities_by_tab(
            stakeholder_tabs, entry
        ),
        processed_links_by_entity=admin_instance.process_links_by_entity(),
        processed_properties_by_tab=admin_instance.process_properties_by_tab(
            all_tabs
        ),
        processed_roles=admin_instance.process_roles(),
        processed_target_nodes=admin_instance.process_target_nodes(),
        case_study_children=_load_case_study_children(),
        licenses=admin_instance.licenses,
        all_logos=admin_instance.logos_with_ids,
        all_team=admin_instance.teams_with_ids,
        all_assets=admin_instance.assets_with_ids,
        all_languages=current_app.config.get("LANGUAGES", {}),
        settings=g.settings,
    )


@story_bp.route("/admin/story/publications")
@login_required
def publications() -> str:
    """Render publications CRUD and DOI import page."""
    check_manager_user()
    admin_instance = Admin()
    return render_admin_page(
        "admin/pages/publications.html",
        "story_publications",
        all_publications=get_publications(),
        all_projects=get_all_projects(),
        all_assets=admin_instance.assets_with_ids,
        settings=g.settings,
    )


@story_bp.route("/admin/story/about")
@login_required
def about_placeholder() -> str:
    """Render narrative overview placeholder for the public About page."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/placeholder.html",
        "story_about",
        placeholder_heading=_("About page composition"),
        placeholder_body=_(
            "The public About page automatically combines your main project, "
            "sub-projects, team members, partner institutions, and their "
            "relationships."
        ),
        placeholder_actions=[
            {
                "label": _("Edit Projects"),
                "url": url_for("admin_story.projects"),
                "icon": "bi-folder2-open",
            },
            {
                "label": _("Edit Team & Partners"),
                "url": url_for("admin_story.stakeholders"),
                "icon": "bi-people",
            },
            {
                "label": _("Configure Menu Layout"),
                "url": url_for("admin_site.navigation"),
                "icon": "bi-list-check",
            },
        ],
    )


@story_bp.route("/admin/story/outcome")
@login_required
def outcome_placeholder() -> str:
    """Render status overview placeholder for the Outcome section."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/placeholder.html",
        "story_outcome",
        placeholder_heading=_("Outcome section"),
        placeholder_body=_(
            "Dedicated outcome controls will appear here. Meanwhile, you can "
            "enable or switch the Outcome page mode under Navigation & Menu."
        ),
        placeholder_actions=[
            {
                "label": _("Manage Menu Visibility"),
                "url": url_for("admin_site.navigation"),
                "icon": "bi-list-check",
            }
        ],
    )


def _extract_fields_from_request(
    fields: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract and validate fields from request.form based on config."""
    data: dict[str, Any] = {}
    for field in fields:
        key = field["key"]
        if field.get("translatable"):
            for lang_code in g.available_languages:
                lang_key = f"{key}_{lang_code}"
                if lang_key in request.form:
                    data[lang_key] = request.form.get(lang_key, "")
            if key in request.form:
                data[key] = request.form.get(key, "")
        elif field.get("type") == "select":
            raw_val = request.form.get(key, "")
            data[key] = int(raw_val) if raw_val.isdigit() else None
        elif field.get("type") == "url":
            url_val = request.form.get(key, "").strip()
            if url_val and not is_valid_http_url(url_val):
                raise ValueError(
                    _("Website URL must use http:// or https://.")
                )
            data[key] = url_val
        else:
            data[key] = request.form.get(key, "")
    return data


@story_bp.route("/admin/add_entry", methods=["POST"])
@login_required
def add_entry() -> Response:
    """Save a new config entity dynamically from category fields."""
    check_manager_user()
    category = request.form.get("category", "")
    if category not in g.config_classes_map:
        flash(_("Invalid category."), "danger")
        return redirect(url_for("admin_story.projects"))

    current_tab = f"nav-{category}"
    fields_for_category = g.admin_fields.get(current_tab, [])
    form_data: dict[str, Any] = {"category": category}
    try:
        form_data.update(_extract_fields_from_request(fields_for_category))
        new_id = Admin.add_entry(form_data)
        flash(_("Entry added successfully!"), "success")
        return _redirect_entity_tab(current_tab, f"{current_tab}{new_id}")
    except ValueError as exc:
        flash(str(exc), "danger")
    except Admin.TooManyMainProjects:
        flash(
            _(
                "Error adding entry %(name)s: Only one main project allowed",
                name=form_data.get("name", ""),
            ),
            "danger",
        )
    except Exception as exc:
        current_app.logger.error("Failed to add entry: %s", exc)
        flash(_("Error adding entry."), "danger")
    return _redirect_entity_tab(current_tab)


@story_bp.route("/admin/delete_entry/<int:id_>/<tab>", methods=["POST"])
@login_required
def delete_entry(id_: int, tab: str) -> Response:
    """Delete a non-main-project config entity."""
    check_manager_user()
    main_project_id = g.config_classes.get("main-project", 5)
    if Admin.get_config_class_by_id(id_) == main_project_id:
        flash(_("Main Project cannot be deleted"), "danger")
        return _redirect_entity_tab(tab)
    Admin.delete_entry(id_)
    flash(_("Entry deleted successfully!"), "success")
    return _redirect_entity_tab(tab)


@story_bp.route("/edit_entry", methods=["POST"])
@login_required
def edit_entry() -> Response:
    """Update an existing config entity dynamically from form fields."""
    check_manager_user()
    config_id = request.form.get("config_id", type=int)
    if config_id is None:
        flash(_("Configuration ID is required"), "danger")
        return redirect(url_for("admin_story.projects"))

    current_tab = request.form.get("current_tab", "")
    if not current_tab:
        class_id = Admin.get_config_class_by_id(config_id)
        class_to_target: dict[int | None, str] = {
            g.config_classes.get("main-project"): "nav-main-project",
            g.config_classes.get("project"): "nav-projects",
            g.config_classes.get("person"): "nav-persons",
            g.config_classes.get("institution"): "nav-institutions",
            g.config_classes.get("attribute"): "nav-attributes",
        }
        current_tab = class_to_target.get(class_id, "")

    fields_for_category = g.admin_fields.get(current_tab, [])
    form_data: dict[str, Any] = {"config_id": config_id}
    try:
        form_data.update(_extract_fields_from_request(fields_for_category))
        name = form_data.get("name", "")
        Admin.edit_entry(form_data)
        flash(_('"%(name)s" updated successfully', name=name), "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        current_app.logger.error("Entry update failed: %s", exc)
        flash(_("Error updating entry."), "danger")

    return _redirect_entity_tab(
        request.form.get("current_tab", current_tab),
        request.form.get("current_entry"),
    )


@story_bp.route("/admin/add_link/", methods=["POST"])
@login_required
def add_link() -> Response:
    """Add a relationship link between two config entities."""
    check_manager_user()
    try:
        params = {
            "domain": request.form.get("domain", type=int),
            "range": request.form.get("range", type=int),
            "prop": request.form.get("property", type=int),
            "role": request.form.get("role", default=0, type=int),
            "sortorder": Admin.check_sortorder(),
        }
        if all(
            v is not None
            for v in [params["domain"], params["range"], params["prop"]]
        ):
            Admin.add_link(params)
            flash(_("Link added successfully"), "success")
        else:
            raise ValueError("Missing required link parameters")
    except (ValueError, TypeError) as exc:
        current_app.logger.warning("Invalid link attempt: %s", exc)
        flash(_("Failed to add link: Invalid data provided"), "error")

    return _redirect_entity_tab(
        request.form.get("tab", ""), request.form.get("entry")
    )


@story_bp.route(
    "/admin/delete_link/<int:link_id>/<tab>/<entry>", methods=["POST"]
)
@login_required
def delete_link(link_id: int, tab: str, entry: str) -> Response:
    """Delete an entity relationship link."""
    check_manager_user()
    Admin.delete_link(link_id)
    flash(_("Link deleted successfully"), "success")
    return _redirect_entity_tab(tab, entry)


@story_bp.route("/sortlinks", methods=["POST"])
@login_required
def sort_links() -> tuple[Response, int] | Response:
    """Persist drag-and-drop order for entity links or base maps."""
    check_manager_user()
    try:
        data = request.get_json()
        if not data:
            return jsonify({"error": "No JSON data received"}), 400
        table = data.get("table")
        if table not in {"links", "maps"}:
            return jsonify({"error": f"Invalid table: {table}"}), 400
        criteria = data.get("criteria")
        if not isinstance(criteria, list):
            return jsonify({"error": "Criteria must be a list"}), 400
        update_sort_order(
            table,
            [
                {"order": int(row["order"]), "id": int(row["id"])}
                for row in criteria
            ],
        )
    except (ValueError, KeyError):
        return jsonify({"error": "Invalid data format."}), 400
    except Exception:
        current_app.logger.exception("Failed to update sort order")
        return jsonify({"error": "Database error occurred"}), 500
    return jsonify({"status": "ok"})


def _parse_publication_payload() -> tuple[dict[str, Any], list[int]]:
    data = request.form.to_dict()
    url = (data.get("url") or "").strip()
    if url and not is_valid_http_url(url):
        raise ValueError(_("Publication URL must use http:// or https://."))
    year_raw = (data.get("year") or "").strip()
    if year_raw:
        int(year_raw)
    file_raw = (data.get("file_id") or "").strip()
    if file_raw:
        int(file_raw)
    entity_ids = [int(i) for i in request.form.getlist("projects")]
    return data, entity_ids


@story_bp.route("/admin/add_publication", methods=["POST"])
@login_required
def add_pub() -> Response:
    """Create a new publication record and project links."""
    check_manager_user()
    try:
        data, entity_ids = _parse_publication_payload()
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("admin_story.publications"))

    try:
        with transaction():
            pub_id = add_publication(data)
            link_publication_to_entities(pub_id, entity_ids)
        flash(_("Publication added successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to add publication: %s", exc)
        flash(_("Error adding publication."), "danger")
    return redirect(url_for("admin_story.publications"))


@story_bp.route("/admin/edit_publication", methods=["POST"])
@login_required
def edit_pub() -> Response:
    """Update an existing publication record and linked projects."""
    check_manager_user()
    pub_id_str = request.form.get("id")
    if not pub_id_str:
        flash(_("No publication ID provided."), "danger")
        return redirect(url_for("admin_story.publications"))

    try:
        pub_id = int(pub_id_str)
        data, entity_ids = _parse_publication_payload()
    except ValueError:
        flash(_("Invalid publication input."), "danger")
        return redirect(url_for("admin_story.publications"))

    try:
        with transaction():
            update_publication(pub_id, data)
            link_publication_to_entities(pub_id, entity_ids)
        flash(_("Publication updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error(
            "Failed to update publication %s: %s", pub_id, exc
        )
        flash(_("Error updating publication."), "danger")
    return redirect(url_for("admin_story.publications"))


@story_bp.route("/admin/delete_publication/<int:pub_id>", methods=["POST"])
@login_required
def delete_pub(pub_id: int) -> Response:
    """Delete a publication record by ID."""
    check_manager_user()
    try:
        delete_publication(pub_id)
        flash(_("Publication deleted successfully."), "success")
    except Exception as exc:
        current_app.logger.error(
            "Failed to delete publication %s: %s", pub_id, exc
        )
        flash(_("Error deleting publication."), "danger")
    return redirect(url_for("admin_story.publications"))


@story_bp.route("/admin/import_doi", methods=["POST"])
@login_required
def import_doi() -> tuple[Response, int] | Response:
    """Fetch publication metadata from Crossref by DOI."""
    check_manager_user()
    doi = request.form.get("doi", "")
    metadata = fetch_doi_metadata(doi)
    if metadata:
        return jsonify(metadata)
    return jsonify({"error": _("Could not fetch metadata for this DOI.")}), 400


@story_bp.route("/admin/update_publication_types", methods=["POST"])
@login_required
def update_pub_types() -> Response:
    """Persist configured publication types."""
    check_manager_user()
    types_str = request.form.get("publication_types", "")
    types = [t.strip() for t in types_str.split(",") if t.strip()]
    g.settings.publication_types = types
    try:
        g.settings.save_to_db()
        flash(_("Publication types updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update publication types: %s", exc)
        flash(_("Error updating publication types"), "error")
    return redirect(url_for("admin_story.publications"))
