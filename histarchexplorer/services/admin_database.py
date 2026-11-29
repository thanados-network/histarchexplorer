"""Database backup, restore, and reset helpers for the admin area."""

from contextlib import contextmanager
from datetime import datetime
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterator, Mapping

PGDMP_MAGIC = b'PGDMP'
DEFAULT_SUBPROCESS_TIMEOUT = 120


def _escape_pgpass(value: str) -> str:
    """Escape backslashes and colons for a PostgreSQL .pgpass line."""
    return value.replace('\\', '\\\\').replace(':', '\\:')


@contextmanager
def _pgpass_env(
        config: Mapping[str, Any],
        for_restore: bool = False) -> Iterator[tuple[dict[str, str],
                                                      list[str], int]]:
    """Build subprocess environment with a temporary 0600 PGPASSFILE."""
    db_host = str(config['DATABASE_HOST'])
    db_port = str(config['DATABASE_PORT'])
    db_name = str(config['DATABASE_NAME'])
    db_user = str(
        config.get('DATABASE_RESTORE_USER') or config['DATABASE_USER']
        if for_restore else config['DATABASE_USER'])
    db_pass = str(
        config.get('DATABASE_RESTORE_PASS') or config['DATABASE_PASS']
        if for_restore else config['DATABASE_PASS'])
    timeout = int(
        config.get('DATABASE_SUBPROCESS_TIMEOUT', DEFAULT_SUBPROCESS_TIMEOUT))

    fd, passfile = tempfile.mkstemp(prefix='tng_pgpass_')
    try:
        os.chmod(passfile, 0o600)
        line = ':'.join(
            _escape_pgpass(part)
            for part in (db_host, db_port, db_name, db_user, db_pass))
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(f'{line}\n')
        env = os.environ.copy()
        env.pop('PGPASSWORD', None)
        env['PGPASSFILE'] = passfile
        conn_args = [
            '-w',
            '-U', db_user,
            '-h', db_host,
            '-p', db_port,
            '-d', db_name]
        yield env, conn_args, timeout
    finally:
        if os.path.exists(passfile):
            try:
                os.remove(passfile)
            except OSError:
                pass


def create_db_backup(config: Mapping[str, Any]) -> tuple[str, str]:
    """Create a PostgreSQL custom-format dump in a 0600 temporary file."""
    db_name = str(config['DATABASE_NAME'])
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    download_name = f'backup_{db_name}_{timestamp}.dump'

    fd, filepath = tempfile.mkstemp(prefix='tng_backup_', suffix='.dump')
    os.close(fd)

    try:
        with _pgpass_env(config) as (env, conn_args, timeout):
            command = [
                'pg_dump',
                *conn_args,
                '-n', 'tng',
                '--format=custom',
                '-f', filepath]
            subprocess.run(
                command,
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=timeout)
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

    db_user = str(
        config.get('DATABASE_RESTORE_USER') or config['DATABASE_USER'])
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

        with _pgpass_env(config, for_restore=True) as (
                env, conn_args, timeout):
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
                command,
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=timeout)
    finally:
        if os.path.exists(filepath):
            try:
                os.remove(filepath)
            except OSError:
                pass


def reset_database(app_root: str, config: Mapping[str, Any]) -> None:
    """Reset the database using install/reset.sql."""
    reset_sql = os.path.abspath(
        os.path.join(app_root, '..', 'install', 'reset.sql'))
    with _pgpass_env(config) as (env, conn_args, timeout):
        subprocess.run(
            ['psql', *conn_args, '-f', reset_sql],
            env=env,
            check=True,
            timeout=timeout)
