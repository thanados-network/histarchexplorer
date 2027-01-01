"""Chapter 3: Visibility, colors, type divisions, filters, and identifiers."""

import json
import re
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

from histarchexplorer import get_openatlas_cursor
from histarchexplorer.api.api_access import ApiAccess
from histarchexplorer.database.admin import (
    add_predefined_filter,
    delete_predefined_filter,
    update_predefined_filter,
    update_predefined_filter_order,
)
from histarchexplorer.database.publications import get_all_projects
from histarchexplorer.database.settings import save_settings
from histarchexplorer.models.admin import Admin
from histarchexplorer.models.settings import (
    parse_vocabulary_ids,
    validate_vocabulary_filters,
)
from histarchexplorer.services.admin_files import (
    is_valid_hex_color,
    sanitize_icon_value,
)
from histarchexplorer.utils.view_util import flatten_case_studies
from histarchexplorer.views.admin.common import (
    API_FETCH_ERRORS,
    check_manager_user,
    render_admin_page,
)

data_bp = Blueprint("admin_data", __name__)


def _sync_external_identifiers() -> None:
    """Synchronize external reference systems from OpenAtlas."""
    try:
        before_sync = json.dumps(
            g.settings.external_identifiers, sort_keys=True
        )
        api_res = ApiAccess.get_table_rows(
            classes=["reference_system"], table_columns=["name", "description"]
        )

        cursor = get_openatlas_cursor()
        cursor.execute(
            """
            SELECT entity_id, resolver_url, website_url
            FROM web.reference_system"""
        )
        db_rows = cursor.fetchall()
        url_lookup = {
            str(r["entity_id"]): {
                "resolver_url": r["resolver_url"],
                "website_url": r["website_url"],
            }
            for r in db_rows
        }

        oa_ids = set()
        for row in api_res.get("results", []):
            checkbox_str, name, _desc = row[0], row[1], row[2]
            match = re.search(r'value="(\d+)"', checkbox_str)
            if match:
                sys_id = match.group(1)
                oa_ids.add(sys_id)
                urls = url_lookup.get(sys_id, {})
                entry = g.settings.external_identifiers.get(sys_id)
                if entry is None:
                    g.settings.external_identifiers[sys_id] = {
                        "name": name,
                        "resolver_url": urls.get("resolver_url") or "",
                        "website_url": urls.get("website_url") or "",
                        "description": "",
                        "disabled": False,
                        "icon_type": "",
                        "icon_value": "",
                        "is_missing": False,
                    }
                else:
                    entry.update(
                        {
                            "name": name,
                            "resolver_url": urls.get("resolver_url") or "",
                            "website_url": urls.get("website_url") or "",
                            "is_missing": False,
                        }
                    )

        for sys_id in list(g.settings.external_identifiers.keys()):
            if sys_id not in oa_ids:
                g.settings.external_identifiers[sys_id]["is_missing"] = True

        after_sync = json.dumps(
            g.settings.external_identifiers, sort_keys=True
        )
        if after_sync != before_sync:
            save_settings(
                "external_identifiers", g.settings.external_identifiers
            )
    except Exception as exc:
        current_app.logger.error(
            "Failed to sync external identifiers: %s", exc
        )


@data_bp.route("/admin/data/visibility")
@login_required
def visibility() -> str:
    """Render class, type, and ID visibility settings."""
    check_manager_user()
    raw_counts: dict[str, int] = {}
    try:
        raw_counts = ApiAccess.get_entities_count_by_case_studies()
    except API_FETCH_ERRORS as exc:
        current_app.logger.error(
            "Error loading class counts from API: %s", exc
        )
    skip = current_app.config["CLASSES_TO_SKIP"]
    return render_admin_page(
        "admin/pages/visibility.html",
        "data_visibility",
        class_items={k: v for k, v in raw_counts.items() if k not in skip},
        shown_classes=g.settings.shown_classes,
        hidden_classes=g.settings.hidden_classes,
        settings=g.settings,
    )


@data_bp.route("/admin/data/colors")
@login_required
def colors() -> str:
    """Render entity color assignment and palette editor."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/colors.html", "data_colors", settings=g.settings
    )


@data_bp.route("/admin/data/type-divisions")
@login_required
def type_divisions() -> str:
    """Render type divisions editor with icon picker."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/type_divisions.html",
        "data_divisions",
        admin_instance=Admin(),
        settings=g.settings,
    )


@data_bp.route("/admin/data/filters")
@login_required
def filters() -> str:
    """Render predefined filter cards and ordering editor."""
    check_manager_user()
    case_study_children: list[dict[str, Any]] = []
    try:
        case_study_children = flatten_case_studies(
            ApiAccess.get_case_studies()
        )
    except API_FETCH_ERRORS as exc:
        current_app.logger.error(
            "Error loading case studies from API: %s", exc
        )
    return render_admin_page(
        "admin/pages/predefined_filters.html",
        "data_filters",
        admin_instance=Admin(),
        all_projects=get_all_projects(),
        case_study_children=case_study_children,
        all_languages=current_app.config.get("LANGUAGES", {}),
        settings=g.settings,
    )


@data_bp.route("/admin/data/vocabulary")
@login_required
def vocabulary() -> str:
    """Render vocabulary title and root filter configuration."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/vocabulary.html", "data_vocabulary", settings=g.settings
    )


@data_bp.route("/admin/data/identifiers")
@login_required
def identifiers() -> str:
    """Sync and render external reference system settings."""
    check_manager_user()
    _sync_external_identifiers()
    return render_admin_page(
        "admin/pages/external_identifiers.html",
        "data_identifiers",
        admin_instance=Admin(),
        settings=g.settings,
    )


@data_bp.route("/admin/data/search")
@login_required
def search_placeholder() -> str:
    """Render placeholder guidance page for Search settings."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/placeholder.html",
        "data_search",
        placeholder_heading=_("Search discovery configuration"),
        placeholder_body=_(
            "Public search uses your configured visibility filters and "
            "predefined filter cards. Adjust those sections directly below."
        ),
        placeholder_actions=[
            {
                "label": _("Predefined Filters"),
                "url": url_for("admin_data.filters"),
                "icon": "bi-funnel",
            },
            {
                "label": _("Visibility Settings"),
                "url": url_for("admin_data.visibility"),
                "icon": "bi-eye",
            },
            {
                "label": _("Manage Menu Layout"),
                "url": url_for("admin_site.navigation"),
                "icon": "bi-list-check",
            },
        ],
    )


def _predefined_filter_data() -> dict[str, str | None]:
    """Validate and serialize a predefined-filter form submission."""
    type_ids = request.form.get("type_ids", "").strip()
    if type_ids:
        try:
            type_ids_list = [
                int(value.strip()) for value in type_ids.split(",")
            ]
        except ValueError as error:
            raise ValueError(
                _("Type IDs must be comma-separated integers.")
            ) from error
    else:
        type_ids_list = []

    try:
        case_study_ids = [
            int(value) for value in request.form.getlist("case_study_ids")
        ]
    except ValueError as error:
        raise ValueError(_("Case study IDs must be integers.")) from error

    date_keys = ("begin_from", "begin_to", "end_from", "end_to")
    parameters: dict[str, object] = {
        "case_study_ids": case_study_ids,
        "type_ids": type_ids_list,
        "include_subtypes": request.form.get("include_subtypes") == "on",
        "classes": request.form.getlist("classes"),
        "include_no_begin": request.form.get("include_no_begin") == "on",
        "include_no_end": request.form.get("include_no_end") == "on",
    }
    for key in date_keys:
        value = request.form.get(key, "").strip()
        if value:
            if not re.fullmatch(r"-?\d{4,}-\d{2}-\d{2}", value):
                raise ValueError(_("Dates must use the YYYY-MM-DD format."))
            parameters[key] = value

    label = {
        language: request.form.get(f"label_{language}", "").strip()
        for language in g.available_languages
    }
    description = {
        language: request.form.get(f"description_{language}", "").strip()
        for language in g.available_languages
    }
    if not any(label.values()):
        raise ValueError(_("A label is required in at least one language."))

    icon_type = request.form.get("icon_type", "")
    icon_value = sanitize_icon_value(
        request.form.get("icon_value", ""), icon_type
    )
    icon = None
    if icon_type == "css" and icon_value:
        icon = {"type": "css", "value": icon_value}
    elif icon_type == "img" and icon_value:
        icon = {"type": "img", "value": icon_value}
    return {
        "label": json.dumps(
            {key: value for key, value in label.items() if value}
        ),
        "description": json.dumps(
            {key: value for key, value in description.items() if value}
        ),
        "icon": json.dumps(icon) if icon else None,
        "tabs": json.dumps(request.form.getlist("tabs")),
        "filter_parameters": json.dumps(parameters),
    }


@data_bp.route("/admin/update_class_visibility", methods=["POST"])
@login_required
def update_class_visibility() -> Response:
    """Persist shown/hidden OpenAtlas classes, types, and entity IDs."""
    check_manager_user()
    g.settings.shown_classes = request.form.getlist("shown_classes")
    g.settings.hidden_classes = request.form.getlist("hidden_classes")

    def parse_ids(name: str) -> list[int]:
        raw = request.form.get(name, "")
        if not raw:
            return []
        res = []
        for item in raw.split(","):
            val = item.strip()
            if val:
                if not val.isdigit():
                    raise ValueError(val)
                res.append(int(val))
        return res

    try:
        g.settings.shown_types = parse_ids("shown_types")
        g.settings.hidden_types = parse_ids("hidden_types")
        g.settings.shown_ids = parse_ids("shown_ids")
        g.settings.hidden_ids = parse_ids("hidden_ids")
    except ValueError:
        flash(
            _("Invalid ID format. Please use comma-separated integers."),
            "danger",
        )
        return redirect(url_for("admin_data.visibility"))

    try:
        g.settings.save_to_db()
        flash(_("Class visibility updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update class visibility: %s", exc)
        flash(_("Error updating class visibility settings."), "danger")
    return redirect(url_for("admin_data.visibility"))


@data_bp.route("/admin/update_entity_colors", methods=["POST"])
@login_required
def update_entity_colors() -> Response:
    """Validate HEX codes and save class colors."""
    check_manager_user()
    entity_colors = {}
    for key, value in request.form.items():
        if key.startswith("entity_colors-"):
            entity_type = key.split("-", 1)[1]
            if not is_valid_hex_color(value):
                flash(_("Invalid HEX code."), "danger")
                return redirect(url_for("admin_data.colors"))
            entity_colors[entity_type] = value.strip()
    g.settings.entity_colors = entity_colors
    try:
        g.settings.save_to_db()
        flash(_("Entity colors updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update entity colors: %s", exc)
        flash(_("Error updating entity colors"), "error")
    return redirect(url_for("admin_data.colors"))


@data_bp.route("/admin/add_available_color", methods=["POST"])
@login_required
def add_available_color() -> Response:
    """Add a HEX color to the available admin palette."""
    check_manager_user()
    new_color = request.form.get("new_color")
    if new_color and is_valid_hex_color(new_color):
        if new_color not in g.settings.available_colors:
            g.settings.available_colors.append(new_color)
            try:
                g.settings.save_to_db()
                flash(_("Color added successfully."), "success")
            except Exception as exc:
                current_app.logger.error("Failed to add color: %s", exc)
                flash(_("Error adding color"), "error")
        else:
            flash(_("Color already exists."), "warning")
    else:
        flash(_("Invalid HEX code."), "danger")
    return redirect(url_for("admin_data.colors"))


@data_bp.route("/admin/delete_available_color", methods=["POST"])
@login_required
def delete_available_color() -> Response:
    """Remove a HEX color from the available admin palette."""
    check_manager_user()
    color_to_delete = request.form.get("color_to_delete")
    if color_to_delete in g.settings.available_colors:
        g.settings.available_colors.remove(color_to_delete)
        try:
            g.settings.save_to_db()
            flash(_("Color deleted successfully."), "success")
        except Exception as exc:
            current_app.logger.error("Failed to delete color: %s", exc)
            flash(_("Error deleting color"), "error")
    return redirect(url_for("admin_data.colors"))


@data_bp.route("/admin/update_type_divisions", methods=["POST"])
@login_required
def update_type_divisions() -> Response:
    """Save thematic type division mappings and icons."""
    check_manager_user()
    new_type_divisions = {}
    indices = {
        key.split("_")[-1] for key in request.form if key.startswith("label_")
    }
    for index in indices:
        label = request.form.get(f"label_{index}")
        if not label:
            continue

        ids_str = request.form.get(f"ids_{index}", "")
        try:
            ids = [int(i.strip()) for i in ids_str.split(",") if i.strip()]
        except ValueError:
            flash(
                _(
                    'Invalid ID format for label "%(label)s". Please use '
                    "comma-separated integers.",
                    label=label,
                ),
                "danger",
            )
            return redirect(url_for("admin_data.type_divisions"))

        icon_type = request.form.get(f"icon_type_{index}") or ""
        new_type_divisions[label] = {
            "icon_type": icon_type,
            "icon_value": sanitize_icon_value(
                request.form.get(f"icon_value_{index}"), icon_type
            ),
            "ids": ids,
        }

    g.settings.type_divisions = new_type_divisions
    try:
        g.settings.save_to_db()
        flash(_("Type divisions updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update type divisions: %s", exc)
        flash(_("Error updating type divisions"), "error")
    return redirect(url_for("admin_data.type_divisions"))


@data_bp.route("/admin/predefined_filters/add", methods=["POST"])
@login_required
def add_predefined_filter_route() -> Response:
    """Create a predefined filter record."""
    check_manager_user()
    try:
        add_predefined_filter(_predefined_filter_data())
        flash(_("Predefined filter added successfully."), "success")
    except ValueError as error:
        flash(str(error), "danger")
    return redirect(url_for("admin_data.filters"))


@data_bp.route(
    "/admin/predefined_filters/<int:filter_id>/edit", methods=["POST"]
)
@login_required
def edit_predefined_filter(filter_id: int) -> Response:
    """Update a predefined filter record."""
    check_manager_user()
    try:
        update_predefined_filter(filter_id, _predefined_filter_data())
        flash(_("Predefined filter updated successfully."), "success")
    except ValueError as error:
        flash(str(error), "danger")
    return redirect(url_for("admin_data.filters"))


@data_bp.route(
    "/admin/predefined_filters/<int:filter_id>/delete", methods=["POST"]
)
@login_required
def remove_predefined_filter(filter_id: int) -> Response:
    """Delete a predefined filter record."""
    check_manager_user()
    delete_predefined_filter(filter_id)
    flash(_("Predefined filter deleted successfully."), "success")
    return redirect(url_for("admin_data.filters"))


@data_bp.route("/admin/predefined_filters/order", methods=["POST"])
@login_required
def order_predefined_filters() -> tuple[Response, int] | Response:
    """Update predefined filter display order from JSON payload."""
    check_manager_user()
    try:
        criteria = request.get_json().get("criteria", [])
        if not isinstance(criteria, list):
            raise ValueError
        update_predefined_filter_order(
            [
                {"order": int(row["order"]), "id": int(row["id"])}
                for row in criteria
            ]
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return jsonify({"error": "Invalid data format."}), 400
    return jsonify({"status": "ok"})


@data_bp.route("/admin/update_vocabulary_settings", methods=["POST"])
@login_required
def update_vocabulary_settings() -> Response:
    """Persist the widget title and mutually exclusive viewer-only filters."""
    check_manager_user()
    try:
        include, exclude = validate_vocabulary_filters(
            parse_vocabulary_ids(request.form.get("include_ids", "")),
            parse_vocabulary_ids(request.form.get("exclude_ids", "")),
        )
    except ValueError:
        flash(
            _("Use positive, comma-separated IDs in only one filter list."),
            "danger",
        )
        return redirect(url_for("admin_data.vocabulary"))

    g.settings.vocabulary_include_ids = include
    g.settings.vocabulary_exclude_ids = exclude
    g.settings.vocabulary_title = request.form.get("title", "").strip()
    try:
        g.settings.save_to_db()
        flash(_("Vocabulary settings updated successfully."), "success")
    except Exception:
        current_app.logger.exception("Failed to update vocabulary settings")
        flash(_("Error updating settings"), "danger")
    return redirect(url_for("admin_data.vocabulary"))


@data_bp.route("/admin/update_external_identifiers", methods=["POST"])
@login_required
def update_external_identifiers() -> Response:
    """Save descriptions, icons, and disabled state for reference systems."""
    check_manager_user()
    new_external_identifiers = {}
    for sys_id, current_data in g.settings.external_identifiers.items():
        if (
            current_data.get("is_missing")
            and f"present_{sys_id}" not in request.form
        ):
            continue

        disabled = request.form.get(f"disabled_{sys_id}") == "on"
        icon_type = request.form.get(f"icon_type_{sys_id}", "")
        icon_value = sanitize_icon_value(
            request.form.get(f"icon_value_{sys_id}", ""), icon_type
        )
        description = request.form.get(f"description_{sys_id}", "").strip()

        new_external_identifiers[sys_id] = {
            "name": current_data.get("name", ""),
            "resolver_url": current_data.get("resolver_url", ""),
            "website_url": current_data.get("website_url", ""),
            "description": description,
            "disabled": disabled,
            "icon_type": icon_type,
            "icon_value": icon_value,
            "is_missing": current_data.get("is_missing", False),
        }

    g.settings.external_identifiers = new_external_identifiers
    try:
        g.settings.save_to_db()
        flash(_("External identifiers updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error(
            "Failed to update external identifiers: %s", exc
        )
        flash(_("Error updating external identifiers"), "error")
    return redirect(url_for("admin_data.identifiers"))
