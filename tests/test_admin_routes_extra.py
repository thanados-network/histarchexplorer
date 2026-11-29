import io
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient


def test_admin_additional_routes(authenticated_client: FlaskClient):
    authenticated_client.post('/admin/add_license', data={
        'spdx_id': 'CC-BY-4.0',
        'uri': 'http://uri.example.com',
        'label': 'CC BY 4.0',
        'category': 'LICENSE'})

    with patch('histarchexplorer.models.admin.Admin.update_file_license'):
        rv = authenticated_client.post('/admin/update_file_license', data={
            'filename': 'test.png',
            'file_type': 'logo',
            'license_id': '1',
            'attribution': 'Test'}, follow_redirects=True)
        assert rv.status_code == 200

    with patch('histarchexplorer.models.admin.Admin.delete_license'):
        rv = authenticated_client.post(
            '/admin/delete_license/1', follow_redirects=True)
        assert rv.status_code == 200

    data = {'sql_file': (io.BytesIO(b"PGDMP\x01\x00"), 'test.dump')}

    def _fake_restore(cmd, **_kwargs):
        from unittest.mock import MagicMock
        if cmd[0] == 'pg_restore' and '-l' in cmd:
            return MagicMock(
                returncode=0,
                stdout='6; 2615 1 SCHEMA - tng openatlas\n'
                       '220; 1259 2 TABLE tng system_settings openatlas\n')
        if cmd[0] == 'pg_restore' and '-f' in cmd:
            sql_path = cmd[cmd.index('-f') + 1]
            with open(sql_path, 'w', encoding='utf-8') as handle:
                handle.write('CREATE TABLE tng.system_settings (k text);\n')
        return MagicMock(returncode=0)

    with patch('subprocess.run', side_effect=_fake_restore) as mock_run:
        rv = authenticated_client.post(
            '/admin/restore_db',
            data=data,
            content_type='multipart/form-data',
            follow_redirects=True)
        assert rv.status_code == 200
        assert mock_run.called

    rv = authenticated_client.post(
        '/admin/delete_link/1/sidebar-general/0', follow_redirects=True)
    assert rv.status_code == 200

    rv = authenticated_client.post(
        '/admin/add_link/',
        data={'domain': 1, 'property': 1, 'range': 1, 'role': 1},
        follow_redirects=True)
    assert rv.status_code == 200

    with patch('histarchexplorer.models.admin.Admin.delete_map'):
        rv = authenticated_client.post(
            '/admin/delete_map/1', follow_redirects=True)
        assert rv.status_code == 200

    rv = authenticated_client.post('/sortlinks', json={
        'table': 'links',
        'criteria': [{'order': 1, 'id': 1}]}, follow_redirects=True)
    assert rv.status_code == 200

    with patch('histarchexplorer.views.admin.system.make_reset'):
        rv = authenticated_client.post('/reset', follow_redirects=True)
        assert rv.status_code == 200

    rv = authenticated_client.post('/admin/clear-cache', follow_redirects=True)
    assert rv.status_code == 200

    with patch('subprocess.Popen'):
        rv = authenticated_client.post(
            '/admin/warm-entity-cache', follow_redirects=True)
        assert rv.status_code == 200


def test_admin_file_management(authenticated_client: FlaskClient):
    types = ['logo', 'asset', 'team', 'icon']
    for file_type in types:
        data = {
            'file': (io.BytesIO(b"data"), 'test.png'),
            'file_type': file_type}
        rv = authenticated_client.post(
            '/admin/upload_file',
            data=data,
            content_type='multipart/form-data',
            follow_redirects=True)
        assert rv.status_code == 200

        rv = authenticated_client.post('/admin/rename_file', data={
            'old_name': 'test.png',
            'new_name': 'new.png',
            'file_type': file_type}, follow_redirects=True)
        assert rv.status_code == 200

        rv = authenticated_client.post('/admin/delete_file', data={
            'filename': 'new.png',
            'file_type': file_type}, follow_redirects=True)
        assert rv.status_code == 200


def test_admin_asset_specific(authenticated_client: FlaskClient):
    rv = authenticated_client.post('/admin/rename_file', data={
        'old_name': 'a.png',
        'new_name': 'b.png',
        'file_type': 'asset'}, follow_redirects=True)
    assert rv.status_code == 200

    rv = authenticated_client.post('/admin/delete_file', data={
        'filename': 'b.png',
        'file_type': 'asset'}, follow_redirects=True)
    assert rv.status_code == 200

    rv = authenticated_client.post('/admin/update_file_license', data={
        'filename': 'a.png',
        'file_type': 'asset',
        'license_id': '1',
        'attribution': 'T'}, follow_redirects=True)
    assert rv.status_code == 200


@pytest.mark.slow
def test_admin_cache_routes(authenticated_client: FlaskClient):
    with patch('subprocess.Popen'):
        rv = authenticated_client.post(
            '/admin/warm-entity-cache', follow_redirects=True)
        assert rv.status_code == 200

    rv = authenticated_client.post(
        '/admin/refresh-entity-cache', follow_redirects=True)
    assert rv.status_code == 200

    rv = authenticated_client.post(
        '/admin/refresh-system-cache', follow_redirects=True)
    assert rv.status_code == 200

    rv = authenticated_client.post(
        '/admin/clear-cache', follow_redirects=True)
    assert rv.status_code == 200


def test_admin_view_with_entry(authenticated_client: FlaskClient):
    rv = authenticated_client.get(
        '/admin/nav-projects/1', follow_redirects=True)
    assert rv.status_code == 200


def test_admin_more_tabs(authenticated_client: FlaskClient):
    tabs = [
        'nav-main-project', 'nav-projects', 'nav-persons',
        'nav-institutions', 'nav-attributes', 'sidebar-maps',
        'sidebar-index-page-options', 'sidebar-database',
        'sidebar-cache-options', 'sidebar-content-group',
        'sidebar-logo-management', 'sidebar-icon-management',
        'sidebar-menu-management', 'sidebar-footer-content',
        'sidebar-file-management-group', 'sidebar-assets',
        'sidebar-legal-notice', 'sidebar-licenses', 'sidebar-team',
        'sidebar-about-publications', 'sidebar-colors',
        'sidebar-type-divisions', 'sidebar-visibility-settings']
    with patch('histarchexplorer.models.admin.Admin.delete_entry'):
        for tab in tabs:
            rv = authenticated_client.post(
                f'/admin/delete_entry/999/{tab}', follow_redirects=True)
            assert rv.status_code == 200


def test_order_predefined_filters_route(authenticated_client: FlaskClient):
    criteria = [
        {'order': '1', 'id': '11'},
        {'order': 2, 'id': 12}]
    with patch(
            'histarchexplorer.views.admin.data.'
            'update_predefined_filter_order') as mock_update:
        rv = authenticated_client.post(
            '/admin/predefined_filters/order',
            json={'criteria': criteria},
            follow_redirects=True)

    assert rv.status_code == 200
    assert rv.get_json() == {'status': 'ok'}
    mock_update.assert_called_once_with([
        {'order': 1, 'id': 11},
        {'order': 2, 'id': 12}])
