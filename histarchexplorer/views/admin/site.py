"""Chapter 1: Appearance, landing page, base maps, navigation, and legal."""

import json
from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, g, redirect, request, url_for
from flask_babel import gettext as _
from flask_login import login_required
from werkzeug import Response

from histarchexplorer.database.admin import sanitize_richtext
from histarchexplorer.database.map import check_if_map_id_exist
from histarchexplorer.forms.admin import GeneralSettingsForm, MapForm
from histarchexplorer.models.admin import Admin
from histarchexplorer.views.admin.common import (
    check_manager_user,
    flash_form_errors,
    render_admin_page,
)

site_bp = Blueprint("admin_site", __name__)

_MANDATORY_MENU_ITEMS = frozenset({"start_page", "legal_notice"})
_VALID_PAGE_TYPES = frozenset({"default", "individual"})


def _build_general_settings_form() -> GeneralSettingsForm:
    all_languages = current_app.config.get("LANGUAGES", {})
    gen_form = GeneralSettingsForm()
    gen_form.selectedLanguages.choices = list(all_languages.items())
    gen_form.preferredLanguage.choices = [
        (code, name)
        for code, name in all_languages.items()
        if code in g.settings.selected_languages
    ]
    gen_form.darkMode.data = g.settings.darkmode
    gen_form.languageSelection.data = g.settings.language_selector
    gen_form.accessRestriction.data = g.settings.access_restriction
    gen_form.selectedLanguages.data = g.settings.selected_languages
    gen_form.preferredLanguage.data = g.settings.preferred_language
    return gen_form


@site_bp.route("/admin/site/general")
@login_required
def general() -> str:
    """Render general appearance and localization settings."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/general_settings.html",
        "site_general",
        settings=g.settings,
        all_languages=current_app.config.get("LANGUAGES", {}),
        general_settings_form=_build_general_settings_form(),
    )


@site_bp.route("/admin/site/start-page")
@login_required
def start_page() -> str:
    """Render landing page background and base map configuration."""
    check_manager_user()
    admin_instance = Admin()
    subtab = request.args.get("subtab", "background")
    if subtab not in {"background", "maps"}:
        subtab = "background"
    return render_admin_page(
        "admin/pages/start_page.html",
        "site_start_page",
        settings=g.settings,
        maps=Admin.get_maps(),
        map_form=MapForm(),
        all_assets=admin_instance.assets_with_ids,
        active_subtab=subtab,
    )


@site_bp.route("/admin/site/navigation")
@login_required
def navigation() -> str:
    """Render menu visibility and page-type configuration."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/navigation.html", "site_navigation", settings=g.settings
    )


@site_bp.route("/admin/site/footer")
@login_required
def footer() -> str:
    """Render footer logo selection and ordering."""
    check_manager_user()
    admin_instance = Admin()
    return render_admin_page(
        "admin/pages/footer.html",
        "site_footer",
        all_logos=admin_instance.logos_with_ids,
        logos_by_id={
            logo["id"]: logo for logo in admin_instance.logos_with_ids
        },
        selected_footer_logos=g.settings.footer_logos,
    )


@site_bp.route("/admin/site/legal-notice")
@login_required
def legal_notice() -> str:
    """Render multilingual legal notice editor."""
    check_manager_user()
    return render_admin_page(
        "admin/pages/legal_notice.html", "site_legal", settings=g.settings
    )


@site_bp.route("/admin/update_general_settings", methods=["POST"])
@login_required
def update_general_settings() -> Response:
    """Persist general theme, access, and language settings."""
    check_manager_user()
    form = GeneralSettingsForm()
    all_languages = current_app.config.get("LANGUAGES", {})
    form.selectedLanguages.choices = list(all_languages.items())
    form.preferredLanguage.choices = list(all_languages.items())

    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for("admin_site.general"))

    g.settings.darkmode = bool(form.darkMode.data)
    g.settings.access_restriction = bool(form.accessRestriction.data)
    g.settings.language_selector = bool(form.languageSelection.data)
    g.settings.selected_languages = form.selectedLanguages.data or ["en"]
    g.settings.preferred_language = form.preferredLanguage.data or "en"
    try:
        g.settings.save_to_db()
        flash(_("General settings updated successfully"), "info")
    except Exception as exc:
        current_app.logger.error("Failed to update general settings: %s", exc)
        flash(_("Error updating general settings."), "danger")
    return redirect(url_for("admin_site.general"))


@site_bp.route("/admin/choose_index_background", methods=["POST"])
@login_required
def choose_index_background() -> Response:
    """Persist landing page background mode, map, or image."""
    check_manager_user()
    img_map = request.form.get("imgmap", "").strip()
    if img_map not in {"map", "image"}:
        flash(_("Invalid background type selection."), "danger")
        return redirect(url_for("admin_site.start_page"))

    default_img = request.form.get("default_img", "").strip()
    if default_img:
        parsed_img = urlparse(default_img)
        if (
            ".." in default_img
            or "\\" in default_img
            or default_img.startswith("//")
            or bool(parsed_img.scheme)
        ):
            flash(_("Invalid background image selection."), "danger")
            return redirect(url_for("admin_site.start_page"))

    map_sel = request.form.get("mapselection", "").strip()
    if map_sel.isdigit():
        g.settings.index_map = int(map_sel)
    g.settings.index_img = default_img
    g.settings.img_map = img_map
    g.settings.greyscale = request.form.get("greyscale") == "on"
    try:
        g.settings.save_to_db()
        flash(_("Index background updated successfully"), "success")
    except Exception as exc:
        current_app.logger.error("Failed to set index background: %s", exc)
        flash(_("Error updating settings"), "error")
    return redirect(url_for("admin_site.start_page"))


@site_bp.route("/admin/add_map", methods=["POST"])
@login_required
def add_map() -> Response:
    """Add a new Leaflet/MapLibre base map configuration."""
    check_manager_user()
    form = MapForm()
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for("admin_site.start_page", subtab="maps"))

    data: dict[str, str] = {
        "name": form.name.data or "",
        "display_name": form.displayname.data or "",
        "sort_order": str(form.inputorder.data or 0),
        "tile_string": form.description.data or "",
    }
    try:
        map_id = Admin.add_new_map(data)
        flash(
            _(
                "Map %(name)s with ID %(id)s added successfully!",
                name=data["name"],
                id=map_id,
            ),
            "success",
        )
    except Exception as exc:
        current_app.logger.error("Failed to add map: %s", exc)
        flash(_("Error adding map."), "danger")
    return redirect(url_for("admin_site.start_page", subtab="maps"))


@site_bp.route("/admin/edit_map", methods=["POST"])
@login_required
def edit_map() -> Response:
    """Update an existing base map configuration."""
    check_manager_user()
    form = MapForm()
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for("admin_site.start_page", subtab="maps"))

    raw_map_id = form.map_id.data
    if not raw_map_id:
        flash(_("Map ID is required"), "danger")
        return redirect(url_for("admin_site.start_page", subtab="maps"))

    try:
        map_id = int(raw_map_id)
        if not check_if_map_id_exist(map_id):
            flash(_("Map not found."), "danger")
            return redirect(url_for("admin_site.start_page", subtab="maps"))

        form_data: dict[str, str] = {
            "name": form.name.data or "",
            "display_name": form.displayname.data or "",
            "sortorder": str(form.inputorder.data or 0),
            "tilestring": form.description.data or "",
            "map_id": str(map_id),
        }
        Admin.update_map(form_data)
        flash(_("Map updated successfully"), "success")
    except ValueError:
        flash(_("Invalid Map ID format"), "danger")
    except Exception as exc:
        current_app.logger.error("Map update failed: %s", exc)
        flash(_("Error updating map."), "danger")
    return redirect(url_for("admin_site.start_page", subtab="maps"))


@site_bp.route("/admin/delete_map/<int:map_id>", methods=["POST"])
@login_required
def delete_map(map_id: int) -> Response:
    """Delete a base map configuration by ID."""
    check_manager_user()
    try:
        Admin.delete_map(map_id)
        flash(_("Map deleted successfully!"), "success")
    except Exception as exc:
        current_app.logger.error("Failed to delete map %s: %s", map_id, exc)
        flash(_("Error deleting map."), "danger")
    return redirect(url_for("admin_site.start_page", subtab="maps"))


@site_bp.route("/admin/update_menu_management", methods=["POST"])
@login_required
def update_menu_management() -> Response:
    """Save menu visibility while keeping mandatory items enabled."""
    check_manager_user()
    menu_data = {}
    for item_key in g.settings.menu_management:
        show = (
            True
            if item_key in _MANDATORY_MENU_ITEMS
            else request.form.get(f"show_{item_key}") == "on"
        )
        raw_page_type = request.form.get(f"page_type_{item_key}", "default")
        page_type = (
            raw_page_type if raw_page_type in _VALID_PAGE_TYPES else "default"
        )
        menu_data[item_key] = {"show": show, "page_type": page_type}

    g.settings.menu_management = menu_data
    try:
        g.settings.save_to_db()
        flash(_("Menu settings updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update menu settings: %s", exc)
        flash(_("Error updating menu settings"), "error")
    return redirect(url_for("admin_site.navigation"))


@site_bp.route("/admin/update_footer_content", methods=["POST"])
@login_required
def update_footer_content() -> Response:
    """Save selected and ordered footer logo IDs."""
    check_manager_user()
    try:
        selected_logo_ids = [
            int(logo_id) for logo_id in request.form.getlist("footer_logos")
        ]
    except ValueError:
        flash(_("Invalid logo ID format."), "danger")
        return redirect(url_for("admin_site.footer"))

    ordered_logo_ids_str = request.form.get("footer_logo_order")
    if ordered_logo_ids_str:
        try:
            ordered_logo_ids = json.loads(ordered_logo_ids_str)
            if not isinstance(ordered_logo_ids, list):
                raise ValueError
            final_logo_ids = [
                int(lid)
                for lid in ordered_logo_ids
                if int(lid) in selected_logo_ids
            ]
            for logo_id in selected_logo_ids:
                if logo_id not in final_logo_ids:
                    final_logo_ids.append(logo_id)
            g.settings.footer_logos = final_logo_ids
        except (ValueError, TypeError, json.JSONDecodeError):
            g.settings.footer_logos = selected_logo_ids
    else:
        g.settings.footer_logos = selected_logo_ids

    try:
        g.settings.save_to_db()
        flash(_("Footer logos updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update footer logos: %s", exc)
        flash(_("Error updating footer logos"), "error")
    return redirect(url_for("admin_site.footer"))


@site_bp.route("/admin/update_legal_notice", methods=["POST"])
@login_required
def update_legal_notice() -> Response:
    """Sanitize and persist multilingual legal notice HTML."""
    check_manager_user()
    legal_notice_data = {}
    for lang_code in g.available_languages:
        raw_html = request.form.get(f"legal_notice_{lang_code}", "")
        legal_notice_data[lang_code] = (
            sanitize_richtext(raw_html) if raw_html else ""
        )

    g.settings.legal_notice = legal_notice_data
    try:
        g.settings.save_to_db()
        flash(_("Legal notice updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to update legal notice: %s", exc)
        flash(_("Error updating settings"), "error")
    return redirect(url_for("admin_site.legal_notice"))
