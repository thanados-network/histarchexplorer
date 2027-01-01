from typing import Any

import psycopg2.extras
from flask import g

from histarchexplorer.database.admin import transaction
from histarchexplorer.services.config_cache import invalidate_config_cache


def create_settings_table() -> None:
    g.cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS
            tng.system_settings
        (
            key   TEXT PRIMARY KEY,
            value JSONB NOT NULL
        ); """
    )


def get_settings() -> list[dict[str, Any]]:
    g.cursor.execute("SELECT key, value FROM tng.system_settings")
    return g.cursor.fetchall()


def set_default_settings(key: str, value: Any) -> None:
    g.cursor.execute(
        """
        INSERT INTO tng.system_settings (key, value)
        VALUES (%s, %s)
        ON CONFLICT (key) DO NOTHING
        """,
        (key, psycopg2.extras.Json(value)),
    )
    invalidate_config_cache()


def save_settings(key: str, value: Any) -> None:
    g.cursor.execute(
        """
                INSERT INTO tng.system_settings (key, value)
                VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """,
        (key, psycopg2.extras.Json(value)),
    )
    invalidate_config_cache()


def save_settings_batch(items: dict[str, Any]) -> None:
    if not items:
        return
    rows = [(key, psycopg2.extras.Json(val)) for key, val in items.items()]
    with transaction():
        psycopg2.extras.execute_values(
            g.cursor,
            """
            INSERT INTO tng.system_settings (key, value)
            VALUES %s
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """,
            rows,
        )
    invalidate_config_cache()
