import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import bleach  # type: ignore[import-untyped]
from flask import abort, current_app, g
from psycopg2 import sql

from histarchexplorer.services.config_cache import invalidate_config_cache

ALLOWED_SORT_TABLES = {"links", "maps", "entities", "predefined_filters"}


@contextmanager
def transaction() -> Iterator[None]:
    """Execute multi-statement database operations atomically (reentrant)."""
    db = getattr(g, "db", None)
    if db is None or not isinstance(getattr(db, "autocommit", None), bool):
        yield
        return
    if not db.autocommit:
        yield
        return
    db.autocommit = False
    try:
        yield
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.autocommit = True


ALLOWED_HTML_TAGS = [
    "b",
    "strong",
    "i",
    "em",
    "u",
    "a",
    "ul",
    "ol",
    "li",
    "p",
    "br",
    "span",
    "img",
]

ALLOWED_HTML_ATTRIBUTES = {
    "a": ["href", "title", "target", "rel"],
    "img": ["src", "alt"],
}

ALLOWED_HTML_PROTOCOLS = ["http", "https", "mailto"]


def sanitize_richtext(html: str) -> str:
    """Sanitize user-provided HTML for rich text fields."""
    return bleach.clean(
        html,
        tags=ALLOWED_HTML_TAGS,
        attributes=ALLOWED_HTML_ATTRIBUTES,
        protocols=ALLOWED_HTML_PROTOCOLS,
        strip=True,
    )


def get_config_links() -> Any:
    g.cursor.execute(
        """
        SELECT l.id        AS link_id,
               l.sortorder AS sortorder,
               s.id        AS start_id,
               s.name      AS start_name,
               cp.name     AS config_property,
               cp.id       AS property_id,
               'direct'    AS direction,
               e.name      AS end_name,
               e.id        AS end_id,
               r.name      AS role,
               r.id        AS role_id
        FROM tng.links l
                 JOIN tng.entities s ON l.domain_id = s.id
                 JOIN tng.entities e ON l.range_id = e.id
                 JOIN tng.properties cp ON l.property = cp.id
                 LEFT JOIN tng.entities r ON l.attribute = r.id
        UNION ALL
        SELECT l.id        AS link_id,
               l.sortorder AS sortorder,
               s.id        AS start_id,
               s.name      AS start_name,
               cp.name_inv AS config_property,
               cp.id       AS property_id,
               'inverse'   AS direction,
               e.name      AS end_name,
               e.id        AS end_id,
               r.name      AS role,
               r.id        AS role_id
        FROM tng.links l
                 JOIN tng.entities s ON l.range_id = s.id
                 JOIN tng.entities e ON l.domain_id = e.id
                 JOIN tng.properties cp ON l.property = cp.id
                 LEFT JOIN tng.entities r ON l.attribute = r.id
        ORDER BY sortorder
        """
    )
    return g.cursor.fetchall()


def get_config_properties() -> Any:
    g.cursor.execute(
        """
        SELECT id, name, domain_type_id, range_type_id, 'direct' AS direction
        FROM tng.properties
        UNION ALL
        SELECT id,
               name_inv,
               range_type_id,
               domain_type_id,
               'inverse' AS direction
        FROM tng.properties"""
    )
    return g.cursor.fetchall()


def get_config_class_by_id(id_: int) -> int | None:
    g.cursor.execute("SELECT class_id FROM tng.entities WHERE id = %s", (id_,))
    return (g.cursor.fetchone() or {}).get("class_id")


def add_new_map(data: dict[str, str]) -> int:
    g.cursor.execute(
        """
        INSERT INTO tng.maps
            (name, display_name, sortorder, tilestring)
        VALUES (%(name)s, %(display_name)s, %(sort_order)s, %(tile_string)s)
        RETURNING id
        """,
        {
            "name": data.get("name"),
            "display_name": data.get("display_name"),
            "sort_order": data.get("sort_order"),
            "tile_string": data.get("tile_string"),
        },
    )

    row = g.cursor.fetchone()
    return row["id"] if row else 0


def delete_map(map_id: int) -> None:
    g.cursor.execute(
        "DELETE FROM tng.maps WHERE id = %(map_id)s", {"map_id": map_id}
    )


def update_map(data: dict[str, str]) -> None:
    g.cursor.execute(
        """
        UPDATE tng.maps
        SET name         = NULLIF(%(name)s, ''),
            display_name = NULLIF(%(display_name)s, ''),
            sortorder    = CASE
                               WHEN %(sortorder)s = '' THEN NULL
                               ELSE CAST(%(sortorder)s AS integer)
                END,
            tilestring   = NULLIF(%(tilestring)s, '')
        WHERE id = %(map_id)s
        """,
        {
            "name": data.get("name"),
            "display_name": data.get("display_name"),
            "sortorder": data.get("sortorder"),
            "tilestring": data.get("tilestring"),
            "map_id": data.get("map_id"),
        },
    )


class TooManyMainProjects(Exception):
    pass


def _main_project_class_id() -> int:
    return int(getattr(g, "config_classes", {}).get("main-project", 5))


def check_if_main_project_exist() -> bool:
    g.cursor.execute(
        "SELECT 1 FROM tng.entities WHERE class_id = %s LIMIT 1",
        (_main_project_class_id(),),
    )
    return g.cursor.fetchone() is not None


def delete_entry(id_: int) -> None:
    g.cursor.execute("DELETE FROM tng.entities WHERE id = %(id)s", {"id": id_})
    invalidate_config_cache()


def add_entry(data: Mapping[str, Any]) -> int:
    config_class = g.config_classes_map.get(data["category"])
    if config_class is None:
        raise ValueError(f"Unknown category {data['category']}")
    if (
        config_class == _main_project_class_id()
        and check_if_main_project_exist()
    ):
        raise TooManyMainProjects()
    with transaction():
        g.cursor.execute(
            """
            INSERT INTO tng.entities
            (email, website, orcid_id, image, case_study_type_id, class_id,
             acronym, license_id)
            VALUES (NULLIF(%(email)s, ''),
                    NULLIF(%(website)s, ''),
                    NULLIF(%(orcid_id)s, ''),
                    NULLIF(%(image)s, ''),
                    %(case_study)s,
                    %(class_id)s,
                    %(acronym)s,
                    %(license_id)s)
            RETURNING id
            """,
            {
                "email": data.get("email"),
                "website": data.get("website"),
                "orcid_id": data.get("orcid_id"),
                "image": data.get("image"),
                "case_study": data.get("case_study"),
                "acronym": data.get("acronym"),
                "class_id": config_class,
                "license_id": data.get("license_id"),
            },
        )

        id_ = g.cursor.fetchone()["id"]
        _upsert_jsonb_fields(id_, data)

    invalidate_config_cache()
    return id_


def update_config_entry(data: Mapping[str, Any]) -> None:
    config_id = data["config_id"]
    if not check_if_config_entry_exist(int(config_id)):
        abort(404)
    with transaction():
        g.cursor.execute(
            """
            UPDATE tng.entities
            SET email              = NULLIF(%(email)s, ''),
                website            = NULLIF(%(website)s, ''),
                orcid_id           = NULLIF(%(orcid_id)s, ''),
                image              = NULLIF(%(image)s, ''),
                case_study_type_id = %(case_study)s,
                acronym            = %(acronym)s,
                license_id         = %(license_id)s
            WHERE id = %(config_id)s
            """,
            {
                "email": data.get("email"),
                "website": data.get("website"),
                "orcid_id": data.get("orcid_id"),
                "image": data.get("image"),
                "case_study": data.get("case_study"),
                "acronym": data.get("acronym"),
                "license_id": data.get("license_id"),
                "config_id": config_id,
            },
        )
        _upsert_jsonb_fields(int(config_id), data)
    invalidate_config_cache()


def _upsert_jsonb_fields(config_id: int, data: Mapping[str, Any]) -> None:
    valid_cols = ("address", "description", "name")
    g.cursor.execute(
        "SELECT address, description, name FROM tng.entities WHERE id = %s",
        (config_id,),
    )
    row = g.cursor.fetchone()
    row_dict = row if isinstance(row, Mapping) else {}

    updated: dict[str, str] = {}
    for col in valid_cols:
        existing = row_dict.get(col)
        col_data: dict[str, Any] = (
            dict(existing) if isinstance(existing, dict) else {}
        )
        changed = False

        for lang_code in g.available_languages:
            lang_key = f"{col}_{lang_code}"
            if lang_key in data:
                val = data[lang_key]
                if col == "description" and val:
                    val = sanitize_richtext(str(val))
                if val:
                    col_data[lang_code] = val
                else:
                    col_data.pop(lang_code, None)
                changed = True

        if col in data and not any(
            f"{col}_{language_code}" in data
            for language_code in g.available_languages
        ):
            val = data.get(col, "")
            if col == "description" and val:
                val = sanitize_richtext(str(val))
            if val:
                col_data[g.language] = val
            else:
                col_data.pop(g.language, None)
            changed = True

        if changed:
            updated[col] = json.dumps(col_data)

    if updated:
        set_clauses = [f"{col} = %({col})s::jsonb" for col in updated]
        g.cursor.execute(
            f"UPDATE tng.entities SET {', '.join(set_clauses)} "
            f"WHERE id = %(config_id)s",
            {**updated, "config_id": config_id},
        )


def update_sort_order(table: str, params: list[dict[str, int]]) -> None:
    table_name = table.removeprefix("tng.")
    if table_name not in ALLOWED_SORT_TABLES:
        raise ValueError(f"Invalid table for sort order update: {table}")
    query = sql.SQL(
        "UPDATE tng.{} SET sortorder = %(order)s WHERE id = %(id)s"
    ).format(sql.Identifier(table_name))
    g.cursor.executemany(query, params)
    invalidate_config_cache()


def get_predefined_filters() -> list[dict[str, Any]]:
    """Return predefined filters in their configured display order."""
    g.cursor.execute("""
        SELECT id, sortorder, label, description, icon, tabs,
               filter_parameters
        FROM tng.predefined_filters
        ORDER BY sortorder, id""")
    return g.cursor.fetchall()


def add_predefined_filter(data: dict[str, Any]) -> None:
    g.cursor.execute(
        """
        INSERT INTO tng.predefined_filters
            (sortorder, label, description, icon, tabs, filter_parameters)
        VALUES (
            (SELECT COALESCE(MAX(sortorder), 0) + 1
             FROM tng.predefined_filters),
            %(label)s::jsonb, %(description)s::jsonb, %(icon)s,
            %(tabs)s::jsonb, %(filter_parameters)s::jsonb)""",
        data,
    )
    invalidate_config_cache()


def update_predefined_filter(filter_id: int, data: dict[str, Any]) -> None:
    g.cursor.execute(
        """
        UPDATE tng.predefined_filters
        SET label = %(label)s::jsonb,
            description = %(description)s::jsonb,
            icon = %(icon)s,
            tabs = %(tabs)s::jsonb,
            filter_parameters = %(filter_parameters)s::jsonb
        WHERE id = %(id)s""",
        {**data, "id": filter_id},
    )
    invalidate_config_cache()


def delete_predefined_filter(filter_id: int) -> None:
    g.cursor.execute(
        "DELETE FROM tng.predefined_filters WHERE id = %s", (filter_id,)
    )
    invalidate_config_cache()


def update_predefined_filter_order(params: list[dict[str, int]]) -> None:
    if not params:
        return

    with transaction():
        g.cursor.execute(
            "SELECT COALESCE(MAX(sortorder), 0) AS max_sortorder "
            "FROM tng.predefined_filters"
        )
        max_sortorder = g.cursor.fetchone()["max_sortorder"]
        temp_offset = max_sortorder + len(params) + 1

        temp_params = [
            {"temp_order": row["order"] + temp_offset, "id": row["id"]}
            for row in params
        ]
        g.cursor.executemany(
            "UPDATE tng.predefined_filters SET sortorder = %(temp_order)s "
            "WHERE id = %(id)s",
            temp_params,
        )

        g.cursor.executemany(
            "UPDATE tng.predefined_filters SET sortorder = %(order)s "
            "WHERE id = %(id)s",
            params,
        )
    invalidate_config_cache()


def check_sortorder() -> int:
    g.cursor.execute(
        """
        SELECT COALESCE(MAX(sortorder) + 1, 1) AS next_order
        FROM tng.links
        WHERE sortorder IS NOT NULL"""
    )
    return g.cursor.fetchone()["next_order"]


def add_link(data: dict[str, Any]) -> None:
    g.cursor.execute(
        """
        INSERT INTO tng.links
        (domain_id, range_id, property, attribute, sortorder)
        VALUES (%(domain)s, %(range)s, %(prop)s, NULLIF(%(attribute)s, 0),
                %(sortorder)s)
        """,
        {
            "domain": data.get("domain"),
            "range": data.get("range"),
            "prop": data.get("prop"),
            "attribute": data.get("role"),
            "sortorder": data.get("sortorder"),
        },
    )
    invalidate_config_cache()


def delete_link(id_: int) -> None:
    g.cursor.execute(
        """
        DELETE
        FROM tng.links
        WHERE id = %(link_id)s
        """,
        {"link_id": id_},
    )
    invalidate_config_cache()


def check_if_config_entry_exist(id_: int) -> bool:
    g.cursor.execute(
        "SELECT 1 FROM tng.entities WHERE id = %(id)s", {"id": id_}
    )
    return g.cursor.fetchone() is not None


def get_licenses() -> Any:
    g.cursor.execute("SELECT * FROM tng.licenses ORDER BY category, label")
    return g.cursor.fetchall()


def get_file_licenses() -> dict[str, Any]:
    g.cursor.execute("""
        SELECT f.type, f.filename, fl.license_id, fl.attribution
        FROM tng.file_licenses fl
        JOIN tng.files f ON fl.file_id = f.id
    """)
    return {
        f"{row['type']}:{row['filename']}": {
            "license_id": row["license_id"],
            "attribution": row["attribution"],
        }
        for row in g.cursor.fetchall()
    }


def add_license(spdx_id: str, uri: str, label: str, category: str) -> None:
    g.cursor.execute(
        """
        INSERT INTO tng.licenses (spdx_id, uri, label, category)
        VALUES (%(spdx_id)s, %(uri)s, %(label)s, %(category)s)
        ON CONFLICT (spdx_id) DO NOTHING
        """,
        {"spdx_id": spdx_id, "uri": uri, "label": label, "category": category},
    )


def delete_license(license_id: int) -> None:
    g.cursor.execute(
        "DELETE FROM tng.licenses WHERE id = %(id)s", {"id": license_id}
    )


def update_file_license(
    filename: str,
    license_id: int | None,
    attribution: str | None,
    file_type: str | None = None,
) -> None:
    if file_type:
        g.cursor.execute(
            "SELECT id FROM tng.files WHERE filename = %s AND type = %s",
            (filename, file_type),
        )
    else:
        g.cursor.execute(
            "SELECT id FROM tng.files WHERE filename = %s", (filename,)
        )
    res = g.cursor.fetchone()
    if not res:
        return
    file_id = res["id"]
    effective_license_id = license_id if license_id else None
    effective_attribution = (attribution or "").strip() or None

    if effective_license_id is None and effective_attribution is None:
        g.cursor.execute(
            "DELETE FROM tng.file_licenses WHERE file_id = %s", (file_id,)
        )
        return

    g.cursor.execute(
        """
        INSERT INTO tng.file_licenses (file_id, license_id, attribution)
        VALUES (%(file_id)s, %(license_id)s, %(attribution)s)
        ON CONFLICT (file_id) DO UPDATE
        SET license_id = %(license_id)s, attribution = %(attribution)s
        """,
        {
            "file_id": file_id,
            "license_id": effective_license_id,
            "attribution": effective_attribution,
        },
    )


def get_all_files_from_db(file_type: str) -> list[dict[str, Any]]:
    g.cursor.execute(
        "SELECT id, filename, is_default FROM tng.files "
        "WHERE type = %s AND is_active = TRUE ORDER BY filename",
        (file_type,),
    )
    return [
        {
            "id": row["id"],
            "filename": row["filename"],
            "is_default": row["is_default"],
        }
        for row in g.cursor.fetchall()
    ]


def get_files_by_type_from_db(file_type: str) -> list[dict[str, Any]]:
    return get_all_files_from_db(file_type)


def add_file_to_db(
    filename: str, file_type: str, is_default: bool = False
) -> None:
    g.cursor.execute(
        "SELECT id FROM tng.files "
        "WHERE filename = %(filename)s AND type = %(type)s",
        {"filename": filename, "type": file_type},
    )
    row = g.cursor.fetchone()
    if row:
        g.cursor.execute(
            "UPDATE tng.files "
            "SET is_active = TRUE, is_default = %(is_default)s "
            "WHERE id = %(id)s",
            {"id": row["id"], "is_default": is_default},
        )
    else:
        g.cursor.execute(
            "INSERT INTO tng.files (type, filename, is_default, is_active) "
            "VALUES (%(type)s, %(filename)s, %(is_default)s, TRUE)",
            {
                "type": file_type,
                "filename": filename,
                "is_default": is_default,
            },
        )


def delete_file_from_db(filename: str, file_type: str) -> None:
    g.cursor.execute(
        "SELECT is_default FROM tng.files "
        "WHERE filename = %(filename)s AND type = %(type)s",
        {"filename": filename, "type": file_type},
    )
    row = g.cursor.fetchone()
    if row and row["is_default"]:
        g.cursor.execute(
            "UPDATE tng.files SET is_active = FALSE "
            "WHERE filename = %(filename)s AND type = %(type)s",
            {"filename": filename, "type": file_type},
        )
    else:
        g.cursor.execute(
            "DELETE FROM tng.files "
            "WHERE filename = %(filename)s AND type = %(type)s",
            {"filename": filename, "type": file_type},
        )


def rename_file_in_db(old_name: str, new_name: str, file_type: str) -> None:
    g.cursor.execute(
        "UPDATE tng.files SET filename = %(new_name)s "
        "WHERE filename = %(old_name)s AND type = %(type)s",
        {"old_name": old_name, "new_name": new_name, "type": file_type},
    )


def synchronize_files_with_db(
    file_type: str, folder_path: str, is_default_source: bool
) -> None:
    if not os.path.exists(folder_path):
        return

    fs_files = {f for f in os.listdir(folder_path) if not f.startswith(".")}

    g.cursor.execute(
        "SELECT filename FROM tng.files WHERE type = %s", (file_type,)
    )
    db_filenames = {row["filename"] for row in g.cursor.fetchall()}

    missing = sorted(fs_files - db_filenames)
    if missing:
        params = [
            {
                "type": file_type,
                "filename": name,
                "is_default": is_default_source,
            }
            for name in missing
        ]
        g.cursor.executemany(
            "INSERT INTO tng.files (type, filename, is_default, is_active) "
            "VALUES (%(type)s, %(filename)s, %(is_default)s, TRUE) "
            "ON CONFLICT (type, filename) DO UPDATE "
            "SET is_active = TRUE, is_default = EXCLUDED.is_default",
            params,
        )


def get_all_logos_from_db() -> list[dict[str, Any]]:
    return get_all_files_from_db("logo")


def add_logo_to_db(filename: str, is_default: bool = False) -> None:
    add_file_to_db(filename, "logo", is_default)


def delete_logo_from_db(filename: str) -> None:
    delete_file_from_db(filename, "logo")


def rename_logo_in_db(old_name: str, new_name: str) -> None:
    rename_file_in_db(old_name, new_name, "logo")


def synchronize_logos_with_db() -> None:
    static_folder = current_app.static_folder or ""
    logo_path = os.path.join(static_folder, "images", "logos")
    uploaded_logo_path = os.path.join(
        current_app.root_path, "..", "uploads", "logos"
    )
    synchronize_files_with_db("logo", logo_path, is_default_source=True)
    synchronize_files_with_db(
        "logo", uploaded_logo_path, is_default_source=False
    )


def get_all_assets_from_db() -> list[dict[str, Any]]:
    return get_all_files_from_db("asset")


def add_asset_to_db(filename: str, is_default: bool = False) -> None:
    add_file_to_db(filename, "asset", is_default)


def delete_asset_from_db(filename: str) -> None:
    delete_file_from_db(filename, "asset")


def rename_asset_in_db(old_name: str, new_name: str) -> None:
    rename_file_in_db(old_name, new_name, "asset")


def synchronize_assets_with_db() -> None:
    static_folder = current_app.static_folder or ""
    asset_path = os.path.join(static_folder, "assets")
    uploaded_asset_path = os.path.join(
        current_app.root_path, "..", "uploads", "assets"
    )
    synchronize_files_with_db("asset", asset_path, is_default_source=True)
    synchronize_files_with_db(
        "asset", uploaded_asset_path, is_default_source=False
    )


def get_all_teams_from_db() -> list[dict[str, Any]]:
    return get_all_files_from_db("team")


def add_team_to_db(filename: str, is_default: bool = False) -> None:
    add_file_to_db(filename, "team", is_default)


def delete_team_from_db(filename: str) -> None:
    delete_file_from_db(filename, "team")


def rename_team_in_db(old_name: str, new_name: str) -> None:
    rename_file_in_db(old_name, new_name, "team")


def _deactivate_missing_files(file_type: str, paths: list[str]) -> None:
    all_fs_files = set()
    for path in paths:
        if os.path.exists(path):
            for f in os.listdir(path):
                if not f.startswith("."):
                    all_fs_files.add(f)

    g.cursor.execute(
        "SELECT id, filename FROM tng.files "
        "WHERE type = %s AND is_active = TRUE",
        (file_type,),
    )
    stale_ids = [
        row["id"]
        for row in g.cursor.fetchall()
        if row["filename"] not in all_fs_files
    ]
    if stale_ids:
        g.cursor.execute(
            "UPDATE tng.files SET is_active = FALSE WHERE id = ANY(%s)",
            (stale_ids,),
        )


def synchronize_teams_with_db() -> None:
    file_type = "team"
    static_folder = current_app.static_folder or ""
    static_team_path = os.path.join(static_folder, "images", "team")
    uploaded_team_path = os.path.join(
        current_app.root_path, "..", "uploads", "team"
    )

    synchronize_files_with_db(
        file_type, static_team_path, is_default_source=True
    )
    synchronize_files_with_db(
        file_type, uploaded_team_path, is_default_source=False
    )
    _deactivate_missing_files(
        file_type, [static_team_path, uploaded_team_path]
    )


def synchronize_icons_with_db() -> None:
    file_type = "icon"
    static_folder = current_app.static_folder or ""
    static_icon_path = os.path.join(static_folder, "images", "icons")
    uploaded_icon_path = os.path.join(
        current_app.root_path, "..", "uploads", "icons"
    )

    synchronize_files_with_db(
        file_type, static_icon_path, is_default_source=True
    )
    synchronize_files_with_db(
        file_type, uploaded_icon_path, is_default_source=False
    )
    _deactivate_missing_files(
        file_type, [static_icon_path, uploaded_icon_path]
    )
