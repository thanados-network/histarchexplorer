"""Database backup, restore, and reset helpers for the admin area."""

import fcntl
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import datetime
from typing import Any

PGDMP_MAGIC = b"PGDMP"
DEFAULT_SUBPROCESS_TIMEOUT = 120
DEFAULT_MAX_RESTORE_BYTES = 50 * 1024 * 1024
MAX_TOC_ENTRIES = 500
MAX_STDERR_BYTES = 8192
STALE_TMP_AGE_SECONDS = 3600
DEFAULT_LOCK_TIMEOUT_MS = 15000
COPY_CHUNK_SIZE = 65536

ALLOWED_TOC_TYPES = frozenset(
    {
        "TABLE",
        "SEQUENCE",
        "SEQUENCE OWNED BY",
        "DEFAULT",
        "TABLE DATA",
        "SEQUENCE SET",
        "CONSTRAINT",
        "INDEX",
        "FK CONSTRAINT",
        "COMMENT",
    }
)
ALLOWED_FUNCTIONS = frozenset(
    {
        "delete_links_on_config_delete()",
        "getdates(timestamp without time zone, timestamp without time zone, "
        "text)",
    }
)
ALLOWED_TRIGGERS = frozenset({"entities delete_links_trigger"})

_TOC_TYPES_SORTED = sorted(
    ALLOWED_TOC_TYPES | {"SCHEMA", "FUNCTION", "TRIGGER"},
    key=len,
    reverse=True,
)
_TOC_LINE_RE = re.compile(r"^\d+;\s+\d+\s+\d+\s+(.+)$")
_CONTROL_CHAR_RE = re.compile(r"[\r\n\x00]")
_DANGEROUS_SQL_RE = re.compile(
    r"(?:"
    r"\bCOPY\b.*\bPROGRAM\b"
    r"|\b(?:CREATE|ALTER|DROP)\s+(?:ROLE|USER|EXTENSION|LANGUAGE|"
    r"EVENT\s+TRIGGER|FOREIGN\s+DATA\s+WRAPPER|SERVER|PUBLICATION|"
    r"SUBSCRIPTION)\b"
    r"|\bSECURITY\s+DEFINER\b"
    r"|\bLANGUAGE\s+(?:c|internal|plpython\w*|plperl\w*|pltcl\w*)\b"
    r"|\b(?:pg_read_file|pg_read_binary_file|pg_ls_dir|"
    r"pg_execute_server_program|lo_import|lo_export|dblink)\s*\("
    r")",
    re.IGNORECASE,
)
_COPY_STDIN_RE = re.compile(r"^COPY\b.*\bFROM\s+stdin\s*;?\s*$", re.IGNORECASE)
_CREATE_SCHEMA_RE = re.compile(
    r"^\s*CREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?tng\b", re.IGNORECASE
)


class DatabaseOperationBusy(RuntimeError):
    """Raised when another database maintenance job holds the lock."""


def _escape_pgpass(value: str) -> str:
    """Escape backslashes and colons for a PostgreSQL .pgpass line."""
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _get_tmp_dir(config: Mapping[str, Any]) -> str:
    """Return a private 0700 scratch directory for DB maintenance."""
    configured = config.get("DATABASE_TMP_DIR")
    if configured:
        tmp_dir = str(configured)
    elif "ROOT_PATH" in config:
        tmp_dir = os.path.join(str(config["ROOT_PATH"]), "instance", "db-tmp")
    else:
        repo_root = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..")
        )
        tmp_dir = os.path.join(repo_root, "instance", "db-tmp")
    os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
    os.chmod(tmp_dir, 0o700)
    return tmp_dir


def _cleanup_stale_files(tmp_dir: str) -> None:
    """Best-effort sweep of abandoned DB temp files older than 1 hour."""
    cutoff = time.time() - STALE_TMP_AGE_SECONDS
    prefixes = (
        "tng_backup_",
        "tng_restore_",
        "tng_pgpass_",
        "tng_stderr_",
        "tng_sql_",
    )
    try:
        entries = os.listdir(tmp_dir)
    except OSError:
        return
    for name in entries:
        if not name.startswith(prefixes):
            continue
        path = os.path.join(tmp_dir, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def _validate_conn_values(
    db_host: str, db_port: str, db_name: str, db_user: str, db_pass: str
) -> None:
    """Reject control characters, invalid ports, and leading dashes."""
    for label, value in (
        ("DATABASE_HOST", db_host),
        ("DATABASE_PORT", db_port),
        ("DATABASE_NAME", db_name),
        ("DATABASE_USER", db_user),
        ("DATABASE_PASS", db_pass),
    ):
        if _CONTROL_CHAR_RE.search(value):
            raise ValueError(f"Invalid control character in {label}.")
    for label, value in (
        ("DATABASE_HOST", db_host),
        ("DATABASE_PORT", db_port),
        ("DATABASE_NAME", db_name),
        ("DATABASE_USER", db_user),
    ):
        if not value:
            raise ValueError(f"Missing database setting: {label}.")
    if not db_port.isdigit() or not 1 <= int(db_port) <= 65535:
        raise ValueError("Invalid DATABASE_PORT value.")
    for label, value in (
        ("DATABASE_HOST", db_host),
        ("DATABASE_NAME", db_name),
        ("DATABASE_USER", db_user),
    ):
        if value.startswith("-"):
            raise ValueError(f"Invalid leading dash in {label}.")


def _safe_base_env() -> dict[str, str]:
    """Return a copy of os.environ without PGPASSWORD."""
    env = os.environ.copy()
    env.pop("PGPASSWORD", None)
    return env


@contextmanager
def _pgpass_env(
    config: Mapping[str, Any], for_restore: bool = False
) -> Iterator[tuple[dict[str, str], list[str], int, str]]:
    """Build subprocess environment with a temporary 0600 PGPASSFILE."""
    db_host = str(config["DATABASE_HOST"])
    db_port = str(config["DATABASE_PORT"])
    db_name = str(config["DATABASE_NAME"])
    db_user = str(
        config.get("DATABASE_RESTORE_USER") or config["DATABASE_USER"]
        if for_restore
        else config["DATABASE_USER"]
    )
    db_pass = str(
        config.get("DATABASE_RESTORE_PASS") or config["DATABASE_PASS"]
        if for_restore
        else config["DATABASE_PASS"]
    )
    _validate_conn_values(db_host, db_port, db_name, db_user, db_pass)

    timeout = int(
        config.get("DATABASE_SUBPROCESS_TIMEOUT", DEFAULT_SUBPROCESS_TIMEOUT)
    )
    lock_timeout_ms = int(
        config.get("DATABASE_LOCK_TIMEOUT_MS", DEFAULT_LOCK_TIMEOUT_MS)
    )
    tmp_dir = _get_tmp_dir(config)

    fd, passfile = tempfile.mkstemp(prefix="tng_pgpass_", dir=tmp_dir)
    try:
        os.chmod(passfile, 0o600)
        line = ":".join(
            _escape_pgpass(part)
            for part in (db_host, db_port, db_name, db_user, db_pass)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{line}\n")
        env = _safe_base_env()
        env["PGPASSFILE"] = passfile
        existing_opts = env.get("PGOPTIONS", "").strip()
        timeout_opts = (
            f"-c lock_timeout={lock_timeout_ms} "
            f"-c statement_timeout={timeout * 1000}"
        )
        env["PGOPTIONS"] = (
            f"{existing_opts} {timeout_opts}".strip()
            if existing_opts
            else timeout_opts
        )
        conn_args = [
            "-w",
            "-U",
            db_user,
            "-h",
            db_host,
            "-p",
            db_port,
            "-d",
            db_name,
        ]
        yield env, conn_args, timeout, tmp_dir
    finally:
        if os.path.exists(passfile):
            with suppress(OSError):
                os.remove(passfile)


@contextmanager
def _db_maintenance_lock(
    config: Mapping[str, Any], exclusive: bool = True
) -> Iterator[None]:
    """Acquire non-blocking flock in private tmp dir to serialize DDL."""
    tmp_dir = _get_tmp_dir(config)
    lock_path = os.path.join(tmp_dir, "db-maintenance.lock")
    mode = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB
    with open(lock_path, "a+b") as handle:
        try:
            os.chmod(lock_path, 0o600)
            try:
                fcntl.flock(handle.fileno(), mode)
            except BlockingIOError as exc:
                raise DatabaseOperationBusy(
                    "Another database maintenance operation is currently in "
                    "progress."
                ) from exc
            yield
        finally:
            with suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_stderr_tail(stderr_path: str) -> str:
    """Read up to MAX_STDERR_BYTES from the tail of a stderr file."""
    try:
        with open(stderr_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - MAX_STDERR_BYTES))
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _run_bounded(
    command: list[str], env: dict[str, str], timeout: int, tmp_dir: str
) -> None:
    """Run subprocess with bounded file-backed stderr capture."""
    fd, stderr_path = tempfile.mkstemp(prefix="tng_stderr_", dir=tmp_dir)
    os.chmod(stderr_path, 0o600)
    try:
        with os.fdopen(fd, "wb") as stderr_handle:
            proc = subprocess.run(
                command,
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=stderr_handle,
                timeout=timeout,
            )
        if proc.returncode != 0:
            raise subprocess.CalledProcessError(
                proc.returncode, command, stderr=_read_stderr_tail(stderr_path)
            )
    finally:
        if os.path.exists(stderr_path):
            with suppress(OSError):
                os.remove(stderr_path)


def _split_toc_entry(rest: str) -> tuple[str, str, str]:
    """Split '<TYPE> <SCHEMA> <OBJECT_AND_OWNER>' using known TOC types."""
    for entry_type in _TOC_TYPES_SORTED:
        prefix = f"{entry_type} "
        if rest.startswith(prefix):
            tail = rest[len(prefix) :]
            parts = tail.split(None, 1)
            schema = parts[0] if parts else ""
            desc = parts[1] if len(parts) > 1 else ""
            return entry_type, schema, desc
    return "", "", ""


def _validate_dump_toc(toc_text: str) -> None:
    """Ensure every archive TOC entry is strictly scoped to schema tng."""
    entry_count = 0
    for raw_line in toc_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        match = _TOC_LINE_RE.match(line)
        if not match:
            raise ValueError("Invalid PostgreSQL dump TOC entry.")
        entry_count += 1
        if entry_count > MAX_TOC_ENTRIES:
            raise ValueError("Dump archive contains too many entries.")

        entry_type, schema, desc = _split_toc_entry(match.group(1))
        if not entry_type:
            raise ValueError("Disallowed object type in dump archive.")

        obj_name = desc.rsplit(" ", 1)[0] if " " in desc else desc
        if entry_type == "SCHEMA":
            if schema != "-" or obj_name != "tng":
                raise ValueError("Disallowed schema entry in dump archive.")
            continue
        if schema != "tng":
            raise ValueError("Dump archive contains non-tng schema object.")
        if entry_type == "FUNCTION":
            if obj_name not in ALLOWED_FUNCTIONS:
                raise ValueError("Disallowed function in dump archive.")
        elif entry_type == "TRIGGER":
            if obj_name not in ALLOWED_TRIGGERS:
                raise ValueError("Disallowed trigger in dump archive.")
        elif entry_type not in ALLOWED_TOC_TYPES:
            raise ValueError("Disallowed object type in dump archive.")

    if entry_count == 0:
        raise ValueError("Invalid PostgreSQL custom dump file.")


def _validate_restore_sql(sql_path: str) -> bool:
    """Validate DDL outside COPY blocks; report if CREATE SCHEMA exists."""
    in_copy_data = False
    has_create_schema = False
    with open(sql_path, encoding="utf-8", errors="strict") as handle:
        for raw_line in handle:
            stripped = raw_line.rstrip("\r\n")
            if in_copy_data:
                if stripped == r"\.":
                    in_copy_data = False
                continue
            if stripped.startswith("\\"):
                if not (
                    stripped.startswith(r"\restrict ")
                    or stripped.startswith(r"\unrestrict ")
                ):
                    raise ValueError(
                        "Unsafe metacommand detected in dump archive."
                    )
                continue
            if _DANGEROUS_SQL_RE.search(stripped):
                raise ValueError(
                    "Unsafe SQL statement detected in dump archive."
                )
            if _CREATE_SCHEMA_RE.match(stripped):
                has_create_schema = True
            elif _COPY_STDIN_RE.match(stripped):
                in_copy_data = True
    return has_create_schema


def _stream_upload_bounded(stream: Any, filepath: str, max_bytes: int) -> None:
    """Copy upload stream into filepath while enforcing max_bytes limit."""
    total = 0
    with open(filepath, "wb") as target:
        while True:
            chunk = stream.read(COPY_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Dump file exceeds maximum allowed size.")
            target.write(chunk)


def create_db_backup(config: Mapping[str, Any]) -> tuple[str, str]:
    """Create a PostgreSQL custom-format dump in a 0600 temporary file."""
    db_name = str(config["DATABASE_NAME"])
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    download_name = f"backup_{db_name}_{timestamp}.dump"

    tmp_dir = _get_tmp_dir(config)
    _cleanup_stale_files(tmp_dir)
    fd, filepath = tempfile.mkstemp(
        prefix="tng_backup_", suffix=".dump", dir=tmp_dir
    )
    os.close(fd)
    os.chmod(filepath, 0o600)

    try:
        with (
            _db_maintenance_lock(config, exclusive=False),
            _pgpass_env(config) as (env, conn_args, timeout, _dir),
        ):
            command = [
                "pg_dump",
                "--no-owner",
                "--no-privileges",
                *conn_args,
                "-n",
                "tng",
                "--format=custom",
                "-f",
                filepath,
            ]
            _run_bounded(command, env, timeout, tmp_dir)
    except Exception:
        if os.path.exists(filepath):
            with suppress(OSError):
                os.remove(filepath)
        raise
    return filepath, download_name


def restore_db_backup(file_storage: Any, config: Mapping[str, Any]) -> None:
    """Restore schema tng atomically from a validated .dump archive."""
    filename = getattr(file_storage, "filename", "") or ""
    if not filename.lower().endswith(".dump"):
        raise ValueError("Invalid file type. Please upload a .dump file.")

    db_user = str(
        config.get("DATABASE_RESTORE_USER") or config["DATABASE_USER"]
    )
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", db_user):
        raise ValueError("Invalid database user identifier.")

    pos = file_storage.stream.tell()
    magic = file_storage.stream.read(len(PGDMP_MAGIC))
    file_storage.stream.seek(pos)
    if magic != PGDMP_MAGIC:
        raise ValueError("Invalid PostgreSQL custom dump file.")

    tmp_dir = _get_tmp_dir(config)
    _cleanup_stale_files(tmp_dir)
    max_bytes = int(
        config.get("DATABASE_MAX_RESTORE_BYTES", DEFAULT_MAX_RESTORE_BYTES)
    )
    timeout = int(
        config.get("DATABASE_SUBPROCESS_TIMEOUT", DEFAULT_SUBPROCESS_TIMEOUT)
    )

    dump_fd, dump_path = tempfile.mkstemp(
        prefix="tng_restore_", suffix=".dump", dir=tmp_dir
    )
    os.close(dump_fd)
    os.chmod(dump_path, 0o600)
    raw_sql_path = ""
    final_sql_path = ""

    try:
        _stream_upload_bounded(file_storage.stream, dump_path, max_bytes)
        base_env = _safe_base_env()

        toc_proc = subprocess.run(
            ["pg_restore", "-l", dump_path],
            env=base_env,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        _validate_dump_toc(toc_proc.stdout)

        raw_fd, raw_sql_path = tempfile.mkstemp(
            prefix="tng_sql_raw_", suffix=".sql", dir=tmp_dir
        )
        os.close(raw_fd)
        os.chmod(raw_sql_path, 0o600)
        _run_bounded(
            [
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "-n",
                "tng",
                "-f",
                raw_sql_path,
                dump_path,
            ],
            base_env,
            timeout,
            tmp_dir,
        )
        has_create_schema = _validate_restore_sql(raw_sql_path)

        final_fd, final_sql_path = tempfile.mkstemp(
            prefix="tng_sql_final_", suffix=".sql", dir=tmp_dir
        )
        os.chmod(final_sql_path, 0o600)
        with os.fdopen(final_fd, "w", encoding="utf-8") as out_handle:
            out_handle.write("DROP SCHEMA IF EXISTS tng CASCADE;\n")
            if not has_create_schema:
                out_handle.write("CREATE SCHEMA tng;\n")
            with open(raw_sql_path, encoding="utf-8") as in_handle:
                shutil.copyfileobj(in_handle, out_handle)

        with (
            _db_maintenance_lock(config, exclusive=True),
            _pgpass_env(config, for_restore=True) as (
                env,
                conn_args,
                run_timeout,
                _dir,
            ),
        ):
            _run_bounded(
                [
                    "psql",
                    "--single-transaction",
                    "-v",
                    "ON_ERROR_STOP=1",
                    *conn_args,
                    "-f",
                    final_sql_path,
                ],
                env,
                run_timeout,
                tmp_dir,
            )
    finally:
        for path in (dump_path, raw_sql_path, final_sql_path):
            if path and os.path.exists(path):
                with suppress(OSError):
                    os.remove(path)


def reset_database(app_root: str, config: Mapping[str, Any]) -> None:
    """Reset the database atomically using install/reset.sql."""
    reset_sql = os.path.abspath(
        os.path.join(app_root, "..", "install", "reset.sql")
    )
    with (
        _db_maintenance_lock(config, exclusive=True),
        _pgpass_env(config) as (env, conn_args, timeout, tmp_dir),
    ):
        _run_bounded(
            [
                "psql",
                "-v",
                "ON_ERROR_STOP=1",
                "--single-transaction",
                *conn_args,
                "-f",
                reset_sql,
            ],
            env,
            timeout,
            tmp_dir,
        )
