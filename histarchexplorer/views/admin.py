import json
import os
import re
import subprocess
import threading
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

from PIL import Image
import requests  # type: ignore[import-untyped]
from flask import (
    abort, current_app, flash, g, jsonify, redirect, render_template,
    request, url_for)
from flask_babel import gettext as _
from flask_login import current_user, login_required
from werkzeug import Response
from werkzeug.utils import secure_filename

from histarchexplorer import app, cache, get_openatlas_cursor
from histarchexplorer.api.api_access import ApiAccess
from histarchexplorer.database.admin import (
    add_file_to_db, add_predefined_filter, delete_file_from_db,
    delete_predefined_filter, rename_file_in_db, sanitize_richtext,
    transaction, update_predefined_filter, update_predefined_filter_order,
    update_sort_order)
from histarchexplorer.database.map import check_if_map_id_exist
from histarchexplorer.database.publications import (
    add_publication, delete_publication, get_all_projects, get_publications,
    link_publication_to_entities, update_publication)
from histarchexplorer.database.settings import save_settings
from histarchexplorer.forms.admin import (
    FileDeleteForm, FileLicenseForm, FileRenameForm, FileUploadForm,
    GeneralSettingsForm, LicenseForm, MapForm)
from histarchexplorer.models.admin import Admin
from histarchexplorer.models.settings import (
    parse_vocabulary_ids, validate_vocabulary_filters)
from histarchexplorer.services.admin_database import (
    create_db_backup, reset_database, restore_db_backup)
from histarchexplorer.services.admin_files import (
    FILE_TYPE_CONFIG, is_allowed_upload, is_safe_svg, is_safe_svg_file,
    is_valid_hex_color, is_valid_http_url, sanitize_icon_value,
    send_uploaded_file)
from histarchexplorer.services.entity_cache import (
    entity_job, get_cache_statistics, start_entity_warmup)
from histarchexplorer.services.vocabulary_cache import (
    get_vocabulary_cache_status, start_vocabulary_refresh)
from histarchexplorer.utils.doi import fetch_doi_metadata
from histarchexplorer.utils.view_util import flatten_case_studies

_SIDEBAR_TABS = frozenset({
    'sidebar-maps', 'sidebar-index-page-options', 'sidebar-database',
    'sidebar-cache-options', 'sidebar-content-group',
    'sidebar-logo-management', 'sidebar-icon-management',
    'sidebar-menu-management', 'sidebar-footer-content',
    'sidebar-file-management-group', 'sidebar-assets',
    'sidebar-legal-notice', 'sidebar-licenses', 'sidebar-team',
    'sidebar-about-publications', 'sidebar-projects-content',
    'sidebar-stakeholders-content', 'sidebar-colors',
    'sidebar-type-divisions', 'sidebar-visibility-settings',
    'sidebar-vocabulary-settings', 'sidebar-general-settings-group',
    'sidebar-about-content', 'sidebar-outcome', 'sidebar-search-content',
    'sidebar-external-identifiers', 'sidebar-predefined-filters'})


def check_manager_user() -> None:
    if current_user.group not in ['admin', 'manager']:
        abort(403)


def check_admin_user() -> None:
    if current_user.group != 'admin':
        abort(403)


def _redirect_to_admin_tab(default_tab: str) -> Response:
    tab = request.form.get('active_sidebar', default_tab)
    return redirect(url_for('admin', tab=tab))


def _sync_external_identifiers() -> None:
    """Synchronize external reference systems from OpenAtlas."""
    try:
        before_sync = json.dumps(
            g.settings.external_identifiers, sort_keys=True)
        api_res = ApiAccess.get_table_rows(
            classes=['reference_system'],
            table_columns=['name', 'description'])

        cursor = get_openatlas_cursor()
        cursor.execute(
            '''
            SELECT entity_id, resolver_url, website_url
            FROM web.reference_system''')
        db_rows = cursor.fetchall()
        url_lookup = {
            str(r['entity_id']): {
                'resolver_url': r['resolver_url'],
                'website_url': r['website_url']}
            for r in db_rows}

        oa_ids = set()
        for row in api_res.get('results', []):
            checkbox_str, name, _desc = row[0], row[1], row[2]
            match = re.search(r'value="(\d+)"', checkbox_str)
            if match:
                sys_id = match.group(1)
                oa_ids.add(sys_id)
                urls = url_lookup.get(sys_id, {})
                entry = g.settings.external_identifiers.get(sys_id)
                if entry is None:
                    g.settings.external_identifiers[sys_id] = {
                        'name': name,
                        'resolver_url': urls.get('resolver_url') or '',
                        'website_url': urls.get('website_url') or '',
                        'description': '',
                        'disabled': False,
                        'icon_type': '',
                        'icon_value': '',
                        'is_missing': False}
                else:
                    entry.update({
                        'name': name,
                        'resolver_url': urls.get('resolver_url') or '',
                        'website_url': urls.get('website_url') or '',
                        'is_missing': False})

        for sys_id in list(g.settings.external_identifiers.keys()):
            if sys_id not in oa_ids:
                g.settings.external_identifiers[sys_id]['is_missing'] = True

        after_sync = json.dumps(
            g.settings.external_identifiers, sort_keys=True)
        if after_sync != before_sync:
            save_settings(
                'external_identifiers', g.settings.external_identifiers)
    except Exception as exc:
        app.logger.error("Failed to sync external identifiers: %s", exc)


def _build_general_settings_form() -> GeneralSettingsForm:
    all_languages = app.config.get('LANGUAGES', {})
    gen_form = GeneralSettingsForm()
    gen_form.selectedLanguages.choices = list(all_languages.items())
    gen_form.preferredLanguage.choices = [
        (code, name) for code, name in all_languages.items()
        if code in g.settings.selected_languages]
    gen_form.darkMode.data = g.settings.darkmode
    gen_form.languageSelection.data = g.settings.language_selector
    gen_form.accessRestriction.data = g.settings.access_restriction
    gen_form.selectedLanguages.data = g.settings.selected_languages
    gen_form.preferredLanguage.data = g.settings.preferred_language
    return gen_form


@app.route('/admin/')
@app.route('/admin/<tab>')
@app.route('/admin/<tab>/<entry>')
@login_required
def admin(tab: Optional[str] = None, entry: Optional[str] = None) -> str:
    check_manager_user()
    project_tabs = [
        {'label': _('main-project'), 'target': 'nav-main-project',
         'id': g.config_classes['main-project']},
        {'label': _('projects'), 'target': 'nav-projects',
         'id': g.config_classes['project']}]
    stakeholder_tabs = [
        {'label': _('persons'), 'target': 'nav-persons',
         'id': g.config_classes['person']},
        {'label': _('institutions'), 'target': 'nav-institutions',
         'id': g.config_classes['institution']},
        {'label': _('attributes'), 'target': 'nav-attributes',
         'id': g.config_classes['attribute']}]
    all_tabs = project_tabs + stakeholder_tabs

    active_main_sidebar_id = 'sidebar-general-settings-group'
    if tab:
        if any(t['target'] == tab for t in project_tabs):
            active_main_sidebar_id = 'sidebar-projects-content'
        elif any(t['target'] == tab for t in stakeholder_tabs):
            active_main_sidebar_id = 'sidebar-stakeholders-content'
        elif tab in _SIDEBAR_TABS:
            active_main_sidebar_id = tab

    any_active_tab = False
    for tab_item in all_tabs:
        tab_item['is_active'] = tab_item['target'] == tab
        if tab_item['is_active']:
            any_active_tab = True
    if not any_active_tab:
        if active_main_sidebar_id == 'sidebar-projects-content':
            project_tabs[0]['is_active'] = True
        elif active_main_sidebar_id == 'sidebar-stakeholders-content':
            stakeholder_tabs[0]['is_active'] = True

    case_study_children: list[dict[str, Any]] = []
    try:
        case_study_children = flatten_case_studies(
            ApiAccess.get_case_studies())
    except (requests.RequestException, ValueError) as exc:
        app.logger.error('Error loading case studies from API: %s', exc)

    raw_counts: dict[str, int] = {}
    try:
        raw_counts = ApiAccess.get_entities_count_by_case_studies()
    except (requests.RequestException, ValueError) as exc:
        app.logger.error('Error loading class counts from API: %s', exc)

    if active_main_sidebar_id == 'sidebar-external-identifiers':
        _sync_external_identifiers()

    admin_instance = Admin()
    file_license_form = FileLicenseForm()
    file_license_form.license_id.choices = [
        (lic['id'], lic['label']) for lic in admin_instance.licenses]
    file_license_form.license_id.choices.insert(0, (0, _('Select License...')))

    return render_template(
        "admin.html",
        vocabulary_cache_status=get_vocabulary_cache_status(),
        entity_cache_status=entity_job().status(),
        cache_statistics=get_cache_statistics(),
        project_tabs=project_tabs,
        stakeholder_tabs=stakeholder_tabs,
        tabs=all_tabs,
        admin_instance=admin_instance,
        processed_entities_by_tab=admin_instance.process_entities_by_tab(
            all_tabs, entry),
        processed_links_by_entity=admin_instance.process_links_by_entity(),
        processed_properties_by_tab=admin_instance.process_properties_by_tab(
            all_tabs),
        processed_roles=admin_instance.process_roles(),
        processed_target_nodes=admin_instance.process_target_nodes(),
        maps=Admin.get_maps(),
        settings=g.settings,
        all_languages=app.config.get('LANGUAGES', {}),
        class_items={
            k: v for k, v in raw_counts.items()
            if k not in app.config['CLASSES_TO_SKIP']},
        shown_classes=g.settings.shown_classes,
        hidden_classes=g.settings.hidden_classes,
        case_study_children=case_study_children,
        active_main_sidebar_id=active_main_sidebar_id,
        licenses=admin_instance.licenses,
        all_logos=admin_instance.logos_with_ids,
        logos_by_id={
            logo['id']: logo for logo in admin_instance.logos_with_ids},
        all_team=admin_instance.teams_with_ids,
        all_assets=admin_instance.assets_with_ids,
        all_publications=get_publications(),
        all_projects=get_all_projects(),
        selected_footer_logos=g.settings.footer_logos,
        map_form=MapForm(),
        general_settings_form=_build_general_settings_form(),
        license_form=LicenseForm(),
        file_upload_form=FileUploadForm(),
        file_license_form=file_license_form,
        file_rename_form=FileRenameForm(),
        file_delete_form=FileDeleteForm())


def _predefined_filter_data() -> dict[str, str | None]:
    """Validate and serialize a predefined-filter form submission."""
    type_ids = request.form.get('type_ids', '').strip()
    if type_ids:
        try:
            type_ids_list = [
                int(value.strip()) for value in type_ids.split(',')]
        except ValueError as error:
            raise ValueError(
                _('Type IDs must be comma-separated integers.')) from error
    else:
        type_ids_list = []

    try:
        case_study_ids = [
            int(value) for value in request.form.getlist('case_study_ids')]
    except ValueError as error:
        raise ValueError(
            _('Case study IDs must be integers.')) from error

    date_keys = ('begin_from', 'begin_to', 'end_from', 'end_to')
    parameters: dict[str, object] = {
        'case_study_ids': case_study_ids,
        'type_ids': type_ids_list,
        'include_subtypes': request.form.get('include_subtypes') == 'on',
        'classes': request.form.getlist('classes'),
        'include_no_begin': request.form.get('include_no_begin') == 'on',
        'include_no_end': request.form.get('include_no_end') == 'on'}
    for key in date_keys:
        value = request.form.get(key, '').strip()
        if value:
            if not re.fullmatch(r'-?\d{4,}-\d{2}-\d{2}', value):
                raise ValueError(_('Dates must use the YYYY-MM-DD format.'))
            parameters[key] = value

    label = {
        language: request.form.get(f'label_{language}', '').strip()
        for language in g.available_languages}
    description = {
        language: request.form.get(f'description_{language}', '').strip()
        for language in g.available_languages}
    if not any(label.values()):
        raise ValueError(_('A label is required in at least one language.'))

    icon_type = request.form.get('icon_type', '')
    icon_value = sanitize_icon_value(
        request.form.get('icon_value', ''), icon_type)
    icon = None
    if icon_type == 'css' and icon_value:
        icon = {'type': 'css', 'value': icon_value}
    elif icon_type == 'img' and icon_value:
        icon = {'type': 'img', 'value': icon_value}
    return {
        'label': json.dumps(
            {key: value for key, value in label.items() if value}),
        'description': json.dumps(
            {key: value for key, value in description.items() if value}),
        'icon': json.dumps(icon) if icon else None,
        'tabs': json.dumps(request.form.getlist('tabs')),
        'filter_parameters': json.dumps(parameters)}


@app.route('/admin/predefined_filters/add', methods=['POST'])
@login_required
def add_predefined_filter_route() -> Response:
    check_manager_user()
    try:
        add_predefined_filter(_predefined_filter_data())
        flash(_('Predefined filter added successfully.'), 'success')
    except ValueError as error:
        flash(str(error), 'danger')
    return _redirect_to_admin_tab('sidebar-predefined-filters')


@app.route('/admin/predefined_filters/<int:filter_id>/edit', methods=['POST'])
@login_required
def edit_predefined_filter(filter_id: int) -> Response:
    check_manager_user()
    try:
        update_predefined_filter(filter_id, _predefined_filter_data())
        flash(_('Predefined filter updated successfully.'), 'success')
    except ValueError as error:
        flash(str(error), 'danger')
    return _redirect_to_admin_tab('sidebar-predefined-filters')


@app.route(
    '/admin/predefined_filters/<int:filter_id>/delete', methods=['POST'])
@login_required
def remove_predefined_filter(filter_id: int) -> Response:
    check_manager_user()
    delete_predefined_filter(filter_id)
    flash(_('Predefined filter deleted successfully.'), 'success')
    return _redirect_to_admin_tab('sidebar-predefined-filters')


@app.route('/admin/predefined_filters/order', methods=['POST'])
@login_required
def order_predefined_filters() -> tuple[Response, int] | Response:
    check_manager_user()
    try:
        criteria = request.get_json().get('criteria', [])
        if not isinstance(criteria, list):
            raise ValueError
        update_predefined_filter_order([
            {'order': int(row['order']), 'id': int(row['id'])}
            for row in criteria])
    except (AttributeError, KeyError, TypeError, ValueError):
        return jsonify({'error': 'Invalid data format.'}), 400
    return jsonify({'status': 'ok'})


@app.route('/admin/update_type_divisions', methods=['POST'])
@login_required
def update_type_divisions() -> Response:
    check_manager_user()
    new_type_divisions = {}
    indices = {
        key.split('_')[-1] for key in request.form
        if key.startswith('label_')}
    for index in indices:
        label = request.form.get(f'label_{index}')
        if not label:
            continue

        ids_str = request.form.get(f'ids_{index}', '')
        try:
            ids = [int(i.strip()) for i in ids_str.split(',') if i.strip()]
        except ValueError:
            flash(_(
                'Invalid ID format for label "%(label)s". Please use '
                'comma-separated integers.', label=label), 'danger')
            return _redirect_to_admin_tab('sidebar-type-divisions')

        icon_type = request.form.get(f'icon_type_{index}') or ''
        new_type_divisions[label] = {
            'icon_type': icon_type,
            'icon_value': sanitize_icon_value(
                request.form.get(f'icon_value_{index}'), icon_type),
            'ids': ids}

    g.settings.type_divisions = new_type_divisions
    try:
        g.settings.save_to_db()
        flash(_('Type divisions updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update type divisions: %s", exc)
        flash(_('Error updating type divisions'), 'error')

    return _redirect_to_admin_tab('sidebar-type-divisions')


@app.route('/admin/update_external_identifiers', methods=['POST'])
@login_required
def update_external_identifiers() -> Response:
    check_manager_user()
    new_external_identifiers = {}

    for sys_id, current_data in g.settings.external_identifiers.items():
        if current_data.get('is_missing'):
            if f'present_{sys_id}' not in request.form:
                continue

        disabled = request.form.get(f'disabled_{sys_id}') == 'on'
        icon_type = request.form.get(f'icon_type_{sys_id}', '')
        icon_value = sanitize_icon_value(
            request.form.get(f'icon_value_{sys_id}', ''), icon_type)
        description = request.form.get(f'description_{sys_id}', '').strip()

        new_external_identifiers[sys_id] = {
            'name': current_data.get('name', ''),
            'resolver_url': current_data.get('resolver_url', ''),
            'website_url': current_data.get('website_url', ''),
            'description': description,
            'disabled': disabled,
            'icon_type': icon_type,
            'icon_value': icon_value,
            'is_missing': current_data.get('is_missing', False)}

    g.settings.external_identifiers = new_external_identifiers
    try:
        g.settings.save_to_db()
        flash(_('External identifiers updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update external identifiers: %s", exc)
        flash(_('Error updating external identifiers'), 'error')

    return _redirect_to_admin_tab('sidebar-external-identifiers')


@app.route('/admin/update_entity_colors', methods=['POST'])
@login_required
def update_entity_colors() -> Response:
    check_manager_user()
    colors = {}
    for key, value in request.form.items():
        if key.startswith('entity_colors-'):
            entity_type = key.split('-', 1)[1]
            if not is_valid_hex_color(value):
                flash(_('Invalid HEX code.'), 'danger')
                return _redirect_to_admin_tab('sidebar-colors')
            colors[entity_type] = value.strip()
    g.settings.entity_colors = colors
    try:
        g.settings.save_to_db()
        flash(_('Entity colors updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update entity colors: %s", exc)
        flash(_('Error updating entity colors'), 'error')
    return _redirect_to_admin_tab('sidebar-colors')


@app.route('/admin/add_available_color', methods=['POST'])
@login_required
def add_available_color() -> Response:
    check_manager_user()
    new_color = request.form.get('new_color')
    if new_color and is_valid_hex_color(new_color):
        if new_color not in g.settings.available_colors:
            g.settings.available_colors.append(new_color)
            try:
                g.settings.save_to_db()
                flash(_('Color added successfully.'), 'success')
            except Exception as exc:
                app.logger.error("Failed to add color: %s", exc)
                flash(_('Error adding color'), 'error')
        else:
            flash(_('Color already exists.'), 'warning')
    else:
        flash(_('Invalid HEX code.'), 'danger')
    return _redirect_to_admin_tab('sidebar-colors')


@app.route('/admin/delete_available_color', methods=['POST'])
@login_required
def delete_available_color() -> Response:
    check_manager_user()
    color_to_delete = request.form.get('color_to_delete')
    if color_to_delete in g.settings.available_colors:
        g.settings.available_colors.remove(color_to_delete)
        try:
            g.settings.save_to_db()
            flash(_('Color deleted successfully.'), 'success')
        except Exception as exc:
            app.logger.error("Failed to delete color: %s", exc)
            flash(_('Error deleting color'), 'error')
    return _redirect_to_admin_tab('sidebar-colors')


_MANDATORY_MENU_ITEMS = frozenset({'start_page', 'legal_notice'})
_VALID_PAGE_TYPES = frozenset({'default', 'individual'})


@app.route('/admin/update_menu_management', methods=['POST'])
@login_required
def update_menu_management() -> Response:
    check_manager_user()
    menu_data = {}
    for item_key in g.settings.menu_management.keys():
        show = (
            True if item_key in _MANDATORY_MENU_ITEMS
            else request.form.get(f'show_{item_key}') == 'on')
        raw_page_type = request.form.get(f'page_type_{item_key}', 'default')
        page_type = (
            raw_page_type if raw_page_type in _VALID_PAGE_TYPES
            else 'default')
        menu_data[item_key] = {
            'show': show,
            'page_type': page_type}

    g.settings.menu_management = menu_data
    try:
        g.settings.save_to_db()
        flash(_('Menu settings updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update menu settings: %s", exc)
        flash(_('Error updating menu settings'), 'error')

    return _redirect_to_admin_tab('sidebar-menu-management')


@app.route('/admin/update_vocabulary_settings', methods=['POST'])
@login_required
def update_vocabulary_settings() -> Response:
    """Persist the widget title and mutually exclusive viewer-only filters."""
    check_manager_user()
    try:
        include, exclude = validate_vocabulary_filters(
            parse_vocabulary_ids(request.form.get('include_ids', '')),
            parse_vocabulary_ids(request.form.get('exclude_ids', '')))
    except ValueError:
        flash(_(
            'Use positive, comma-separated IDs in only one filter list.'),
            'danger')
        return _redirect_to_admin_tab('sidebar-vocabulary-settings')

    g.settings.vocabulary_include_ids = include
    g.settings.vocabulary_exclude_ids = exclude
    g.settings.vocabulary_title = request.form.get('title', '').strip()
    try:
        g.settings.save_to_db()
        flash(_('Vocabulary settings updated successfully.'), 'success')
    except Exception:
        app.logger.exception('Failed to update vocabulary settings')
        flash(_('Error updating settings'), 'danger')
    return _redirect_to_admin_tab('sidebar-vocabulary-settings')


@app.route('/admin/update_legal_notice', methods=['POST'])
@login_required
def update_legal_notice() -> Response:
    check_manager_user()
    legal_notice_data = {}

    for lang_code in g.available_languages.keys():
        raw_html = request.form.get(f'legal_notice_{lang_code}', '')
        legal_notice_data[lang_code] = (
            sanitize_richtext(raw_html) if raw_html else '')

    g.settings.legal_notice = legal_notice_data
    try:
        g.settings.save_to_db()
        flash(_('Legal notice updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update legal notice: %s", exc)
        flash(_('Error updating settings'), 'error')

    return _redirect_to_admin_tab('sidebar-legal-notice')


@app.route('/admin/set_main_logo', methods=['POST'])
@login_required
def set_main_logo() -> Response:
    check_manager_user()
    filename = request.form.get('filename')
    if not filename:
        flash(_('No filename specified.'), 'danger')
        return _redirect_to_admin_tab('sidebar-logo-management')

    g.settings.nav_logo = secure_filename(filename)
    try:
        g.settings.save_to_db()
        flash(_('Main logo updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to set main logo: %s", exc)
        flash(_('Error updating settings'), 'error')

    return _redirect_to_admin_tab('sidebar-logo-management')


@app.route('/admin/set_favicon', methods=['POST'])
@login_required
def set_favicon() -> Response:
    check_manager_user()
    raw_filename = request.form.get('filename')
    if not raw_filename:
        flash(_('No filename specified.'), 'danger')
        return _redirect_to_admin_tab('sidebar-logo-management')

    filename = secure_filename(raw_filename)
    if not filename:
        flash(_('Invalid filename specified.'), 'danger')
        return _redirect_to_admin_tab('sidebar-logo-management')

    static_folder = app.static_folder or ''
    uploads_path = os.path.join(app.root_path, '..', 'uploads', 'logos')
    static_path = os.path.join(static_folder, 'images', 'logos')

    logo_path = os.path.join(uploads_path, filename)
    if not os.path.exists(logo_path):
        logo_path = os.path.join(static_path, filename)

    target_dir = os.path.join(app.root_path, '..', 'uploads')
    os.makedirs(target_dir, exist_ok=True)
    favicon_path = os.path.join(target_dir, 'favicon.ico')

    try:
        with Image.open(logo_path) as img:
            img.save(favicon_path, 'ICO', sizes=[(32, 32)])
        flash(_('Favicon updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to set favicon: %s", exc)
        flash(_('Error creating favicon.'), 'danger')

    return _redirect_to_admin_tab('sidebar-logo-management')


@app.route('/admin/update_footer_content', methods=['POST'])
@login_required
def update_footer_content() -> Response:
    check_manager_user()
    try:
        selected_logo_ids = [
            int(logo_id) for logo_id in request.form.getlist('footer_logos')]
    except ValueError:
        flash(_('Invalid logo ID format.'), 'danger')
        return _redirect_to_admin_tab('sidebar-footer-content')

    ordered_logo_ids_str = request.form.get('footer_logo_order')
    if ordered_logo_ids_str:
        try:
            ordered_logo_ids = json.loads(ordered_logo_ids_str)
            if not isinstance(ordered_logo_ids, list):
                raise ValueError
            final_logo_ids = [
                int(lid) for lid in ordered_logo_ids
                if int(lid) in selected_logo_ids]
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
        flash(_('Footer logos updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update footer logos: %s", exc)
        flash(_('Error updating footer logos'), 'error')

    return _redirect_to_admin_tab('sidebar-footer-content')


@app.route('/admin/add_license', methods=['POST'])
@login_required
def add_license() -> Response:
    check_manager_user()
    form = LicenseForm()
    if form.validate_on_submit():
        Admin.add_license(
            form.spdx_id.data,
            form.uri.data,
            form.label.data,
            form.category.data)
        flash(_('License added successfully.'), 'success')
    else:
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
    return _redirect_to_admin_tab('sidebar-licenses')


@app.route('/admin/delete_license/<int:license_id>', methods=['POST'])
@login_required
def delete_license(license_id: int) -> Response:
    check_manager_user()
    Admin.delete_license(license_id)
    flash(_('License deleted successfully.'), 'success')
    return _redirect_to_admin_tab('sidebar-licenses')


class _TempFileStream:
    """Stream a temporary file in chunks and delete it on close."""

    def __init__(self, filepath: str, chunk_size: int = 65536) -> None:
        self._filepath = filepath
        self._chunk_size = chunk_size
        # pylint: disable=consider-using-with
        self._handle: Optional[Any] = open(filepath, 'rb')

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
        if self._handle is not None:
            try:
                self._handle.close()
            finally:
                self._handle = None
        if os.path.exists(self._filepath):
            try:
                os.remove(self._filepath)
            except OSError:
                pass

    def __del__(self) -> None:
        self.close()


@app.route('/admin/backup_db')
@login_required
def backup_db() -> Response:
    check_admin_user()
    try:
        filepath, download_name = create_db_backup(current_app.config)
        safe_name = secure_filename(download_name) or 'backup.dump'
        return Response(
            _TempFileStream(filepath),
            mimetype='application/octet-stream',
            headers={
                'Content-Disposition':
                f'attachment; filename="{safe_name}"'})
    except subprocess.TimeoutExpired:
        app.logger.error("Database backup timed out.")
        flash(
            _('Database backup timed out. Check logs for details.'),
            'danger')
    except subprocess.CalledProcessError as exc:
        app.logger.error("Database backup failed: %s", exc.stderr)
        flash(_('Database backup failed. Check logs for details.'), 'danger')
    except Exception as exc:
        app.logger.error("Unexpected error during backup: %s", exc)
        flash(
            _('An unexpected error occurred. Check logs for details.'),
            'danger')

    return _redirect_to_admin_tab('sidebar-database')


@app.route('/admin/restore_db', methods=['POST'])
@login_required
def restore_db() -> Response:
    check_admin_user()
    if 'sql_file' not in request.files:
        flash(_('No file part'), 'danger')
        return _redirect_to_admin_tab('sidebar-database')

    file = request.files['sql_file']
    if not file.filename:
        flash(_('No selected file'), 'danger')
        return _redirect_to_admin_tab('sidebar-database')

    try:
        restore_db_backup(file, current_app.config)
        cache.clear()
        flash(_('Database restored successfully.'), 'success')
    except ValueError:
        flash(_('Invalid dump file. Please upload a .dump backup.'), 'danger')
    except subprocess.TimeoutExpired:
        app.logger.error("Database restore timed out.")
        flash(
            _('Database restore timed out. Check logs for details.'),
            'danger')
    except subprocess.CalledProcessError as exc:
        app.logger.error("Database restore failed: %s", exc.stderr)
        flash(_('Database restore failed. Check logs for details.'), 'danger')
    except Exception as exc:
        app.logger.error("Unexpected error during restore: %s", exc)
        flash(
            _('An unexpected error occurred. Check logs for details.'),
            'danger')

    return _redirect_to_admin_tab('sidebar-database')


@app.route(
    '/admin/delete_link/<int:link_id>/<tab>/<entry>', methods=['POST'])
@login_required
def delete_link(link_id: int, tab: str, entry: str) -> Response:
    check_manager_user()
    Admin.delete_link(link_id)
    flash(_('Link deleted successfully'), 'success')
    return redirect(url_for('admin', tab=tab, entry=entry))


@app.route('/admin/add_link/', methods=['POST'])
@login_required
def add_link() -> Response:
    check_manager_user()
    try:
        params = {
            'domain': request.form.get('domain', type=int),
            'range': request.form.get('range', type=int),
            'prop': request.form.get('property', type=int),
            'role': request.form.get('role', default=0, type=int),
            'sortorder': Admin.check_sortorder()}

        if all(v is not None for v in [
                params['domain'], params['range'], params['prop']]):
            Admin.add_link(params)
            flash(_('Link added successfully'), 'success')
        else:
            raise ValueError("Missing required link parameters")
    except (ValueError, TypeError) as exc:
        app.logger.warning("Invalid link attempt: %s", exc)
        flash(_('Failed to add link: Invalid data provided'), 'error')

    return redirect(
        url_for(
            'admin',
            tab=request.form.get('tab', ''),
            entry=request.form.get('entry', '')))


def _extract_fields_from_request(
        fields: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract and validate fields from request.form based on config."""
    data: dict[str, Any] = {}
    for field in fields:
        key = field['key']
        if field.get('translatable'):
            for lang_code in g.available_languages.keys():
                lang_key = f"{key}_{lang_code}"
                if lang_key in request.form:
                    data[lang_key] = request.form.get(lang_key, '')
            if key in request.form:
                data[key] = request.form.get(key, '')
        elif field.get('type') == 'select':
            raw_val = request.form.get(key, '')
            data[key] = int(raw_val) if raw_val.isdigit() else None
        elif field.get('type') == 'url':
            url_val = request.form.get(key, '').strip()
            if url_val and not is_valid_http_url(url_val):
                raise ValueError(
                    _('Website URL must use http:// or https://.'))
            data[key] = url_val
        else:
            data[key] = request.form.get(key, '')
    return data


@app.route('/admin/add_entry', methods=['POST'])
@login_required
def add_entry() -> Response:
    """Save a new config entity dynamically from category fields."""
    check_manager_user()
    category = request.form.get('category', '')
    if category not in g.config_classes_map:
        flash(_('Invalid category.'), 'danger')
        return _redirect_to_admin_tab('sidebar-projects-content')

    current_tab = f'nav-{category}'
    fields_for_category = g.admin_fields.get(current_tab, [])

    form_data: dict[str, Any] = {'category': category}
    try:
        form_data.update(_extract_fields_from_request(fields_for_category))
        new_id = Admin.add_entry(form_data)
        flash(_('Entry added successfully!'), 'success')
        return redirect(
            url_for('admin', tab=current_tab, entry=f'{current_tab}{new_id}'))
    except ValueError as exc:
        flash(str(exc), 'danger')
    except Admin.TooManyMainProjects:
        flash(
            _('Error adding entry %(name)s: Only one main project allowed',
              name=form_data.get('name', '')),
            'danger')
    except Exception as exc:
        app.logger.error("Failed to add entry: %s", exc)
        flash(_('Error adding entry.'), 'danger')
    return redirect(url_for('admin', tab=current_tab))


@app.route('/admin/delete_entry/<int:id_>/<tab>', methods=['POST'])
@login_required
def delete_entry(id_: int, tab: str) -> Response:
    check_manager_user()
    main_project_id = g.config_classes.get('main-project', 5)
    if Admin.get_config_class_by_id(id_) == main_project_id:
        flash(_('Main Project cannot be deleted'), 'danger')
        return redirect(url_for('admin', tab=tab))
    Admin.delete_entry(id_)
    flash(_('Entry deleted successfully!'), 'success')
    return redirect(url_for('admin', tab=tab))


@app.route('/edit_entry', methods=['POST'])
@login_required
def edit_entry() -> Response:
    """Update an existing config entity dynamically from form fields."""
    check_manager_user()
    config_id = request.form.get('config_id', type=int)
    if config_id is None:
        flash(_('Configuration ID is required'), 'danger')
        return _redirect_to_admin_tab('sidebar-projects-content')

    current_tab = request.form.get('current_tab', '')
    if not current_tab:
        class_id = Admin.get_config_class_by_id(config_id)
        class_to_target: dict[int | None, str] = {
            g.config_classes.get('main-project'): 'nav-main-project',
            g.config_classes.get('project'): 'nav-projects',
            g.config_classes.get('person'): 'nav-persons',
            g.config_classes.get('institution'): 'nav-institutions',
            g.config_classes.get('attribute'): 'nav-attributes'}
        current_tab = class_to_target.get(class_id, '')

    fields_for_category = g.admin_fields.get(current_tab, [])
    form_data: dict[str, Any] = {'config_id': config_id}
    try:
        form_data.update(_extract_fields_from_request(fields_for_category))
        name = form_data.get('name', '')
        Admin.edit_entry(form_data)
        flash(_('"%(name)s" updated successfully', name=name), 'success')
    except ValueError as exc:
        flash(str(exc), 'danger')
    except Exception as exc:
        app.logger.error("Entry update failed: %s", exc)
        flash(_('Error updating entry.'), 'danger')

    return redirect(
        url_for(
            'admin',
            entry=request.form.get('current_entry'),
            tab=request.form.get('current_tab'),
            _external=False))


@app.route('/admin/edit_map', methods=['POST'])
@login_required
def edit_map() -> Response:
    check_manager_user()
    form = MapForm()
    if not form.validate_on_submit():
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
        return _redirect_to_admin_tab('sidebar-maps')

    raw_map_id = form.map_id.data
    if not raw_map_id:
        flash(_('Map ID is required'), 'danger')
        return _redirect_to_admin_tab('sidebar-maps')

    try:
        map_id = int(raw_map_id)
        if not check_if_map_id_exist(map_id):
            flash(_('Map not found.'), 'danger')
            return _redirect_to_admin_tab('sidebar-maps')

        form_data: dict[str, str] = {
            'name': form.name.data or '',
            'display_name': form.displayname.data or '',
            'sortorder': str(form.inputorder.data or 0),
            'tilestring': form.description.data or '',
            'map_id': str(map_id)}
        Admin.update_map(form_data)
        flash(_('Map updated successfully'), 'success')
    except ValueError:
        flash(_('Invalid Map ID format'), 'danger')
    except Exception as exc:
        app.logger.error("Map update failed: %s", exc)
        flash(_('Error updating map.'), 'danger')

    return _redirect_to_admin_tab('sidebar-maps')


@app.route('/admin/add_map', methods=['POST'])
@login_required
def add_map() -> Response:
    check_manager_user()
    form = MapForm()
    if not form.validate_on_submit():
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
        return _redirect_to_admin_tab('sidebar-maps')

    data: dict[str, str] = {
        'name': form.name.data or '',
        'display_name': form.displayname.data or '',
        'sort_order': str(form.inputorder.data or 0),
        'tile_string': form.description.data or ''}
    try:
        map_id = Admin.add_new_map(data)
        flash(
            _('Map %(name)s with ID %(id)s added successfully!',
              name=data['name'], id=map_id),
            'success')
    except Exception as exc:
        app.logger.error("Failed to add map: %s", exc)
        flash(_('Error adding map.'), 'danger')

    return _redirect_to_admin_tab('sidebar-maps')


@app.route('/admin/delete_map/<int:map_id>', methods=['POST'])
@login_required
def delete_map(map_id: int) -> Response:
    check_manager_user()
    try:
        Admin.delete_map(map_id)
        flash(_('Map deleted successfully!'), 'success')
    except Exception as exc:
        app.logger.error("Failed to delete map %s: %s", map_id, exc)
        flash(_('Error deleting map.'), 'danger')
    return _redirect_to_admin_tab('sidebar-maps')


@app.route('/admin/choose_index_background', methods=['POST'])
@login_required
def choose_index_background() -> Response:
    check_manager_user()
    img_map = request.form.get('imgmap', '').strip()
    if img_map not in {'map', 'image'}:
        flash(_('Invalid background type selection.'), 'danger')
        return _redirect_to_admin_tab('sidebar-index-page-options')

    default_img = request.form.get('default_img', '').strip()
    if default_img:
        parsed_img = urlparse(default_img)
        if ('..' in default_img or '\\' in default_img
                or default_img.startswith('//') or bool(parsed_img.scheme)):
            flash(_('Invalid background image selection.'), 'danger')
            return _redirect_to_admin_tab('sidebar-index-page-options')

    map_sel = request.form.get('mapselection', '').strip()
    if map_sel.isdigit():
        g.settings.index_map = int(map_sel)
    g.settings.index_img = default_img
    g.settings.img_map = img_map
    g.settings.greyscale = request.form.get('greyscale') == 'on'
    try:
        g.settings.save_to_db()
        flash(_('Index background updated successfully'), 'success')
    except Exception as exc:
        app.logger.error("Failed to set index background: %s", exc)
        flash(_('Error updating settings'), 'error')

    return _redirect_to_admin_tab('sidebar-index-page-options')


@app.route('/admin/update_class_visibility', methods=['POST'])
@login_required
def update_class_visibility() -> Response:
    check_manager_user()
    g.settings.shown_classes = request.form.getlist('shown_classes')
    g.settings.hidden_classes = request.form.getlist('hidden_classes')

    def parse_ids(name: str) -> list[int]:
        raw = request.form.get(name, '')
        if not raw:
            return []
        res = []
        for item in raw.split(','):
            val = item.strip()
            if val:
                if not val.isdigit():
                    raise ValueError(val)
                res.append(int(val))
        return res

    try:
        g.settings.shown_types = parse_ids('shown_types')
        g.settings.hidden_types = parse_ids('hidden_types')
        g.settings.shown_ids = parse_ids('shown_ids')
        g.settings.hidden_ids = parse_ids('hidden_ids')
    except ValueError:
        flash(
            _('Invalid ID format. Please use comma-separated integers.'),
            'danger')
        return _redirect_to_admin_tab('sidebar-visibility-settings')

    try:
        g.settings.save_to_db()
        flash(_('Class visibility updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update class visibility: %s", exc)
        flash(_('Error updating class visibility settings.'), 'danger')
    return _redirect_to_admin_tab('sidebar-visibility-settings')


@app.route('/sortlinks', methods=['POST'])
@login_required
def sort_links() -> tuple[Response, int] | Response:
    check_manager_user()
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No JSON data received'}), 400

        table = data.get('table')
        if table not in {'links', 'maps'}:
            return jsonify({'error': f'Invalid table: {table}'}), 400

        criteria = data.get('criteria')
        if not isinstance(criteria, list):
            return jsonify({'error': 'Criteria must be a list'}), 400

        update_sort_order(
            table,
            [{'order': int(row['order']), 'id': int(row['id'])}
             for row in criteria])
    except (ValueError, KeyError):
        return jsonify({'error': 'Invalid data format.'}), 400
    except Exception:
        app.logger.exception('Failed to update sort order')
        return jsonify({'error': 'Database error occurred'}), 500
    return jsonify({'status': 'ok'})


@app.route('/admin/update_general_settings', methods=['POST'])
@login_required
def update_general_settings() -> Response:
    check_manager_user()
    form = GeneralSettingsForm()
    all_languages = app.config.get('LANGUAGES', {})
    form.selectedLanguages.choices = list(all_languages.items())
    form.preferredLanguage.choices = list(all_languages.items())

    if not form.validate_on_submit():
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
        return _redirect_to_admin_tab('sidebar-general-settings-group')

    g.settings.darkmode = bool(form.darkMode.data)
    g.settings.access_restriction = bool(form.accessRestriction.data)
    g.settings.language_selector = bool(form.languageSelection.data)
    g.settings.selected_languages = form.selectedLanguages.data or ['en']
    g.settings.preferred_language = form.preferredLanguage.data or 'en'
    try:
        g.settings.save_to_db()
        flash(_('General settings updated successfully'), 'info')
    except Exception as exc:
        app.logger.error("Failed to update general settings: %s", exc)
        flash(_('Error updating general settings.'), 'danger')
    return _redirect_to_admin_tab('sidebar-general-settings-group')


@app.route('/reset', methods=['POST'])
@login_required
def reset() -> Response:
    check_admin_user()
    if (not current_app.config.get('DEBUG') and
            not current_app.config.get('TESTING')):
        flash(
            _('Reset is only allowed in debug or testing mode.'),
            'danger')
        return redirect(url_for('admin'))
    make_reset()
    flash(_('reset database'), 'info')
    return redirect(url_for('admin'))


def make_reset() -> None:
    if (not current_app.config.get('DEBUG') and
            not current_app.config.get('TESTING')):
        app.logger.warning(
            'Attempted to reset database outside of DEBUG/TESTING mode.')
        return
    reset_database(current_app.root_path, current_app.config)


@app.route('/admin/clear-cache', methods=['POST'])
@login_required
def clear_cache() -> Response:
    check_manager_user()
    cache.clear()
    flash(_('cache cleared'), 'success')
    return _redirect_to_admin_tab('sidebar-cache-options')


@app.route("/admin/warm-entity-cache", methods=['POST'])
@login_required
def warm_entity_cache() -> Response:
    """Cache all entities that are not cached yet."""
    trigger_cache_warmup('warm')
    return _redirect_to_admin_tab('sidebar-cache-options')


@app.route("/admin/refresh-stale-entities", methods=['POST'])
@login_required
def refresh_stale_entities() -> Response:
    """Refetch entities older than the maximum age and cache new ones."""
    trigger_cache_warmup('stale')
    return _redirect_to_admin_tab('sidebar-cache-options')


@app.route("/admin/refresh-entity-cache", methods=['POST'])
@login_required
def refresh_entity_cache() -> Response:
    """Refetch every entity regardless of its age."""
    trigger_cache_warmup('refresh')
    return _redirect_to_admin_tab('sidebar-cache-options')


@app.route('/admin/cache-status')
@login_required
def cache_status() -> Response:
    """Return live job progress as JSON for the cache dashboard."""
    check_manager_user()
    return jsonify(
        entities=entity_job().status(),
        vocabulary=get_vocabulary_cache_status())


def trigger_cache_warmup(mode: str = 'warm') -> None:
    """Start the detached entity warm-up and report the outcome."""
    check_manager_user()
    case_study_ids = list(getattr(g, 'case_study_ids', None) or [])
    try:
        if start_entity_warmup(mode, case_study_ids):
            flash(
                _('Entity cache warm-up started in background.'), 'success')
        else:
            flash(_('An entity cache warm-up is already running.'), 'info')
    except Exception:
        app.logger.exception('Failed to start entity cache warm-up')
        flash(_('Could not start entity cache warm-up.'), 'danger')


def _warm_system_api_cache(
        case_study_ids: list[int],
        api_headers: dict[str, str]) -> None:
    """Warm core OpenAtlas API caches outside or during test requests."""
    with app.app_context():
        g.api_headers = api_headers
        for fn in (
                ApiAccess.get_type_tree,
                ApiAccess.get_case_studies,
                ApiAccess.get_files_of_entities,
                ApiAccess.get_map_overlays,
                ApiAccess.get_entities_count_by_case_studies):
            try:
                fn()
            except Exception as exc:
                app.logger.warning('API warmup failed for %s: %s', fn, exc)
        for case_study in case_study_ids:
            try:
                ApiAccess.get_entities_count_by_case_studies(case_study)
            except Exception as exc:
                app.logger.warning(
                    'Case study count warmup failed for %s: %s',
                    case_study, exc)


@app.route('/admin/refresh-system-cache', methods=['POST'])
@login_required
def refresh_system_cache() -> Response:
    """Refresh general API caches and start full vocabulary preloading."""
    check_manager_user()
    cache.delete_memoized(ApiAccess.get_type_tree)
    cache.delete_memoized(ApiAccess.get_case_studies)
    cache.delete_memoized(ApiAccess.get_files_of_entities)
    cache.delete_memoized(ApiAccess.get_map_overlays)
    cache.delete_memoized(ApiAccess.get_system_class_count)
    cache.delete_memoized(ApiAccess.get_entities_count_by_case_studies)

    case_study_ids = list(getattr(g, 'case_study_ids', []))
    api_headers = dict(getattr(g, 'api_headers', {}))
    if current_app.config.get('TESTING'):
        _warm_system_api_cache(case_study_ids, api_headers)
    else:
        threading.Thread(
            target=_warm_system_api_cache,
            args=(case_study_ids, api_headers),
            daemon=True).start()

    flash(_('system cache refreshed'), 'success')
    try:
        if start_vocabulary_refresh():
            flash(
                _('Vocabulary cache preload started in background.'),
                'success')
        else:
            flash(_('Vocabulary cache preload is already running.'), 'info')
    except Exception:
        app.logger.exception('Failed to start vocabulary cache preload')
        flash(_('Could not start vocabulary cache preload.'), 'danger')
    return _redirect_to_admin_tab('sidebar-cache-options')


@app.route('/uploads/logos/<filename>')
def uploaded_logo(filename: str) -> Response:
    return send_uploaded_file(app.root_path, 'logos', filename)


@app.route('/uploads/assets/<filename>')
def uploaded_asset(filename: str) -> Response:
    return send_uploaded_file(app.root_path, 'assets', filename)


@app.route('/uploads/team/<filename>')
def uploaded_team(filename: str) -> Response:
    return send_uploaded_file(app.root_path, 'team', filename)


@app.route('/uploads/icons/<filename>')
def uploaded_icon(filename: str) -> Response:
    return send_uploaded_file(app.root_path, 'icons', filename)


@app.route('/uploads/favicon.ico')
def uploaded_favicon() -> Response:
    return send_uploaded_file(app.root_path, '', 'favicon.ico')


def _flash_form_errors(form: Any) -> None:
    for field, errors in form.errors.items():
        for error in errors:
            flash(f"{getattr(form, field).label.text}: {error}", 'danger')


def _validate_upload_target(
        file: Any,
        file_type: str,
        upload_folder: str) -> tuple[Optional[str], Optional[str]]:
    """Validate uploaded filename, SVG safety, and target path."""
    if not file or not file.filename:
        return None, None
    filename = secure_filename(file.filename)
    if not is_allowed_upload(filename, file_type):
        return None, _('Invalid file extension.')
    if filename.lower().endswith('.svg') and not is_safe_svg(file):
        return None, _('Unsafe SVG content detected.')

    upload_path = os.path.join(
        app.root_path, '..', 'uploads', upload_folder)
    os.makedirs(upload_path, exist_ok=True)
    dest_path = os.path.join(upload_path, filename)
    if os.path.exists(dest_path):
        return None, _('A file with this name already exists.')
    return dest_path, None


@app.route('/admin/upload_file', methods=['POST'])
@login_required
def upload_file() -> Response:
    check_manager_user()
    form = FileUploadForm()
    file_type = request.form.get('file_type', 'logo')

    if file_type not in FILE_TYPE_CONFIG:
        flash(_('Invalid file type.'), 'danger')
        return _redirect_to_admin_tab('sidebar-file-management-group')

    upload_folder, _static_folder, default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        _flash_form_errors(form)
        return _redirect_to_admin_tab(default_tab)

    file = form.file.data
    dest_path, error_msg = _validate_upload_target(
        file, file_type, upload_folder)
    if error_msg:
        flash(error_msg, 'danger')
        return _redirect_to_admin_tab(default_tab)

    if dest_path is not None and file and file.filename:
        filename = os.path.basename(dest_path)
        file.save(dest_path)
        try:
            add_file_to_db(filename, file_type, is_default=False)
        except Exception as exc:
            app.logger.error("Failed to record uploaded file: %s", exc)
            if os.path.exists(dest_path):
                os.remove(dest_path)
            flash(_('Error saving uploaded file.'), 'danger')
            return _redirect_to_admin_tab(default_tab)

        if file_type == 'logo':
            cache.delete('logo_id_to_filename_map')
        flash(_(
            '%(type)s "%(name)s" uploaded successfully.',
            type=file_type.capitalize(), name=filename), 'success')

    return _redirect_to_admin_tab(default_tab)


def _validate_rename_paths(
        safe_old: str,
        safe_new: str,
        file_type: str,
        upload_folder: str,
        static_sub: str) -> tuple[Optional[tuple[str, str]], Optional[str]]:
    """Validate source and destination paths for file renaming."""
    error: Optional[str] = None
    static_path = os.path.join(app.static_folder or '', static_sub)
    uploads_path = os.path.join(app.root_path, '..', 'uploads', upload_folder)
    old_filepath = os.path.join(uploads_path, safe_old)
    new_filepath = os.path.join(uploads_path, safe_new)

    if not safe_old or not safe_new or not is_allowed_upload(
            safe_new, file_type):
        error = _('Invalid filename or extension.')
    elif (os.path.splitext(safe_old)[1].lower()
            != os.path.splitext(safe_new)[1].lower()):
        error = _('Cannot change file extension when renaming.')
    elif os.path.exists(os.path.join(static_path, safe_old)):
        error = _('Cannot rename default files.')
    elif not os.path.exists(old_filepath):
        error = _('Original file not found.')
    elif safe_new.lower().endswith('.svg') and not is_safe_svg_file(
            old_filepath):
        error = _('Unsafe SVG content detected.')
    elif os.path.exists(new_filepath):
        error = _('A file with the new name already exists.')

    if error is not None:
        return None, error
    return (old_filepath, new_filepath), None


@app.route('/admin/rename_file', methods=['POST'])
@login_required
def rename_file() -> Response:
    check_manager_user()
    form = FileRenameForm()
    file_type = request.form.get('file_type', 'logo')

    if file_type not in FILE_TYPE_CONFIG:
        flash(_('Invalid file type.'), 'danger')
        return _redirect_to_admin_tab('sidebar-file-management-group')

    upload_folder, static_sub, default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        _flash_form_errors(form)
        return _redirect_to_admin_tab(default_tab)

    safe_old = secure_filename(form.old_name.data or '')
    safe_new = secure_filename(form.new_name.data or '')
    paths, error_msg = _validate_rename_paths(
        safe_old, safe_new, file_type, upload_folder, static_sub)
    if error_msg or paths is None:
        flash(error_msg or _('Invalid filename or extension.'), 'danger')
        return _redirect_to_admin_tab(default_tab)

    old_filepath, new_filepath = paths
    try:
        os.rename(old_filepath, new_filepath)
        try:
            rename_file_in_db(safe_old, safe_new, file_type)
        except Exception:
            os.rename(new_filepath, old_filepath)
            raise
        if file_type == 'logo':
            cache.delete('logo_id_to_filename_map')
        flash(_(
            '%(type)s renamed from "%(old)s" to "%(new)s".',
            type=file_type.capitalize(),
            old=safe_old,
            new=safe_new), 'success')
    except Exception as exc:
        app.logger.error("Error renaming file: %s", exc)
        flash(_('Error renaming file.'), 'danger')

    return _redirect_to_admin_tab(default_tab)


@app.route('/admin/delete_file', methods=['POST'])
@login_required
def delete_file() -> Response:
    check_manager_user()
    form = FileDeleteForm()
    file_type = request.form.get('file_type', 'logo')

    if file_type not in FILE_TYPE_CONFIG:
        flash(_('Invalid file type.'), 'danger')
        return _redirect_to_admin_tab('sidebar-file-management-group')

    upload_folder, _static_sub, default_tab = FILE_TYPE_CONFIG[file_type]
    if not form.validate_on_submit():
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
        return _redirect_to_admin_tab(default_tab)

    filename = secure_filename(form.filename.data or '')
    uploads_path = os.path.join(app.root_path, '..', 'uploads', upload_folder)
    filepath_uploads = os.path.join(uploads_path, filename)

    if os.path.exists(filepath_uploads):
        try:
            with transaction():
                delete_file_from_db(filename, file_type)
                os.remove(filepath_uploads)
            if file_type == 'logo':
                cache.delete('logo_id_to_filename_map')
            flash(_(
                '%(type)s "%(name)s" deleted successfully.',
                type=file_type.capitalize(), name=filename), 'success')
        except Exception as exc:
            app.logger.error("Error deleting file: %s", exc)
            flash(_('Error deleting file.'), 'danger')
    else:
        delete_file_from_db(filename, file_type)
        if file_type == 'logo':
            cache.delete('logo_id_to_filename_map')
        flash(_(
            'Default %(type)s "%(name)s" deactivated.',
            type=file_type.capitalize(), name=filename), 'success')

    return _redirect_to_admin_tab(default_tab)


@app.route('/admin/update_file_license', methods=['POST'])
@login_required
def update_file_license() -> Response:
    check_manager_user()
    form = FileLicenseForm()
    form.license_id.choices = [
        (lic['id'], lic['label']) for lic in Admin.get_licenses()]
    form.license_id.choices.insert(0, (0, _('Select License...')))

    file_type = request.form.get('file_type', 'logo')
    default_tab = FILE_TYPE_CONFIG.get(
        file_type, ('', '', 'sidebar-file-management-group'))[2]

    if not form.validate_on_submit():
        for field, errors in form.errors.items():
            for error in errors:
                flash(f"{getattr(form, field).label.text}: {error}", 'danger')
        return _redirect_to_admin_tab(default_tab)

    Admin.update_file_license(
        form.filename.data or '',
        form.license_id.data,
        form.attribution.data,
        file_type=file_type)
    flash(_(
        '%(type)s license updated successfully.',
        type=file_type.capitalize()), 'success')
    return _redirect_to_admin_tab(default_tab)


def _parse_publication_payload() -> tuple[dict[str, Any], list[int]]:
    data = request.form.to_dict()
    url = (data.get('url') or '').strip()
    if url and not is_valid_http_url(url):
        raise ValueError(_('Publication URL must use http:// or https://.'))
    year_raw = (data.get('year') or '').strip()
    if year_raw:
        int(year_raw)
    file_raw = (data.get('file_id') or '').strip()
    if file_raw:
        int(file_raw)
    entity_ids = [int(i) for i in request.form.getlist('projects')]
    return data, entity_ids


@app.route('/admin/add_publication', methods=['POST'])
@login_required
def add_pub() -> Response:
    check_manager_user()
    try:
        data, entity_ids = _parse_publication_payload()
    except ValueError as exc:
        flash(str(exc), 'danger')
        return _redirect_to_admin_tab('sidebar-about-publications')

    try:
        with transaction():
            pub_id = add_publication(data)
            link_publication_to_entities(pub_id, entity_ids)
        flash(_('Publication added successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to add publication: %s", exc)
        flash(_('Error adding publication.'), 'danger')
    return _redirect_to_admin_tab('sidebar-about-publications')


@app.route('/admin/edit_publication', methods=['POST'])
@login_required
def edit_pub() -> Response:
    check_manager_user()
    pub_id_str = request.form.get('id')
    if not pub_id_str:
        flash(_('No publication ID provided.'), 'danger')
        return _redirect_to_admin_tab('sidebar-about-publications')

    try:
        pub_id = int(pub_id_str)
        data, entity_ids = _parse_publication_payload()
    except ValueError:
        flash(_('Invalid publication input.'), 'danger')
        return _redirect_to_admin_tab('sidebar-about-publications')

    try:
        with transaction():
            update_publication(pub_id, data)
            link_publication_to_entities(pub_id, entity_ids)
        flash(_('Publication updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update publication %s: %s", pub_id, exc)
        flash(_('Error updating publication.'), 'danger')
    return _redirect_to_admin_tab('sidebar-about-publications')


@app.route('/admin/delete_publication/<int:pub_id>', methods=['POST'])
@login_required
def delete_pub(pub_id: int) -> Response:
    check_manager_user()
    try:
        delete_publication(pub_id)
        flash(_('Publication deleted successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to delete publication %s: %s", pub_id, exc)
        flash(_('Error deleting publication.'), 'danger')
    return _redirect_to_admin_tab('sidebar-about-publications')


@app.route('/admin/import_doi', methods=['POST'])
@login_required
def import_doi() -> tuple[Response, int] | Response:
    check_manager_user()
    doi = request.form.get('doi', '')
    metadata = fetch_doi_metadata(doi)
    if metadata:
        return jsonify(metadata)
    return jsonify({'error': _('Could not fetch metadata for this DOI.')}), 400


@app.route('/admin/update_publication_types', methods=['POST'])
@login_required
def update_pub_types() -> Response:
    check_manager_user()
    types_str = request.form.get('publication_types', '')
    types = [t.strip() for t in types_str.split(',') if t.strip()]
    g.settings.publication_types = types
    try:
        g.settings.save_to_db()
        flash(_('Publication types updated successfully.'), 'success')
    except Exception as exc:
        app.logger.error("Failed to update publication types: %s", exc)
        flash(_('Error updating publication types'), 'error')

    return _redirect_to_admin_tab('sidebar-about-publications')
