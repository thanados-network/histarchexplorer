"""Database backup, restore, and reset helpers for the admin area."""

from datetime import datetime
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Mapping

PGDMP_MAGIC = b'PGDMP'


def _db_env(config: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    env = os.environ.copy()
    env['PGPASSWORD'] = str(config['DATABASE_PASS'])
    conn_args = [
        '-U', str(config['DATABASE_USER']),
        '-h', str(config['DATABASE_HOST']),
        '-p', str(config['DATABASE_PORT']),
        '-d', str(config['DATABASE_NAME'])]
    return env, conn_args


def create_db_backup(config: Mapping[str, Any]) -> tuple[str, str]:
    """Create a PostgreSQL custom-format dump in a 0600 temporary file."""
    env, conn_args = _db_env(config)
    db_name = str(config['DATABASE_NAME'])
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    download_name = f'backup_{db_name}_{timestamp}.dump'

    fd, filepath = tempfile.mkstemp(prefix='tng_backup_', suffix='.dump')
    os.close(fd)

    command = [
        'pg_dump',
        *conn_args,
        '-n', 'tng',
        '--format=custom',
        '-f', filepath]
    try:
        subprocess.run(
            command, env=env, check=True, capture_output=True, text=True)
    except Exception:
        if os.path.exists(filepath):
            os.remove(filepath)
        raise
    return filepath, download_name


def restore_db_backup(file_storage: Any, config: Mapping[str, Any]) -> None:
    """Restore schema tng atomically from a PostgreSQL custom-format dump."""
    filename = getattr(file_storage, 'filename', '') or ''
    if not filename.lower().endswith('.dump'):
        raise ValueError('Invalid file type. Please upload a .dump file.')

    db_user = str(config['DATABASE_USER'])
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', db_user):
        raise ValueError('Invalid database user identifier.')

    pos = file_storage.stream.tell()
    magic = file_storage.stream.read(len(PGDMP_MAGIC))
    file_storage.stream.seek(pos)
    if magic != PGDMP_MAGIC:
        raise ValueError('Invalid PostgreSQL custom dump file.')

    fd, filepath = tempfile.mkstemp(prefix='tng_restore_', suffix='.dump')
    try:
        with os.fdopen(fd, 'wb') as tmp:
            shutil.copyfileobj(file_storage.stream, tmp)

        env, conn_args = _db_env(config)
        command = [
            'pg_restore',
            '--exit-on-error',
            '--single-transaction',
            '--clean',
            '--if-exists',
            '--no-owner',
            '-n', 'tng',
            *conn_args,
            filepath]
        subprocess.run(
            command, env=env, check=True, capture_output=True, text=True)
    finally:
        if os.path.exists(filepath):
            try:
                os.remove(filepath)
            except OSError:
                pass


def reset_database(app_root: str, config: Mapping[str, Any]) -> None:
    """Reset the database using install/reset.sql."""
    env, conn_args = _db_env(config)
    reset_sql = os.path.abspath(
        os.path.join(app_root, '..', 'install', 'reset.sql'))
    subprocess.run(
        ['psql', *conn_args, '-f', reset_sql],
        env=env,
        check=True)
