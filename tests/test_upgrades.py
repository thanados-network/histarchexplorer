from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import psycopg2
import pytest
from flask import Flask
from flask.testing import FlaskClient

import install.upgrade as upgrade_mod
from histarchexplorer.models.settings import Settings
from histarchexplorer.services.admin_database import reset_database
from install.install_script import seed_migrations
from tests.base import TEST_DATABASE_NAME, reset_test_database


@pytest.fixture()
def isolated_upgrade_env(
    app_instance: Flask,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[psycopg2.extensions.cursor, Path]]:
    """Run upgrade.py against a temp migrations dir and restore DB state."""
    upgrade_dir = tmp_path / "upgrade"
    upgrade_dir.mkdir()
    monkeypatch.setattr(upgrade_mod, "__file__", str(tmp_path / "upgrade.py"))

    real_upgrade_dir = (
        Path(app_instance.root_path).parent / "install" / "upgrade"
    )
    conn = psycopg2.connect(
        dbname=app_instance.config["DATABASE_NAME"],
        user=app_instance.config["DATABASE_USER"],
        password=app_instance.config["DATABASE_PASS"],
        host=app_instance.config["DATABASE_HOST"],
        port=app_instance.config["DATABASE_PORT"],
    )
    conn.autocommit = True
    cur = conn.cursor()
    try:
        with patch(
            "histarchexplorer.views.admin.system.refresh_system_caches"
        ):
            yield cur, upgrade_dir
    finally:
        cur.execute("DROP TABLE IF EXISTS tng.test_upgrade_order CASCADE;")
        cur.execute("DROP TABLE IF EXISTS tng.test_rollback_table CASCADE;")
        cur.execute("DROP TABLE IF EXISTS tng.schema_migrations CASCADE;")
        upgrade_mod.create_migrations_table(cur)
        seed_migrations(cur, real_upgrade_dir)
        cur.close()
        conn.close()


def test_upgrade_creates_migrations_table(isolated_upgrade_env) -> None:
    cur, _upgrade_dir = isolated_upgrade_env
    cur.execute("DROP TABLE IF EXISTS tng.schema_migrations CASCADE;")

    upgrade_mod.main()

    cur.execute(
        "SELECT EXISTS ("
        "  SELECT FROM information_schema.tables "
        "  WHERE table_schema = 'tng' AND table_name = 'schema_migrations'"
        ")"
    )
    assert cur.fetchone()[0] is True
    cur.execute("SELECT version FROM tng.schema_migrations;")
    assert cur.fetchall() == []


def test_upgrade_applies_migrations_in_semver_order(
    isolated_upgrade_env,
) -> None:
    cur, upgrade_dir = isolated_upgrade_env
    cur.execute("DROP TABLE IF EXISTS tng.schema_migrations CASCADE;")

    # Write 99.0.0 before 98.0.0; 99 depends on table created by 98.
    (upgrade_dir / "99.0.0.sql").write_text(
        "INSERT INTO tng.test_upgrade_order (step) VALUES (99);\n",
        encoding="utf-8",
    )
    (upgrade_dir / "98.0.0.sql").write_text(
        "CREATE TABLE tng.test_upgrade_order (step integer);\n"
        "INSERT INTO tng.test_upgrade_order (step) VALUES (98);\n",
        encoding="utf-8",
    )

    upgrade_mod.main()

    cur.execute("SELECT step FROM tng.test_upgrade_order ORDER BY step;")
    assert [row[0] for row in cur.fetchall()] == [98, 99]


def test_upgrade_rolls_back_failed_migration(isolated_upgrade_env) -> None:
    cur, upgrade_dir = isolated_upgrade_env
    cur.execute("DROP TABLE IF EXISTS tng.schema_migrations CASCADE;")
    (upgrade_dir / "97.0.0.sql").write_text(
        "CREATE TABLE tng.test_rollback_table (id integer);\n"
        "INVALID SQL STATEMENT;\n",
        encoding="utf-8",
    )

    with pytest.raises(psycopg2.Error):
        upgrade_mod.main()

    cur.execute(
        "SELECT EXISTS ("
        "  SELECT FROM information_schema.tables "
        "  WHERE table_schema = 'tng' AND table_name = 'test_rollback_table'"
        ")"
    )
    assert cur.fetchone()[0] is False
    cur.execute(
        "SELECT version FROM tng.schema_migrations WHERE version = '97.0.0';"
    )
    assert cur.fetchone() is None


def test_upgrade_is_idempotent(isolated_upgrade_env, capsys) -> None:
    cur, upgrade_dir = isolated_upgrade_env
    cur.execute("DROP TABLE IF EXISTS tng.schema_migrations CASCADE;")
    (upgrade_dir / "98.0.0.sql").write_text("SELECT 1;\n", encoding="utf-8")

    upgrade_mod.main()
    capsys.readouterr()
    upgrade_mod.main()
    assert "Database is up to date" in capsys.readouterr().out


def test_reset_then_applies_all_migrations_and_preserves_baseline(
    app_instance: Flask,
) -> None:
    database_name = app_instance.config["DATABASE_NAME"]
    assert isinstance(database_name, str) and TEST_DATABASE_NAME.fullmatch(
        database_name
    )

    try:
        reset_database(app_instance.root_path, app_instance.config)
        with patch(
            "histarchexplorer.views.admin.system.refresh_system_caches"
        ):
            upgrade_mod.main()

        conn = psycopg2.connect(
            dbname=database_name,
            user=app_instance.config["DATABASE_USER"],
            password=app_instance.config["DATABASE_PASS"],
            host=app_instance.config["DATABASE_HOST"],
            port=app_instance.config["DATABASE_PORT"],
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT to_regclass('tng.publications'), "
                    "to_regclass('tng.publication_entities')"
                )
                assert cur.fetchone() == (
                    "tng.publications",
                    "tng.publication_entities",
                )

                cur.execute(
                    "SELECT version FROM tng.schema_migrations "
                    "ORDER BY version"
                )
                assert {row[0] for row in cur.fetchall()} == {
                    "0.1.0",
                    "0.2.0",
                    "0.3.0",
                    "0.4.0",
                    "0.5.0",
                    "0.6.0",
                    "0.7.0",
                }
                assert upgrade_mod.get_pending_migrations(cur) == []

                cur.execute(
                    "SELECT value = '\"relic.png\"'::jsonb "
                    "FROM tng.system_settings WHERE key = 'nav_logo'"
                )
                assert cur.fetchone()[0] is True

                cur.execute(
                    "SELECT value -> 'vocabulary' ->> 'show' "
                    "FROM tng.system_settings WHERE key = 'menu_management'"
                )
                assert cur.fetchone()[0] == "true"
        finally:
            conn.close()
    finally:
        reset_test_database()


def test_get_pending_migrations_helper(isolated_upgrade_env) -> None:
    cur, upgrade_dir = isolated_upgrade_env
    assert "99.9.9" not in upgrade_mod.get_pending_migrations(cur)

    (upgrade_dir / "99.9.9.sql").write_text("SELECT 1;\n", encoding="utf-8")
    assert "99.9.9" in upgrade_mod.get_pending_migrations(cur)


def test_ui_notification_banner_authenticated(
    authenticated_client: FlaskClient,
) -> None:
    with patch(
        "install.upgrade.get_pending_migrations", return_value=["99.9.9"]
    ):
        response = authenticated_client.get("/")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Database upgrade required!" in html
        assert "99.9.9" in html
        assert "uv run python install/upgrade.py" in html

    with patch("install.upgrade.get_pending_migrations", return_value=[]):
        response_no_upgrades = authenticated_client.get("/")
        assert response_no_upgrades.status_code == 200
        assert (
            "Database upgrade required!"
            not in response_no_upgrades.get_data(as_text=True)
        )


def test_ui_notification_banner_hidden_for_anonymous(
    client: FlaskClient,
) -> None:
    open_settings = Settings(access_restriction=False)
    with (
        patch(
            "histarchexplorer.Settings.load_from_db",
            return_value=open_settings,
        ),
        patch(
            "install.upgrade.get_pending_migrations", return_value=["99.9.9"]
        ),
    ):
        response_anon = client.get("/")
        assert response_anon.status_code == 200
        assert "Database upgrade required!" not in response_anon.get_data(
            as_text=True
        )
