from typing import Any

from histarchexplorer import get_openatlas_cursor

SQL = """
    SELECT
        u.id,
        u.username,
        u.password,
        u.active,
        u.real_name,
        u.info,
        u.created,
        u.modified,
        u.email,
        r.name as group_name
    FROM web."user" u
    LEFT JOIN web.group r ON u.group_id = r.id """


def get_user_by_id(user_id: int) -> dict[str, Any]:
    cursor = get_openatlas_cursor()
    cursor.execute(f"{SQL} WHERE u.id = %(id)s;", {"id": user_id})
    return cursor.fetchone()


def get_by_username(username: str) -> dict[str, Any]:
    cursor = get_openatlas_cursor()
    cursor.execute(
        f"{SQL} WHERE LOWER(u.username) = LOWER(%(username)s);",
        {"username": username},
    )
    return cursor.fetchone()
