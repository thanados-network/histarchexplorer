"""Tests for config cache, browse cache, Cache-Control, and job controls."""

import os
from unittest.mock import MagicMock, patch

from flask import g
from flask.testing import FlaskClient
from flask_caching.backends.filesystemcache import FileSystemCache

from histarchexplorer import app, cache
from histarchexplorer.database.settings import save_settings
from histarchexplorer.models.settings import Settings
from histarchexplorer.services.config_cache import (
    get_cached_bootstrap, get_cached_config_entities, get_cached_settings,
    invalidate_browse_cache, invalidate_config_cache)
from histarchexplorer.services.entity_cache import (
    MAX_AGE_DAYS_KEY, STATS_KEY, entity_job, max_age_seconds)
from histarchexplorer.services.vocabulary_cache import (
    _Coordinator, get_vocabulary_cache_status)
from histarchexplorer.views.entities import get_browse_list_entities


def test_config_cache_hits_deep_copy_and_invalidation(
        app_instance, monkeypatch) -> None:
    """Config cache hits avoid reloads, isolate copies, and invalidate."""
    monkeypatch.setitem(app_instance.config, 'CONFIG_CACHE_ENABLED', True)
    with app_instance.app_context():
        invalidate_config_cache()
        calls = {'settings': 0, 'bootstrap': 0, 'entities': 0}

        def load_settings():
            calls['settings'] += 1
            return {'flag': False}

        def load_bootstrap():
            calls['bootstrap'] += 1
            return {
                'config_classes': {}, 'config_properties': {},
                'config_links': {}, 'predefined_filters': [{'id': 1}]}

        def load_entities():
            calls['entities'] += 1
            return [{'id': 10, 'name': 'Test'}]

        first = get_cached_settings(load_settings)
        first['flag'] = True
        second = get_cached_settings(load_settings)
        assert second == {'flag': False}
        assert calls['settings'] == 1

        get_cached_bootstrap(load_bootstrap)
        get_cached_bootstrap(load_bootstrap)
        assert calls['bootstrap'] == 1

        get_cached_config_entities('de', 'en', load_entities)
        get_cached_config_entities('de', 'en', load_entities)
        assert calls['entities'] == 1

        invalidate_config_cache()
        get_cached_settings(load_settings)
        get_cached_bootstrap(load_bootstrap)
        get_cached_config_entities('de', 'en', load_entities)
        assert calls == {'settings': 2, 'bootstrap': 2, 'entities': 2}


def test_save_settings_invalidates_config_cache(
        app_instance, monkeypatch) -> None:
    """Writing settings invalidates cached config automatically."""
    monkeypatch.setitem(app_instance.config, 'CONFIG_CACHE_ENABLED', True)
    with app_instance.test_request_context('/'):
        g.cursor = MagicMock()
        invalidate_config_cache()
        calls = 0

        def load_settings():
            nonlocal calls
            calls += 1
            return {'n': calls}

        assert get_cached_settings(load_settings) == {'n': 1}
        assert get_cached_settings(load_settings) == {'n': 1}
        save_settings('preferred_language', 'de')
        assert get_cached_settings(load_settings) == {'n': 2}


def test_http_cache_control_headers_public(client: FlaskClient) -> None:
    """Public API routes advertise Cache-Control; login uses no-store."""
    assert client.get('/login').headers.get('Cache-Control') == 'no-store'

    with patch.object(
            Settings, 'load_from_db',
            return_value=Settings(access_restriction=False)):
        vocab_resp = client.get('/api/vocabulary/tree')
        assert vocab_resp.status_code == 200
        assert vocab_resp.headers.get('Cache-Control') == (
            'public, max-age=300, stale-while-revalidate=600')
        overlay_resp = client.get('/api/map-overlays')
        assert overlay_resp.status_code == 200
        assert overlay_resp.headers.get('Cache-Control') == (
            'public, max-age=300, stale-while-revalidate=600')


def test_http_cache_control_headers_admin_and_restricted(
        authenticated_client: FlaskClient) -> None:
    """Admin routes use no-store; restricted mode prevents public caching."""
    admin_resp = authenticated_client.get('/admin/system/cache')
    assert admin_resp.headers.get('Cache-Control') == 'no-store'

    with patch.object(
            Settings, 'load_from_db',
            return_value=Settings(access_restriction=True)):
        restricted_resp = authenticated_client.get('/api/vocabulary/tree')
        assert restricted_resp.status_code == 200
        assert restricted_resp.headers.get('Cache-Control') == (
            'private, no-store')


def test_browse_list_caching_and_invalidation(
        app_instance, monkeypatch) -> None:
    """Browse lists cache per filter key and invalidate with config edits."""
    monkeypatch.setitem(app_instance.config, 'BROWSE_CACHE_ENABLED', True)
    sample = {'entities': [{'id': 1}], 'counts': {}, 'totals': {},
              'cs_ids': []}
    with app_instance.test_request_context('/entities'):
        g.language = 'en'
        g.case_study_ids = [1]
        g.settings = Settings()
        invalidate_browse_cache()
        with patch(
                'histarchexplorer.views.entities.'
                '_compute_browse_list_entities',
                return_value=sample) as compute:
            assert get_browse_list_entities() == sample
            assert get_browse_list_entities() == sample
            assert compute.call_count == 1
            invalidate_browse_cache()
            assert get_browse_list_entities() == sample
            assert compute.call_count == 2
            invalidate_config_cache()
            assert get_browse_list_entities() == sample
            assert compute.call_count == 3


def test_cancel_warmup_jobs_routes_and_state(
        authenticated_client: FlaskClient,
        tmp_path,
        monkeypatch) -> None:
    """Active entity and vocabulary jobs transition cleanly to cancelled."""
    backend = FileSystemCache(str(tmp_path / 'cache'), default_timeout=1234)
    monkeypatch.setitem(app.extensions['cache'], cache, backend)
    monkeypatch.setitem(app.config, 'CACHE_JOBS_DIR', str(tmp_path / 'jobs'))
    monkeypatch.setitem(
        app.config, 'VOCABULARY_REFRESH_DIR', str(tmp_path / 'vocab'))

    with app.app_context():
        job = entity_job()
        fd = job.lock()
        assert fd is not None
        try:
            job.write(state='running', total=10)
            resp = authenticated_client.post(
                '/admin/cancel-cache-job/entities')
            assert resp.status_code == 302
            assert job.read()['state'] == 'cancelled'
            assert job.is_cancelled()
        finally:
            os.close(fd)

        coord = _Coordinator(app)
        v_fd = coord.host_lock()
        assert v_fd is not None
        try:
            coord.acquire('tok-1', {'state': 'running', 'token': 'tok-1'})
            resp_v = authenticated_client.post(
                '/admin/cancel-cache-job/vocabulary')
            assert resp_v.status_code == 302
            assert get_vocabulary_cache_status()['state'] == 'cancelled'
            assert not coord.owns('tok-1')
        finally:
            os.close(v_fd)

    assert authenticated_client.post(
        '/admin/cancel-cache-job/unknown').status_code == 404


def test_update_cache_settings_requires_login(client: FlaskClient) -> None:
    """Unauthenticated POST to update cache settings redirects to login."""
    resp = client.post(
        '/admin/update-cache-settings',
        data={'entity_cache_max_age_days': '14'})
    assert resp.status_code == 302
    assert '/login' in (resp.headers.get('Location') or '')


def test_update_cache_settings_persists_max_age_and_validates(
        authenticated_client: FlaskClient,
        app_instance) -> None:
    """Admin can update entity_cache_max_age_days and invalid input fails."""
    with patch('histarchexplorer.views.admin.system.save_settings') as save:
        for bad_val in ('0', '366', 'abc'):
            rv_bad = authenticated_client.post(
                '/admin/update-cache-settings',
                data={'entity_cache_max_age_days': bad_val})
            assert rv_bad.status_code == 302
        save.assert_not_called()

        cache.set(STATS_KEY, {'stale': True})
        rv_ok = authenticated_client.post(
            '/admin/update-cache-settings',
            data={'entity_cache_max_age_days': '14'})
        assert rv_ok.status_code == 302
        save.assert_called_once_with('entity_cache_max_age_days', 14)

    with app_instance.app_context():
        assert cache.get(MAX_AGE_DAYS_KEY) == 14
        assert cache.get(STATS_KEY) is None
        assert max_age_seconds() == 14 * 86400
