"""Chapter 4: Media library (logos, icons, team, assets) and licenses."""

import os
from typing import Any

from flask import Blueprint, current_app, flash, g, redirect, request, url_for
from flask_babel import gettext as _
from flask_login import login_required
from PIL import Image
from werkzeug import Response
from werkzeug.utils import secure_filename

from histarchexplorer import cache
from histarchexplorer.database.admin import (
    add_file_to_db,
    delete_file_from_db,
    rename_file_in_db,
    transaction,
)
from histarchexplorer.forms.admin import (
    FileDeleteForm,
    FileRenameForm,
    FileUploadForm,
    LicenseForm,
)
from histarchexplorer.models.admin import Admin
from histarchexplorer.services.admin_files import (
    FILE_TYPE_CONFIG,
    is_allowed_upload,
    is_safe_svg,
    is_safe_svg_file,
)
from histarchexplorer.views.admin.common import (
    build_file_license_form,
    check_manager_user,
    flash_form_errors,
    render_admin_page,
)

media_bp = Blueprint("admin_media", __name__)

_FILE_TYPE_ENDPOINTS: dict[str, str] = {
    "logo": "admin_media.logos",
    "icon": "admin_media.icons",
    "team": "admin_media.team",
    "asset": "admin_media.assets",
}


def _redirect_media(file_type: str) -> Response:
    endpoint = _FILE_TYPE_ENDPOINTS.get(file_type, "admin_media.logos")
    return redirect(url_for(endpoint))


def _render_file_page(template: str, active_page: str) -> str:
    admin_instance = Admin()
    return render_admin_page(
        template,
        active_page,
        admin_instance=admin_instance,
        licenses=admin_instance.licenses,
        all_logos=admin_instance.logos_with_ids,
        all_team=admin_instance.teams_with_ids,
        all_assets=admin_instance.assets_with_ids,
        file_upload_form=FileUploadForm(),
        file_license_form=build_file_license_form(admin_instance.licenses),
        file_rename_form=FileRenameForm(),
        file_delete_form=FileDeleteForm(),
        settings=g.settings,
    )


@media_bp.route("/admin/media/logos")
@login_required
def logos() -> str:
    """Render logo upload, main navbar logo, and favicon page."""
    check_manager_user()
    return _render_file_page("admin/pages/media_logos.html", "media_logos")


@media_bp.route("/admin/media/icons")
@login_required
def icons() -> str:
    """Render custom icon uploads page."""
    check_manager_user()
    return _render_file_page("admin/pages/media_icons.html", "media_icons")


@media_bp.route("/admin/media/team")
@login_required
def team() -> str:
    """Render team member portrait uploads page."""
    check_manager_user()
    return _render_file_page("admin/pages/media_team.html", "media_team")


@media_bp.route("/admin/media/assets")
@login_required
def assets() -> str:
    """Render downloadable assets and publication file uploads page."""
    check_manager_user()
    return _render_file_page("admin/pages/media_assets.html", "media_assets")


@media_bp.route("/admin/media/licenses")
@login_required
def licenses() -> str:
    """Render SPDX license and rights statement management page."""
    check_manager_user()
    admin_instance = Admin()
    return render_admin_page(
        "admin/pages/media_licenses.html",
        "media_licenses",
        licenses=admin_instance.licenses,
        license_form=LicenseForm(),
        settings=g.settings,
    )


def _validate_upload_target(
    file: Any, file_type: str, upload_folder: str
) -> tuple[str | None, str | None]:
    if not file or not file.filename:
        return None, None
    filename = secure_filename(file.filename)
    if not is_allowed_upload(filename, file_type):
        return None, _("Invalid file extension.")
    if filename.lower().endswith(".svg") and not is_safe_svg(file):
        return None, _("Unsafe SVG content detected.")

    upload_path = os.path.join(
        current_app.root_path, "..", "uploads", upload_folder
    )
    os.makedirs(upload_path, exist_ok=True)
    dest_path = os.path.join(upload_path, filename)
    if os.path.exists(dest_path):
        return None, _("A file with this name already exists.")
    return dest_path, None


@media_bp.route("/admin/upload_file", methods=["POST"])
@login_required
def upload_file() -> Response:
    """Validate and store an uploaded media file and record it in DB."""
    check_manager_user()
    form = FileUploadForm()
    file_type = request.form.get("file_type", "logo")

    if file_type not in FILE_TYPE_CONFIG:
        flash(_("Invalid file type."), "danger")
        return _redirect_media("logo")

    upload_folder, _static_folder, _default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        flash_form_errors(form)
        return _redirect_media(file_type)

    file = form.file.data
    dest_path, error_msg = _validate_upload_target(
        file, file_type, upload_folder
    )
    if error_msg:
        flash(error_msg, "danger")
        return _redirect_media(file_type)

    if dest_path is not None and file and file.filename:
        filename = os.path.basename(dest_path)
        file.save(dest_path)
        try:
            add_file_to_db(filename, file_type, is_default=False)
        except Exception as exc:
            current_app.logger.error("Failed to record uploaded file: %s", exc)
            if os.path.exists(dest_path):
                os.remove(dest_path)
            flash(_("Error saving uploaded file."), "danger")
            return _redirect_media(file_type)

        if file_type == "logo":
            cache.delete("logo_id_to_filename_map")
        flash(
            _(
                '%(type)s "%(name)s" uploaded successfully.',
                type=file_type.capitalize(),
                name=filename,
            ),
            "success",
        )
    return _redirect_media(file_type)


def _validate_rename_paths(
    safe_old: str,
    safe_new: str,
    file_type: str,
    upload_folder: str,
    static_sub: str,
) -> tuple[tuple[str, str] | None, str | None]:
    error: str | None = None
    static_path = os.path.join(current_app.static_folder or "", static_sub)
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", upload_folder
    )
    old_filepath = os.path.join(uploads_path, safe_old)
    new_filepath = os.path.join(uploads_path, safe_new)

    if (
        not safe_old
        or not safe_new
        or not is_allowed_upload(safe_new, file_type)
    ):
        error = _("Invalid filename or extension.")
    elif (
        os.path.splitext(safe_old)[1].lower()
        != os.path.splitext(safe_new)[1].lower()
    ):
        error = _("Cannot change file extension when renaming.")
    elif os.path.exists(os.path.join(static_path, safe_old)):
        error = _("Cannot rename default files.")
    elif not os.path.exists(old_filepath):
        error = _("Original file not found.")
    elif safe_new.lower().endswith(".svg") and not is_safe_svg_file(
        old_filepath
    ):
        error = _("Unsafe SVG content detected.")
    elif os.path.exists(new_filepath):
        error = _("A file with the new name already exists.")

    if error is not None:
        return None, error
    return (old_filepath, new_filepath), None


@media_bp.route("/admin/rename_file", methods=["POST"])
@login_required
def rename_file() -> Response:
    """Rename an uploaded file without permitting extension changes."""
    check_manager_user()
    form = FileRenameForm()
    file_type = request.form.get("file_type", "logo")

    if file_type not in FILE_TYPE_CONFIG:
        flash(_("Invalid file type."), "danger")
        return _redirect_media("logo")

    upload_folder, static_sub, _default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        flash_form_errors(form)
        return _redirect_media(file_type)

    safe_old = secure_filename(form.old_name.data or "")
    safe_new = secure_filename(form.new_name.data or "")
    paths, error_msg = _validate_rename_paths(
        safe_old, safe_new, file_type, upload_folder, static_sub
    )
    if error_msg or paths is None:
        flash(error_msg or _("Invalid filename or extension."), "danger")
        return _redirect_media(file_type)

    old_filepath, new_filepath = paths
    try:
        os.rename(old_filepath, new_filepath)
        try:
            rename_file_in_db(safe_old, safe_new, file_type)
        except Exception:
            os.rename(new_filepath, old_filepath)
            raise
        if file_type == "logo":
            cache.delete("logo_id_to_filename_map")
        flash(
            _(
                '%(type)s renamed from "%(old)s" to "%(new)s".',
                type=file_type.capitalize(),
                old=safe_old,
                new=safe_new,
            ),
            "success",
        )
    except Exception as exc:
        current_app.logger.error("Error renaming file: %s", exc)
        flash(_("Error renaming file."), "danger")
    return _redirect_media(file_type)


@media_bp.route("/admin/delete_file", methods=["POST"])
@login_required
def delete_file() -> Response:
    """Delete an uploaded media file or deactivate a default static file."""
    check_manager_user()
    form = FileDeleteForm()
    file_type = request.form.get("file_type", "logo")

    if file_type not in FILE_TYPE_CONFIG:
        flash(_("Invalid file type."), "danger")
        return _redirect_media("logo")

    upload_folder, _static_sub, _default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        flash_form_errors(form)
        return _redirect_media(file_type)

    filename = secure_filename(form.filename.data or "")
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", upload_folder
    )
    filepath_uploads = os.path.join(uploads_path, filename)

    if os.path.exists(filepath_uploads):
        try:
            with transaction():
                delete_file_from_db(filename, file_type)
                os.remove(filepath_uploads)
            if file_type == "logo":
                cache.delete("logo_id_to_filename_map")
            flash(
                _(
                    '%(type)s "%(name)s" deleted successfully.',
                    type=file_type.capitalize(),
                    name=filename,
                ),
                "success",
            )
        except Exception as exc:
            current_app.logger.error("Error deleting file: %s", exc)
            flash(_("Error deleting file."), "danger")
    else:
        delete_file_from_db(filename, file_type)
        if file_type == "logo":
            cache.delete("logo_id_to_filename_map")
        flash(
            _(
                'Default %(type)s "%(name)s" deactivated.',
                type=file_type.capitalize(),
                name=filename,
            ),
            "success",
        )
    return _redirect_media(file_type)


@media_bp.route("/admin/update_file_license", methods=["POST"])
@login_required
def update_file_license() -> Response:
    """Update license ID and attribution for a media file."""
    check_manager_user()
    form = build_file_license_form(Admin.get_licenses())
    file_type = request.form.get("file_type", "logo")

    if not form.validate_on_submit():
        flash_form_errors(form)
        return _redirect_media(file_type)

    Admin.update_file_license(
        form.filename.data or "",
        form.license_id.data,
        form.attribution.data,
        file_type=file_type,
    )
    flash(
        _(
            "%(type)s license updated successfully.",
            type=file_type.capitalize(),
        ),
        "success",
    )
    return _redirect_media(file_type)


@media_bp.route("/admin/set_main_logo", methods=["POST"])
@login_required
def set_main_logo() -> Response:
    """Set the main navigation bar logo filename."""
    check_manager_user()
    filename = request.form.get("filename")
    if not filename:
        flash(_("No filename specified."), "danger")
        return redirect(url_for("admin_media.logos"))

    g.settings.nav_logo = secure_filename(filename)
    try:
        g.settings.save_to_db()
        flash(_("Main logo updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to set main logo: %s", exc)
        flash(_("Error updating settings"), "error")
    return redirect(url_for("admin_media.logos"))


@media_bp.route("/admin/set_favicon", methods=["POST"])
@login_required
def set_favicon() -> Response:
    """Generate and save a 32x32 favicon.ico from an existing logo."""
    check_manager_user()
    raw_filename = request.form.get("filename")
    if not raw_filename:
        flash(_("No filename specified."), "danger")
        return redirect(url_for("admin_media.logos"))

    filename = secure_filename(raw_filename)
    if not filename:
        flash(_("Invalid filename specified."), "danger")
        return redirect(url_for("admin_media.logos"))

    static_folder = current_app.static_folder or ""
    uploads_path = os.path.join(
        current_app.root_path, "..", "uploads", "logos"
    )
    static_path = os.path.join(static_folder, "images", "logos")

    logo_path = os.path.join(uploads_path, filename)
    if not os.path.exists(logo_path):
        logo_path = os.path.join(static_path, filename)

    target_dir = os.path.join(current_app.root_path, "..", "uploads")
    os.makedirs(target_dir, exist_ok=True)
    favicon_path = os.path.join(target_dir, "favicon.ico")

    try:
        with Image.open(logo_path) as img:
            img.save(favicon_path, "ICO", sizes=[(32, 32)])
        cache.delete("favicon_meta")
        flash(_("Favicon updated successfully."), "success")
    except Exception as exc:
        current_app.logger.error("Failed to set favicon: %s", exc)
        flash(_("Error creating favicon."), "danger")
    return redirect(url_for("admin_media.logos"))


@media_bp.route("/admin/add_license", methods=["POST"])
@login_required
def add_license() -> Response:
    """Add a new SPDX license or rights statement."""
    check_manager_user()
    form = LicenseForm()
    if form.validate_on_submit():
        Admin.add_license(
            form.spdx_id.data,
            form.uri.data,
            form.label.data,
            form.category.data,
        )
        flash(_("License added successfully."), "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admin_media.licenses"))


@media_bp.route("/admin/delete_license/<int:license_id>", methods=["POST"])
@login_required
def delete_license(license_id: int) -> Response:
    """Delete a registered license by ID."""
    check_manager_user()
    Admin.delete_license(license_id)
    flash(_("License deleted successfully."), "success")
    return redirect(url_for("admin_media.licenses"))
