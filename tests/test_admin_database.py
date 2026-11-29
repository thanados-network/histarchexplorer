"""Security, concurrency, and roundtrip tests for DB maintenance."""

import fcntl
import io
import os
import shutil
import subprocess
from unittest.mock import MagicMock, patch

from flask.testing import FlaskClient
import pytest

from histarchexplorer import connect
from histarchexplorer.services.admin_database import (
    DatabaseOperationBusy, MAX_TOC_ENTRIES, _db_maintenance_lock,
    _pgpass_env, _validate_dump_toc, _validate_restore_sql, create_db_backup,
    reset_database, restore_db_backup)


def _base_cfg(tmp_path) -> dict[str, object]:
    return {
        'DATABASE_HOST': 'localhost',
        'DATABASE_PORT': 5432,
        'DATABASE_NAME': 'tng_test',
        'DATABASE_USER': 'openatlas',
        'DATABASE_PASS': 'openatlas',
        'DATABASE_TMP_DIR': str(tmp_path / 'db-tmp')}


@pytest.mark.parametrize('toc_line', [
    '10; 3079 1 EXTENSION - plpgsql openatlas',
    '11; 0 0 ACL tng entities openatlas',
    '12; 3466 1 EVENT TRIGGER - evil openatlas',
    '13; 1259 1 TABLE public entities openatlas',
    '14; 1255 1 FUNCTION tng evil() openatlas',
    '15; 2620 1 TRIGGER tng entities evil_trig openatlas',
    '16; 2615 1 SCHEMA - public openatlas'])
def test_validate_dump_toc_rejects_malicious_entries(
        toc_line: str) -> None:
    toc = f'6; 2615 1 SCHEMA - tng openatlas\n{toc_line}\n'
    with pytest.raises(ValueError):
        _validate_dump_toc(toc)


def test_validate_dump_toc_rejects_empty_and_oversized() -> None:
    with pytest.raises(ValueError, match='Invalid PostgreSQL custom dump'):
        _validate_dump_toc('; only comments\n')

    lines = [
        f'{i}; 1259 {i} TABLE tng tbl_{i} openatlas'
        for i in range(1, MAX_TOC_ENTRIES + 2)]
    with pytest.raises(ValueError, match='too many entries'):
        _validate_dump_toc('\n'.join(lines))


def test_validate_restore_sql_blocks_ddl_allows_copy_payload(
        tmp_path) -> None:
    bad_scripts = [
        'CREATE ROLE evil SUPERUSER;\n',
        'CREATE FUNCTION tng.x() RETURNS void SECURITY DEFINER AS $$ $$;',
        'COPY tng.entities FROM PROGRAM \'id\';\n',
        '\\! id\n']
    for idx, content in enumerate(bad_scripts):
        bad_file = tmp_path / f'bad_{idx}.sql'
        bad_file.write_text(content, encoding='utf-8')
        with pytest.raises(ValueError):
            _validate_restore_sql(str(bad_file))

    safe_sql = (
        'CREATE SCHEMA tng;\n'
        'CREATE TABLE tng.notes (body text);\n'
        'COPY tng.notes (body) FROM stdin;\n'
        'Mentioning SECURITY DEFINER and CREATE ROLE in text\n'
        '\\! inside data row is not a metacommand\n'
        '\\.\n')
    good_file = tmp_path / 'good.sql'
    good_file.write_text(safe_sql, encoding='utf-8')
    assert _validate_restore_sql(str(good_file)) is True


@pytest.mark.parametrize('field,bad_val', [
    ('DATABASE_HOST', 'localhost\n*:5432:*:*:evil'),
    ('DATABASE_USER', 'user\rname'),
    ('DATABASE_PASS', 'pw\x00extra'),
    ('DATABASE_HOST', '-oProxyCommand=id'),
    ('DATABASE_NAME', '--dbname=other'),
    ('DATABASE_USER', '-Uother'),
    ('DATABASE_PORT', 'not-a-port'),
    ('DATABASE_PORT', '70000')])
def test_pgpass_env_rejects_injection_and_bad_port(
        tmp_path, field: str, bad_val: str) -> None:
    cfg = _base_cfg(tmp_path)
    cfg[field] = bad_val
    with pytest.raises(ValueError):
        with _pgpass_env(cfg):
            pass


def test_restore_rejects_oversized_upload(tmp_path) -> None:
    cfg = _base_cfg(tmp_path)
    cfg['DATABASE_MAX_RESTORE_BYTES'] = 10
    payload = io.BytesIO(b'PGDMP\x01\x00' + b'x' * 32)
    storage = MagicMock(filename='too_big.dump', stream=payload)
    with pytest.raises(ValueError, match='maximum allowed size'):
        restore_db_backup(storage, cfg)


def test_maintenance_lock_blocks_concurrent_operations(
        authenticated_client: FlaskClient,
        app_instance,
        tmp_path) -> None:
    lock_dir = tmp_path / 'db-tmp'
    lock_dir.mkdir(mode=0o700)
    with patch.dict(
            app_instance.config,
            {'DATABASE_TMP_DIR': str(lock_dir)}):
        lock_file = lock_dir / 'db-maintenance.lock'
        with open(lock_file, 'a+b') as holder:
            fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with pytest.raises(DatabaseOperationBusy):
                    with _db_maintenance_lock(app_instance.config):
                        pass

                rv = authenticated_client.post(
                    '/admin/backup_db', follow_redirects=True)
                assert rv.status_code == 200
                assert b'Another database operation' in rv.data
            finally:
                fcntl.flock(holder.fileno(), fcntl.LOCK_UN)


def test_reset_and_backup_flags_and_headers(
        authenticated_client: FlaskClient,
        app_instance,
        tmp_path) -> None:
    cfg = _base_cfg(tmp_path)
    recorded: list[list[str]] = []

    def _fake_run(cmd, **_kwargs):
        recorded.append(list(cmd))
        if cmd[0] == 'pg_dump' and '-f' in cmd:
            with open(cmd[cmd.index('-f') + 1], 'wb') as handle:
                handle.write(b'PGDMP_TEST_BYTES')
        return MagicMock(returncode=0)

    with patch('subprocess.run', side_effect=_fake_run):
        reset_database(app_instance.root_path, cfg)
        backup_path, _name = create_db_backup(cfg)
        if os.path.exists(backup_path):
            os.remove(backup_path)

    assert recorded[0][0] == 'psql'
    assert '-v' in recorded[0]
    assert 'ON_ERROR_STOP=1' in recorded[0]
    assert '--single-transaction' in recorded[0]

    assert recorded[1][0] == 'pg_dump'
    assert '--no-owner' in recorded[1]
    assert '--no-privileges' in recorded[1]

    created_paths: list[str] = []

    def _fake_backup(config):
        tmp_dir = tmp_path / 'resp-tmp'
        tmp_dir.mkdir(exist_ok=True)
        dump_file = tmp_dir / 'sample.dump'
        dump_file.write_bytes(b'PGDMP1234567890')
        created_paths.append(str(dump_file))
        return str(dump_file), 'sample.dump'

    with patch(
            'histarchexplorer.views.admin.system.create_db_backup',
            side_effect=_fake_backup):
        rv = authenticated_client.post('/admin/backup_db')
        assert rv.status_code == 200
        assert rv.headers.get('Content-Length') == '15'
        assert rv.data == b'PGDMP1234567890'
        rv.close()
    assert not os.path.exists(created_paths[0])


def test_install_upgrade_cache_imports_work() -> None:
    from histarchexplorer.models.config import ConfigEntity, Link
    from histarchexplorer.views.admin.system import refresh_system_caches
    assert ConfigEntity is not None
    assert Link is not None
    assert callable(refresh_system_caches)


def test_database_html_hides_reset_outside_debug(
        authenticated_client: FlaskClient,
        app_instance) -> None:
    with patch.dict(app_instance.config, {'DEBUG': False, 'TESTING': False}):
        rv = authenticated_client.get('/admin/system/database')
        assert rv.status_code == 200
        assert b'resetButton' not in rv.data
        assert b'method="post"' in rv.data


@pytest.mark.skipif(
    shutil.which('pg_dump') is None or shutil.which('pg_restore') is None,
    reason='pg_dump and pg_restore binaries required')
def test_real_pg_dump_restore_roundtrip(app_instance, tmp_path) -> None:
    cfg = dict(app_instance.config)
    cfg['DATABASE_TMP_DIR'] = str(tmp_path / 'db-tmp')

    dump_path, name = create_db_backup(cfg)
    sentinel_key = '__roundtrip_audit_sentinel__'
    orphan_table = 'tng.__orphan_audit_table'
    conn = connect(cfg['DATABASE_NAME'])
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO tng.system_settings (key, value) "
                "VALUES (%s, '\"temp\"'::jsonb) "
                "ON CONFLICT (key) DO NOTHING",
                (sentinel_key,))
            cur.execute(
                f"CREATE TABLE IF NOT EXISTS {orphan_table} (id int)")

        with open(dump_path, 'rb') as dump_handle:
            storage = MagicMock(filename=name, stream=dump_handle)
            restore_db_backup(storage, cfg)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM tng.system_settings WHERE key = %s",
                (sentinel_key,))
            assert cur.fetchone() is None
            cur.execute(f"SELECT to_regclass('{orphan_table}')")
            assert cur.fetchone()[0] is None
            cur.execute("SELECT COUNT(*) FROM tng.system_settings")
            assert cur.fetchone()[0] > 0
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {orphan_table}")
            cur.execute(
                "DELETE FROM tng.system_settings WHERE key = %s",
                (sentinel_key,))
        conn.close()
        if os.path.exists(dump_path):
            os.remove(dump_path)
