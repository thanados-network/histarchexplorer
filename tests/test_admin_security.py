import io
from unittest.mock import MagicMock, patch

from bcrypt import gensalt, hashpw
from flask import g
from flask.testing import FlaskClient
import pytest
import requests

from histarchexplorer.database.admin import (
    sanitize_richtext, update_file_license)
from histarchexplorer.models.config import add_display
from histarchexplorer.models.user import User
from histarchexplorer.services.admin_files import is_safe_svg


def test_restore_db_rejects_sql_and_non_pgdmp(
        authenticated_client: FlaskClient) -> None:
    for filename, payload in [
            ('evil.sql', b'\\g |id'),
            ('fake.dump', b'SELECT 1;')]:
        data = {'sql_file': (io.BytesIO(payload), filename)}
        with patch('subprocess.run') as mock_run:
            rv = authenticated_client.post(
                '/admin/restore_db',
                data=data,
                content_type='multipart/form-data',
                follow_redirects=True)
            assert rv.status_code == 200
            assert b'Invalid dump file' in rv.data
            mock_run.assert_not_called()


def test_restore_db_accepts_pgdmp_single_transaction(
        authenticated_client: FlaskClient) -> None:
    data = {'sql_file': (io.BytesIO(b'PGDMP\x01\x00test'), 'backup.dump')}
    with patch('subprocess.run') as mock_run:
        rv = authenticated_client.post(
            '/admin/restore_db',
            data=data,
            content_type='multipart/form-data',
            follow_redirects=True)
        assert rv.status_code == 200
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]
        assert cmd[0] == 'pg_restore'
        assert '--single-transaction' in cmd
        assert '--exit-on-error' in cmd


def test_db_ops_require_admin_role(client: FlaskClient) -> None:
    manager = MagicMock(
        is_authenticated=True, is_active=True, is_anonymous=False,
        id=2, username='mgr', group='manager')
    with patch('flask_login.utils._get_user', return_value=manager):
        assert client.get('/admin/backup_db').status_code == 403
        assert client.post('/admin/restore_db', data={}).status_code == 403
        assert client.post('/reset').status_code == 403


def test_sanitize_richtext_not_reversed_by_add_display(app_instance) -> None:
    raw = '&lt;img src=x onerror=alert(1)&gt;'
    cleaned = sanitize_richtext(raw)
    with app_instance.test_request_context():
        g.language = 'en'
        g.preferred_language = 'en'
        displayed = add_display({'en': cleaned}, unescape=False)
    assert displayed['display']['label'] == '&lt;img src=x onerror=alert(1)&gt;'
    assert '<img' not in displayed['display']['label']


@pytest.mark.parametrize('path', [
    '/logout',
    '/refresh-cache/1',
    '/admin/delete_link/1/nav-projects/1',
    '/admin/add_link/',
    '/admin/delete_entry/1/nav-projects',
    '/edit_entry',
    '/reset'])
def test_mutating_routes_reject_get(
        authenticated_client: FlaskClient, path: str) -> None:
    rv = authenticated_client.get(path)
    assert rv.status_code == 405


def test_admin_tab_like_mutating_paths_do_not_mutate_on_get(
        authenticated_client: FlaskClient) -> None:
    with patch('histarchexplorer.models.admin.Admin.delete_map') as m_map, \
            patch('histarchexplorer.cache.clear') as m_clear, \
            patch('histarchexplorer.views.admin.trigger_cache_warmup') as m_w, \
            patch('histarchexplorer.views.admin.'
                  'start_vocabulary_refresh') as m_voc, \
            patch('histarchexplorer.views.admin.delete_publication') as m_pub:
        for path in [
                '/admin/delete_map/1',
                '/admin/clear-cache',
                '/admin/warm-entity-cache',
                '/admin/refresh-stale-entities',
                '/admin/refresh-entity-cache',
                '/admin/refresh-system-cache',
                '/admin/delete_publication/1']:
            rv = authenticated_client.get(path)
            assert rv.status_code == 200
        m_map.assert_not_called()
        m_clear.assert_not_called()
        m_w.assert_not_called()
        m_voc.assert_not_called()
        m_pub.assert_not_called()


def test_csrf_enforced_when_enabled(
        authenticated_client: FlaskClient, app_instance) -> None:
    prev = app_instance.config.get('WTF_CSRF_ENABLED')
    app_instance.config['WTF_CSRF_ENABLED'] = True
    try:
        rv = authenticated_client.post('/admin/clear-cache')
        assert rv.status_code == 400
    finally:
        app_instance.config['WTF_CSRF_ENABLED'] = prev


def test_svg_sanitizer_blocks_bypasses_and_allows_clean() -> None:
    class _FakeFile:
        def __init__(self, payload: bytes) -> None:
            self.stream = io.BytesIO(payload)

    payloads = [
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<a xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'xlink:href="&#x6a;avascript:alert(1)"><text>x</text></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<foreignObject><body onload="alert(1)"/></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<animate attributeName="href" to="javascript:alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<use href="data:image/svg+xml;base64,PHN2Zz4="/></svg>',
        b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<svg xmlns="http://www.w3.org/2000/svg"/>']
    for bad in payloads:
        assert is_safe_svg(_FakeFile(bad)) is False

    clean = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        b'<circle cx="5" cy="5" r="4"/></svg>')
    assert is_safe_svg(_FakeFile(clean)) is True


def test_uploaded_files_include_sandbox_csp(
        client: FlaskClient, tmp_path, app_instance) -> None:
    (tmp_path / 'app').mkdir()
    logos_dir = tmp_path / 'uploads' / 'logos'
    logos_dir.mkdir(parents=True)
    (logos_dir / 'test.svg').write_text('<svg/>', encoding='utf-8')
    with patch.object(app_instance, 'root_path', str(tmp_path / 'app')):
        rv = client.get('/uploads/logos/test.svg')
        assert rv.status_code == 200
        csp = rv.headers.get('Content-Security-Policy', '')
        assert 'sandbox' in csp
        assert "default-src 'none'" in csp


def test_color_and_uri_validation(
        authenticated_client: FlaskClient) -> None:
    rv = authenticated_client.post(
        '/admin/update_entity_colors',
        data={'entity_colors-places': 'red; background:url(javascript:1)'},
        follow_redirects=True)
    assert b'Invalid HEX code' in rv.data

    rv_lic = authenticated_client.post('/admin/add_license', data={
        'spdx_id': 'BAD-1',
        'uri': 'javascript:alert(1)',
        'label': 'Bad',
        'category': 'LICENSE'}, follow_redirects=True)
    assert b'URI must use http:// or https://' in rv_lic.data

    rv_pub = authenticated_client.post('/admin/add_publication', data={
        'title': 'Bad Pub',
        'url': 'javascript:alert(1)'}, follow_redirects=True)
    assert b'Publication URL must use http:// or https://' in rv_pub.data


def test_login_open_redirect_and_uniform_error(client: FlaskClient) -> None:
    hashed = hashpw(b'secret', gensalt()).decode('utf-8')
    user = User({
        'id': 1, 'active': 1, 'username': 'admin',
        'password': hashed, 'group_name': 'admin', 'real_name': 'Admin'})

    for evil_next in ['https://evil.com', '//evil.com', '/\\evil.com']:
        with patch(
                'histarchexplorer.models.user.User.get_by_username',
                return_value=user):
            rv = client.post(
                f'/login?next={evil_next}',
                data={'username': 'admin', 'password': 'secret'})
            assert rv.status_code == 302
            assert rv.location == '/'

    messages = []
    for lookup_user, pw in [
            (None, 'secret'),
            (user, 'wrong'),
            (User({
                'id': 1, 'active': 0, 'username': 'admin',
                'password': hashed, 'group_name': 'admin',
                'real_name': 'Admin'}), 'secret')]:
        with patch(
                'histarchexplorer.models.user.User.get_by_username',
                return_value=lookup_user):
            rv = client.post(
                '/login',
                data={'username': 'admin', 'password': pw},
                follow_redirects=True)
            assert b'Invalid username or password.' in rv.data
            messages.append(rv.data)
    assert len(messages) == 3


def test_non_manager_user_blocked_from_admin(client: FlaskClient) -> None:
    regular = MagicMock(
        is_authenticated=True, is_active=True, is_anonymous=False,
        id=9, username='viewer', group='user')
    with patch('flask_login.utils._get_user', return_value=regular):
        assert client.get('/admin/').status_code == 403
        assert client.post('/refresh-cache/1').status_code == 403
        assert client.post('/admin/add_publication', data={}).status_code == 403


def test_cross_type_file_license_isolation(app_instance) -> None:
    with app_instance.test_request_context():
        g.cursor = MagicMock()
        g.cursor.fetchone.return_value = {'id': 7}
        update_file_license('same.png', 1, 'Attr', file_type='asset')
        first_call = g.cursor.execute.call_args_list[0][0]
        assert 'type = %s' in first_call[0]
        assert first_call[1] == ('same.png', 'asset')


def test_malformed_int_inputs_do_not_500(
        authenticated_client: FlaskClient) -> None:
    rv_pub = authenticated_client.post('/admin/add_publication', data={
        'title': 'Test', 'year': 'not-a-year'}, follow_redirects=True)
    assert rv_pub.status_code == 200

    rv_edit = authenticated_client.post('/admin/edit_publication', data={
        'id': 'bad-id', 'title': 'Test'}, follow_redirects=True)
    assert rv_edit.status_code == 200
    assert b'Invalid publication input' in rv_edit.data

    rv_footer = authenticated_client.post(
        '/admin/update_footer_content',
        data={'footer_logos': ['bad']},
        follow_redirects=True)
    assert rv_footer.status_code == 200
    assert b'Invalid logo ID format' in rv_footer.data


def test_admin_page_survives_class_count_api_failure(
        authenticated_client: FlaskClient) -> None:
    with patch(
            'histarchexplorer.api.api_access.ApiAccess.'
            'get_entities_count_by_case_studies',
            side_effect=requests.RequestException('API down')):
        rv = authenticated_client.get('/admin/')
        assert rv.status_code == 200
