"""Admin cache dashboard and its JSON status endpoint."""

from unittest.mock import patch


def test_dashboard_and_status_endpoint(authenticated_client):
    response = authenticated_client.get('/admin/cache-status')
    assert response.status_code == 200
    assert {'entities', 'vocabulary'} <= set(response.get_json())
    page = authenticated_client.get('/admin/system/cache')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'cacheDashboard' in html
    assert 'refreshStaleEntities' in html


def test_stale_route_starts_stale_mode(authenticated_client):
    with patch('histarchexplorer.views.admin.system.start_entity_warmup',
               return_value=True) as start:
        response = authenticated_client.post('/admin/refresh-stale-entities')
    assert response.status_code == 302
    assert start.call_args.args[0] == 'stale'


def test_refresh_system_cache_invalidates_stats_and_subunits(
        authenticated_client):
    from histarchexplorer import cache
    from histarchexplorer.api.api_access import ApiAccess
    from histarchexplorer.services.entity_cache import STATS_KEY
    from histarchexplorer.services.statistics import (
        get_landing_sites_geojson, get_landing_statistics)

    with patch('histarchexplorer.views.admin.system.start_vocabulary_refresh',
               return_value=True), \
            patch.object(cache, 'delete_memoized') as mock_del_mem, \
            patch.object(cache, 'delete') as mock_del:
        response = authenticated_client.post('/admin/refresh-system-cache')
    assert response.status_code == 302
    invalidated = {call.args[0] for call in mock_del_mem.call_args_list}
    assert ApiAccess.get_subunits in invalidated
    assert get_landing_statistics in invalidated
    assert get_landing_sites_geojson in invalidated
    mock_del.assert_any_call(STATS_KEY)
