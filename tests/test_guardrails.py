import socket
from pathlib import Path

import pytest

from scripts.check_guardrails import (
    check_sql_files,
    check_template_scripts,
    main,
    strip_sql_non_code,
)


def test_strip_sql_non_code_ignores_comments_strings_and_dollar_quotes() -> (
    None
):
    sql = """\
-- BEGIN comment
/* nested /* COMMIT */ ROLLBACK */
SELECT 'BEGIN', "COMMIT", 'it''s ROLLBACK';
DO $$
BEGIN
    PERFORM 1;
END $$;
DO $body$
BEGIN
    PERFORM 2;
END $body$;
"""
    cleaned = strip_sql_non_code(sql)
    assert "BEGIN" not in cleaned
    assert "COMMIT" not in cleaned
    assert "ROLLBACK" not in cleaned
    assert cleaned.count("\n") == sql.count("\n")


def test_check_sql_files_detects_top_level_tx_keywords(
    tmp_path: Path,
) -> None:
    bad = tmp_path / "99.0.0.sql"
    bad.write_text(
        "-- safe comment\n"
        "begin;\n"
        "SELECT 'commit';\n"
        "DO $$ BEGIN PERFORM 1; END $$;\n"
        "COMMIT;\n"
        "rollback;\n",
        encoding="utf-8",
    )
    findings = check_sql_files([bad])
    assert [(f.line, f.message.split("'")[1]) for f in findings] == [
        (2, "BEGIN"),
        (5, "COMMIT"),
        (6, "ROLLBACK"),
    ]


def test_check_template_scripts_allows_bootstrap_and_flags_logic(
    tmp_path: Path,
) -> None:
    template = tmp_path / "page.html"
    template.write_text(
        '<script src="/static/js/app.js"></script>\n'
        '<script type="application/json">{"fn": "function() {}"}</script>\n'
        "<script>\n"
        "  window.CFG = { id: 1, label: 'if (x)' };\n"
        "</script>\n"
        "<script>\n"
        "  document.addEventListener('DOMContentLoaded', () => {\n"
        "    fetch('/api/data');\n"
        "  });\n"
        "</script>\n",
        encoding="utf-8",
    )
    findings = check_template_scripts([template])
    assert len(findings) == 1
    assert findings[0].line == 6
    assert "arrow function" in findings[0].message
    assert "network call" in findings[0].message


def test_guardrails_cli_passes_on_repo() -> None:
    assert main([]) == 0
    assert main(["--strict-scripts"]) == 1


def test_external_network_is_blocked_by_conftest() -> None:
    with pytest.raises(RuntimeError, match="Blocked external network"):
        socket.create_connection(("93.184.216.34", 80), timeout=1)

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="Blocked external network"),
    ):
        sock.connect(("93.184.216.34", 80))

    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(RuntimeError, match="Blocked external network"),
    ):
        sock.connect_ex(("93.184.216.34", 80))
