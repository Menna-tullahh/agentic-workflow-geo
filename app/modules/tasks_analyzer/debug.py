from __future__ import annotations

from typing import Any, Dict

# Query dict keys that shape the query but aren't WHERE-clause filters.
_NON_FILTER_KEYS = {"group_by"}


def render_query_preview(*, table: str, query: Dict[str, Any]) -> str:
    """Render a query dict as a human-readable SQL-like string, purely for debugging/inspection.

    The dict itself (not this string) is the actual query contract passed downstream."""
    where_parts = []
    for key, value in query.items():
        if key in _NON_FILTER_KEYS:
            continue
        if isinstance(value, bool):
            where_parts.append(f"{key} = {str(value).lower()}")
        elif isinstance(value, (int, float)):
            where_parts.append(f"{key} = {value}")
        elif isinstance(value, (list, tuple, set)):
            rendered = ", ".join(f"'{v}'" for v in value)
            where_parts.append(f"{key} IN ({rendered})")
        else:
            where_parts.append(f"{key} = '{value}'")

    sql = f"SELECT * FROM {table}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    if query.get("group_by"):
        sql += f" GROUP BY {query['group_by']}"
    return sql
