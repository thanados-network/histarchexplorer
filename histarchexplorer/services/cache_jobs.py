"""Shared building blocks for detached cache jobs.

A job owns an exclusive host lock (``flock``) that its worker process
inherits for its whole lifetime, plus a small JSON status file. A status
that claims to be active while nobody holds the lock is reported as
``interrupted``, so crashed workers never look alive.
"""

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests as requests
from flask import current_app, g

ACTIVE_STATES = ("queued", "running")
MAX_ATTEMPTS = 3
ROOT = Path(__file__).resolve().parents[2]

_CHILD_LOCK = threading.Lock()
_CHILD_PROCESSES: list[subprocess.Popen[Any]] = []


def track_child_process(proc: subprocess.Popen[Any]) -> None:
    """Reap finished detached workers and retain only active handles."""
    with _CHILD_LOCK:
        alive = [child for child in _CHILD_PROCESSES if child.poll() is None]
        alive.append(proc)
        _CHILD_PROCESSES[:] = alive


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


class JobTracker:
    """Lock and persistent status for one named background job."""

    def __init__(self, name: str, defaults: dict[str, Any]) -> None:
        self.name = name
        self.defaults = defaults
        self.directory = Path(
            current_app.config.get(
                "CACHE_JOBS_DIR",
                Path(current_app.instance_path) / "cache-jobs",
            )
        )
        self.directory.mkdir(parents=True, exist_ok=True)

    @property
    def _status_path(self) -> Path:
        return self.directory / f"{self.name}.json"

    @property
    def _status_lock_path(self) -> Path:
        return self.directory / f"{self.name}.status.lock"

    @property
    def _log_path(self) -> Path:
        return self.directory / f"{self.name}.log"

    @property
    def _pid_path(self) -> Path:
        return self.directory / f"{self.name}.pid"

    @property
    def _cancel_path(self) -> Path:
        return self.directory / f"{self.name}.cancel"

    def is_cancelled(self) -> bool:
        return self._cancel_path.exists()

    def clear_cancel(self) -> None:
        self._cancel_path.unlink(missing_ok=True)

    def clear_pid(self) -> None:
        self._pid_path.unlink(missing_ok=True)

    def lock(self) -> int | None:
        """Return a file descriptor holding the job lock, or None if busy."""
        fd = os.open(
            self.directory / f"{self.name}.lock", os.O_CREAT | os.O_RDWR, 0o600
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        return fd

    def read(self) -> dict[str, Any]:
        try:
            stored = json.loads(self._status_path.read_text())
        except (OSError, ValueError):
            stored = {}
        return {
            key: stored.get(key, value) for key, value in self.defaults.items()
        }

    def write(self, **fields: Any) -> dict[str, Any]:
        """Serialize and merge fields with an atomic file replacement."""
        with self._status_lock_path.open("a", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            status = self.read()
            status.update(fields, updated_at=timestamp())
            temporary = self._status_path.with_suffix(
                f".{uuid.uuid4().hex}.tmp"
            )
            try:
                temporary.write_text(json.dumps(status))
                os.replace(temporary, self._status_path)
            finally:
                temporary.unlink(missing_ok=True)
            return status

    def status(self) -> dict[str, Any]:
        """Return the status, flagging active jobs whose worker died."""
        status = self.read()
        if status["state"] in ACTIVE_STATES:
            fd = self.lock()
            if fd is not None:
                try:
                    status = self.write(
                        state="interrupted", finished_at=timestamp()
                    )
                finally:
                    os.close(fd)
        return status

    def start(
        self, script: str, arguments: list[str], initial: dict[str, Any]
    ) -> bool:
        """Launch a detached worker. False means the job is already busy."""
        fd = self.lock()
        if fd is None:
            return False
        try:
            self.clear_cancel()
            now = timestamp()
            self.write(
                **dict(
                    self.defaults,
                    **initial,
                    state="queued",
                    started_at=now,
                    finished_at="",
                )
            )
            with open(self._log_path, "ab") as log_file:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(ROOT / script),
                        "--lock-fd",
                        str(fd),
                        *arguments,
                    ],
                    cwd=str(ROOT),
                    pass_fds=(fd,),
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=log_file,
                )
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                self._pid_path.write_text(str(pid), encoding="utf-8")
            track_child_process(proc)
            return True
        except Exception:
            self.write(state="failed", finished_at=timestamp())
            raise
        finally:
            os.close(fd)

    def cancel(self) -> bool:
        """Signal an active worker to stop and mark the job cancelled."""
        if self.status().get("state") not in ACTIVE_STATES:
            return False
        self._cancel_path.write_text(timestamp(), encoding="utf-8")
        try:
            raw_pid = self._pid_path.read_text(encoding="utf-8").strip()
            pid = int(raw_pid) if raw_pid.isdigit() else 0
            if pid > 0 and pid != os.getpid():
                os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        self.clear_pid()
        self.write(state="cancelled", finished_at=timestamp())
        return True


def retry_transient(operation: Callable[[], Any]) -> Any:
    """Retry connection errors, timeouts, 429 and 5xx with backoff."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            return operation()
        except (
            requests.ConnectionError,
            requests.Timeout,
            requests.HTTPError,
        ) as error:
            status = (
                error.response.status_code
                if error.response is not None
                else None
            )
            transient = (
                isinstance(error, (requests.ConnectionError, requests.Timeout))
                or status == 429
                or (status is not None and 500 <= status < 600)
            )
            if not transient or attempt == MAX_ATTEMPTS - 1:
                raise
            time.sleep(2**attempt)
    raise RuntimeError("Retry attempts exhausted")  # pragma: no cover


def set_api_headers() -> None:
    """Set the same authorization headers as the request hook does."""
    g.api_headers = {}
    if current_app.config.get("API_TOKEN"):
        g.api_headers["Authorization"] = (
            f"Bearer {current_app.config['API_TOKEN']}"
        )
