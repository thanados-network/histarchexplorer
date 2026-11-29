from unittest.mock import MagicMock, patch

import pytest
from flask.testing import FlaskClient


def test_admin_requires_login(client: FlaskClient) -> None:
    rv = client.get('/admin/')
    assert rv.status_code == 302


def test_admin_page(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.get('/admin/')
    assert rv.status_code == 200
    assert b'class="admin-body"' in rv.data
    assert b'<main class="col-lg-9' not in rv.data
    assert b'PORTAL READINESS' in rv.data
    assert b'/admin/site/general' in rv.data
    assert b'/admin/story/projects' in rv.data
    assert b'/admin/data/visibility' in rv.data
    assert b'/admin/media/logos' in rv.data
    assert b'/admin/system/cache' in rv.data


def test_admin_blueprint_pages_and_legacy_redirects(
        authenticated_client: FlaskClient) -> None:
    blueprint_pages = [
        '/admin/site/general',
        '/admin/site/start-page',
        '/admin/site/start-page?subtab=maps',
        '/admin/site/navigation',
        '/admin/site/footer',
        '/admin/site/legal-notice',
        '/admin/story/projects',
        '/admin/story/stakeholders',
        '/admin/story/publications',
        '/admin/story/about',
        '/admin/story/outcome',
        '/admin/data/visibility',
        '/admin/data/colors',
        '/admin/data/type-divisions',
        '/admin/data/filters',
        '/admin/data/vocabulary',
        '/admin/data/identifiers',
        '/admin/data/search',
        '/admin/media/logos',
        '/admin/media/icons',
        '/admin/media/team',
        '/admin/media/assets',
        '/admin/media/licenses',
        '/admin/system/cache',
        '/admin/system/database']
    for page in blueprint_pages:
        rv = authenticated_client.get(page)
        assert rv.status_code == 200, f'Failed on {page}'

    legacy_tabs = ['general', 'team', 'projects', 'maps', 'assets', 'system']
    for tab in legacy_tabs:
        rv_redir = authenticated_client.get(
            f'/admin/{tab}', follow_redirects=False)
        assert rv_redir.status_code == 302
        rv_dest = authenticated_client.get(
            f'/admin/{tab}', follow_redirects=True)
        assert rv_dest.status_code == 200

    assert authenticated_client.get(
        '/admin/does-not-exist-xyz').status_code == 404


def test_admin_database_page_hidden_and_forbidden_for_manager(
        client: FlaskClient) -> None:
    manager = MagicMock(
        is_authenticated=True, is_active=True, is_anonymous=False,
        id=2, username='mgr', group='manager')
    with patch('flask_login.utils._get_user', return_value=manager):
        rv_dash = client.get('/admin/')
        assert rv_dash.status_code == 200
        assert b'/admin/system/database' not in rv_dash.data
        assert client.get('/admin/system/database').status_code == 403


def test_admin_update_menu_management(
        authenticated_client: FlaskClient) -> None:
    data = {
        'menu_data': '{"about": {"show": true, "page_type": "individual"}}'
    }
    rv = authenticated_client.post('/admin/update_menu_management', data=data)
    assert rv.status_code == 302


def test_admin_update_legal_notice(
        authenticated_client: FlaskClient) -> None:
    data = {
        'legal_notice_de': 'Test DE',
        'legal_notice_en': 'Test EN'
    }
    rv = authenticated_client.post('/admin/update_legal_notice', data=data)
    assert rv.status_code == 302


def test_admin_add_available_color(
        authenticated_client: FlaskClient) -> None:
    data = {'new_color': '#ff0000'}
    rv = authenticated_client.post('/admin/add_available_color', data=data)
    assert rv.status_code == 302


def test_admin_delete_available_color(
        authenticated_client: FlaskClient) -> None:
    data = {'color_to_delete': '#ff0000'}
    rv = authenticated_client.post('/admin/delete_available_color', data=data)
    assert rv.status_code == 302


def test_admin_update_class_visibility(
        authenticated_client: FlaskClient) -> None:
    data = {'visibility_data': '{"place": true}'}
    rv = authenticated_client.post('/admin/update_class_visibility', data=data)
    assert rv.status_code == 302


def test_admin_clear_cache(authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post('/admin/clear-cache')
    assert rv.status_code == 302


@pytest.mark.slow
def test_admin_refresh_system_cache(
        authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post('/admin/refresh-system-cache')
    assert rv.status_code == 302


def test_admin_backup_db(authenticated_client: FlaskClient) -> None:
    # Might fail if pg_dump is unavailable; verify response status.
    rv = authenticated_client.post('/admin/backup_db')
    assert rv.status_code in (200, 302)
    rv.close()


def test_admin_update_entity_colors(authenticated_client: FlaskClient) -> None:
    data = {
        'entity_colors-places': '#ff0000',
        'entity_colors-types': '#00ff00'
    }
    rv = authenticated_client.post('/admin/update_entity_colors', data=data)
    assert rv.status_code == 302


def test_admin_add_license(authenticated_client: FlaskClient) -> None:
    data = {
        'license_name': 'Test License',
        'license_url': 'http://example.com',
        'spdx_id': 'Test-1.0',
        'uri': 'http://example.com/uri',
        'category': 'LICENSE',
        'label': 'Test Label'
    }
    rv = authenticated_client.post('/admin/add_license', data=data)
    assert rv.status_code == 302
