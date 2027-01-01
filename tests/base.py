import os
import re
import subprocess
from pathlib import Path

import psycopg2

from histarchexplorer import app
from install.install_script import seed_migrations

INSTALL_DIR = Path(app.root_path).parent / "install"
SQL_FILES = ["1_structure.sql", "2_data_model.sql"]
TEST_DATABASE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]*_test")


def reset_test_database() -> None:
    database_name = app.config["DATABASE_NAME"]
    if not isinstance(database_name, str) or not TEST_DATABASE_NAME.fullmatch(
        database_name
    ):
        raise RuntimeError(
            f"Refusing to reset database {database_name!r}: "
            "DATABASE_NAME must be a simple name ending in '_test'. "
            "Set it in instance/testing.py."
        )

    env = os.environ.copy()
    env["PGPASSWORD"] = app.config["DATABASE_PASS"]

    args = [
        "psql",
        "-U",
        app.config["DATABASE_USER"],
        "-h",
        app.config["DATABASE_HOST"],
        "-p",
        str(app.config["DATABASE_PORT"]),
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        database_name,
    ]

    for sql_file in SQL_FILES:
        args.extend(["-f", str(INSTALL_DIR / sql_file)])

    # Force English for tests
    args.extend(
        [
            "-c",
            (
                "UPDATE tng.system_settings SET value = '\"en\"' "
                "WHERE key = 'preferred_language';"
            ),
        ]
    )

    try:
        subprocess.run(
            args, env=env, check=True, capture_output=True, text=True
        )
    except subprocess.CalledProcessError as error:
        stderr = error.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        details = stderr.strip() if stderr else str(error)
        raise RuntimeError(
            f"Failed to reset test database {database_name!r}:\n{details}"
        ) from error

    # Seed migrations for test database
    conn = psycopg2.connect(
        dbname=database_name,
        user=app.config["DATABASE_USER"],
        password=app.config["DATABASE_PASS"],
        host=app.config["DATABASE_HOST"],
        port=app.config["DATABASE_PORT"],
    )

    try:
        with conn, conn.cursor() as cur:
            seed_migrations(cur, INSTALL_DIR / "upgrade")
    finally:
        conn.close()
