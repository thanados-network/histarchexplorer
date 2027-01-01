import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from flask import Flask

import install.upgrade as upgrade_mod
from histarchexplorer.services.admin_database import reset_database
from tests.base import INSTALL_DIR, reset_test_database

TEST_DIR = Path(__file__).parent
LEGACY_STRUCTURE = TEST_DIR / "fixtures" / "schema_0.5.0.sql"
OBJECT_HEADER = re.compile(
    r"^-- Name: (?P<name>.*); Type: (?P<type>[^;]+); "
    r"Schema: (?P<schema>[^;]+); Owner: .*$"
)
PG_RESTRICT_LINE = re.compile(r"^\\(?:un)?restrict\s+\S+\s*$")
CREATE_TABLE = re.compile(r"^CREATE TABLE [^\n(]+\(\n", re.MULTILINE)


def _database_env(config: Mapping[str, Any]) -> dict[str, str]:
    env = os.environ.copy()
    env["PGPASSWORD"] = str(config["DATABASE_PASS"])
    return env


def _run_psql(app: Flask, sql_files: tuple[Path, ...]) -> None:
    config = app.config
    args = [
        "psql",
        "-X",
        "--no-password",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        str(config["DATABASE_USER"]),
        "-h",
        str(config["DATABASE_HOST"]),
        "-p",
        str(config["DATABASE_PORT"]),
        "-d",
        str(config["DATABASE_NAME"]),
    ]
    for sql_file in sql_files:
        args.extend(["-f", str(sql_file)])

    subprocess.run(
        args,
        env=_database_env(config),
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _split_table_columns(definition: str) -> list[str]:
    columns: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    index = 0

    while index < len(definition):
        character = definition[index]
        if quote is not None:
            if character == quote:
                escaped_quote = (
                    index + 1 < len(definition)
                    and definition[index + 1] == quote
                )
                if escaped_quote:
                    index += 2
                    continue
                quote = None
        elif character in "'\"":
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == "," and depth == 0:
            columns.append(definition[start:index].strip())
            start = index + 1
        index += 1

    final_column = definition[start:].strip()
    if final_column:
        columns.append(final_column)
    return columns


def _sort_table_columns(sql: str) -> str:
    match = CREATE_TABLE.search(sql)
    if match is None:
        return sql

    closing = sql.find("\n);", match.end())
    if closing == -1:
        return sql

    columns = _split_table_columns(sql[match.end() : closing])
    columns.sort(key=lambda column: " ".join(column.split()))
    normalized = "\n    " + ",\n    ".join(columns)
    return sql[: match.end()] + normalized + sql[closing:]


def _parse_schema_dump(dump: str) -> dict[str, str]:
    objects: dict[str, str] = {}
    object_key: str | None = None
    object_type = ""
    object_lines: list[str] = []

    def save_object() -> None:
        if object_key is None:
            return
        sql = "\n".join(line.rstrip() for line in object_lines).strip()
        if object_type == "TABLE":
            sql = _sort_table_columns(sql)
        objects[object_key] = sql

    for line in dump.splitlines():
        if PG_RESTRICT_LINE.fullmatch(line):
            continue
        match = OBJECT_HEADER.match(line)
        if match is not None:
            save_object()
            object_type = match.group("type")
            object_key = (
                f"{match.group('schema')}.{match.group('name')} "
                f"[{object_type}]"
            )
            object_lines = []
        elif object_key is not None:
            object_lines.append(line)

    save_object()
    return objects


def test_schema_dump_parser_ignores_tokens_and_column_order() -> None:
    header = "-- Name: example; Type: TABLE; Schema: tng; Owner: -"
    first_dump = "\n".join(
        [
            "\\restrict first-token",
            header,
            "CREATE TABLE tng.example (",
            "    first integer,",
            "    second text",
            ");",
            "\\unrestrict first-token",
        ]
    )
    second_dump = "\n".join(
        [
            "\\restrict second-token",
            header,
            "CREATE TABLE tng.example (",
            "    second text,",
            "    first integer",
            ");",
            "\\unrestrict second-token",
        ]
    )

    assert _parse_schema_dump(first_dump) == _parse_schema_dump(second_dump)


def _dump_schema(app: Flask) -> dict[str, str]:
    config = app.config
    result = subprocess.run(
        [
            "pg_dump",
            "--no-password",
            "--schema-only",
            "--schema=tng",
            "--no-owner",
            "--no-privileges",
            "-U",
            str(config["DATABASE_USER"]),
            "-h",
            str(config["DATABASE_HOST"]),
            "-p",
            str(config["DATABASE_PORT"]),
            "-d",
            str(config["DATABASE_NAME"]),
        ],
        env=_database_env(config),
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return _parse_schema_dump(result.stdout)


def _assert_schema_match(
    expected: dict[str, str],
    actual: dict[str, str],
    expected_name: str,
    actual_name: str,
) -> None:
    different_objects = sorted(
        key
        for key in expected.keys() | actual.keys()
        if expected.get(key) != actual.get(key)
    )
    if not different_objects:
        return

    details = []
    for key in different_objects:
        if key not in expected:
            reason = f"present only in {actual_name}"
        elif key not in actual:
            reason = f"missing from {actual_name}"
        else:
            reason = "definitions differ"
        details.append(f"- {key}: {reason}")

    pytest.fail(
        f"Schema drift between {expected_name} and {actual_name}:\n"
        + "\n".join(details)
        + "\nKeep install/1_structure.sql and the upgrade migrations aligned."
    )


def _apply_pending_migrations() -> None:
    with patch("histarchexplorer.views.admin.system.refresh_system_caches"):
        upgrade_mod.main()


def test_reset_and_upgrade_schema_matches_fresh_install(
    app_instance: Flask,
) -> None:
    reset_test_database()
    try:
        _run_psql(
            app_instance,
            (
                INSTALL_DIR / "1_structure.sql",
                INSTALL_DIR / "2_data_model.sql",
            ),
        )
        fresh_schema = _dump_schema(app_instance)

        reset_database(app_instance.root_path, app_instance.config)
        _apply_pending_migrations()
        upgraded_schema = _dump_schema(app_instance)

        _assert_schema_match(
            fresh_schema,
            upgraded_schema,
            "fresh installation",
            "reset plus upgrades",
        )
    finally:
        reset_test_database()


def test_0_5_upgrade_schema_matches_fresh_install(
    app_instance: Flask,
) -> None:
    reset_test_database()
    try:
        _run_psql(
            app_instance,
            (LEGACY_STRUCTURE, INSTALL_DIR / "2_data_model.sql"),
        )
        _apply_pending_migrations()
        legacy_upgraded_schema = _dump_schema(app_instance)

        _run_psql(
            app_instance,
            (
                INSTALL_DIR / "1_structure.sql",
                INSTALL_DIR / "2_data_model.sql",
            ),
        )
        fresh_schema = _dump_schema(app_instance)

        _assert_schema_match(
            fresh_schema,
            legacy_upgraded_schema,
            "fresh installation",
            "0.5.0 baseline plus upgrades",
        )
    finally:
        reset_test_database()
