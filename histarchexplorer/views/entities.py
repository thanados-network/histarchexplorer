from typing import Any

from flask import g, render_template

from histarchexplorer import app
from histarchexplorer.api.api_access import ApiAccess
from histarchexplorer.database import entities as db_entities
from histarchexplorer.services.config_cache import get_cached_browse_entities
from histarchexplorer.views.views import type_tree


def get_browse_list_entities(id_: int | None = None) -> dict[str, Any] | None:
    """Return cached or freshly compiled browse-list entities."""
    settings = g.settings
    key_parts = (
        id_,
        getattr(g, "language", ""),
        settings.preferred_language,
        list(getattr(g, "case_study_ids", []) or []),
        list(settings.shown_classes),
        list(settings.hidden_classes),
        list(settings.shown_types),
        list(settings.hidden_types),
        list(settings.shown_ids),
        list(settings.hidden_ids),
    )
    return get_cached_browse_entities(
        key_parts, lambda: _compute_browse_list_entities(id_)
    )


# pylint: disable=too-many-locals
def _compute_browse_list_entities(
    id_: int | None = None,
) -> dict[str, Any] | None:
    """Compile a list of entities and their geometries for browsing.

    Processes visible/hidden classes, types, and case studies to construct
    SQL conditions, fetches entities and geometries from the database,
    and returns categorized entity and count metadata.

    Args:
        id_ (int): Optional parent entity ID. If provided, filters the
            results to only include children of this entity via relation
            property 'P46' (forms part of).

    Returns:
        dict[str, Any] | None: A structured ad-hoc dictionary containing
            browsing metadata and query results, or None if an id_ was
            provided but no child entities were found.

            The dictionary contains the following keys:
            - 'shown classes' (list[str]): Class names currently visible.
            - 'hidden classes' (list[str]): Class names currently hidden.
            - 'shown types' (list[str]): List of shown type IDs.
            - 'hidden types' (list[str]): List of hidden type IDs.
            - 'shown case studies' (list[int]): Active case study IDs.
            - 'shown ids' (list[int]): Active/visible entity IDs.
            - 'hidden ids' (list[int]): Hidden entity IDs.
            - 'entities' (list[dict[str, Any]]): List of fetched entity
              records. Each entity dict contains:
                * 'id' (int): Entity database ID.
                * 'name' (str): Name of the entity.
                * 'description' (str): Detailed text description.
                * 'class' (str): System class name.
                * 'type' (str | None): Classification type label.
                * 'type_id' (int | None): Classification type ID.
                * 'begin' (str | None): Formatted start date.
                * 'end' (str | None): Formatted end date.
            - 'geometries' (dict[str, Any]): GeoJSON FeatureCollection
              containing:
                * 'type' (str): 'FeatureCollection'.
                * 'features' (list[dict]): List of GeoJSON features.
                  Each feature has keys: 'type' ('Feature'), 'geometry'
                  (dict), and 'properties' containing: 'id' (int),
                  'name' (str), and 'class' (str).
            - 'totals' (dict[str, int]): Total count of entities per
              UI category name (e.g., 'places').
            - 'counts' (dict[str, list[dict[str, int]]]): Categorized
              counts grouped by UI category name containing list of dicts
              mapping {class_name: count}.
            - 'cs_ids' (list[dict[str, Any]]): Details of case studies with
              keys: 'id' (int), 'ids' (list[int]), 'name' (str),
              'acronym' (str), and 'description' (str).
    """
    shown_ids = g.settings.shown_ids

    if id_:
        # Get p46 children if id is provided
        shown_ids = ApiAccess.get_p46_child_ids(id_)
        if not shown_ids:
            return None

    data = {
        "shown classes": g.settings.shown_classes,
        "hidden classes": g.settings.hidden_classes,
        "shown types": ApiAccess.get_type_descendant_ids(
            g.settings.shown_types
        ),
        "hidden types": ApiAccess.get_type_descendant_ids(
            g.settings.hidden_types
        ),
        "shown case studies": g.case_study_ids,
        "shown ids": shown_ids,
        "hidden ids": g.settings.hidden_ids,
    }
    where_clauses = []

    params = []

    if shown_classes := data["shown classes"]:
        where_clauses.append("e.openatlas_class_name = ANY (%s)")
        params.append(shown_classes)

    if hidden_classes := data["hidden classes"]:
        where_clauses.append("e.openatlas_class_name != ALL (%s)")
        params.append(hidden_classes)

    if shown_types := data["shown types"]:
        where_clauses.append(
            "e.id IN (SELECT a.id FROM model.entity a "
            "JOIN model.link b ON a.id = b.domain_id "
            "WHERE b.property_code = 'P2' AND b.range_id = ANY (%s))"
        )
        params.append(shown_types)

    if shown_case_studies := data["shown case studies"]:
        where_clauses.append(
            "e.id IN (SELECT a.id FROM model.entity a "
            "JOIN model.link b ON a.id = b.domain_id "
            "WHERE b.property_code = 'P2' AND b.range_id = ANY (%s))"
        )
        params.append(shown_case_studies)

    if hidden_types := data["hidden types"]:
        where_clauses.append(
            "e.id NOT IN (SELECT a.id FROM model.entity a "
            "JOIN model.link b ON a.id = b.domain_id "
            "WHERE b.property_code = 'P2' AND b.range_id = ANY (%s))"
        )
        params.append(hidden_types)

    if shown_ids_data := data["shown ids"]:
        where_clauses.append("e.id = ANY (%s)")
        params.append(shown_ids_data)
    if hidden_ids := data["hidden ids"]:
        where_clauses.append("e.id != ALL (%s)")
        params.append(hidden_ids)

    where_sql = " AND ".join(where_clauses)
    if where_sql:
        where_sql = "WHERE " + where_sql

    data["entities"] = db_entities.get_entities_list(where_sql, tuple(params))
    data["geometries"] = db_entities.get_geometries(where_sql, tuple(params))
    results = db_entities.get_class_counts(where_sql, tuple(params))

    class_count_map = {
        row["openatlas_class_name"]: row["count"] for row in results
    }

    categorized_counts = {}

    for category, class_names in app.config["VIEW_CLASSES"].items():
        category_counts = [
            {cls: class_count_map[cls]}
            for cls in class_names
            if cls in class_count_map
        ]
        if category_counts:  # Only include non-empty categories
            categorized_counts[category] = category_counts

    category_totals = {
        category: sum(next(iter(d.values())) for d in items)
        for category, items in categorized_counts.items()
    }

    data["cs_ids"] = []
    # build id lists for case studies
    if shown_case_studies:
        cs_infos = db_entities.get_case_study_infos(
            g.language, g.settings.preferred_language
        )
        for case_study in shown_case_studies:
            ids = db_entities.get_case_study_ids(case_study)
            if ids:
                cs = {"id": case_study, "ids": ids}
                for row in cs_infos:
                    if row["cs_id"] == cs["id"]:
                        if row["name"]:
                            cs["name"] = row["name"]
                            cs["acronym"] = row["name"]
                        if row["acronym"]:
                            cs["acronym"] = row["acronym"]
                        if row["description"]:
                            cs["description"] = row["description"]
                data["cs_ids"].append(cs)

    data["totals"] = category_totals
    data["counts"] = categorized_counts
    return data


# get entities and return the template
def return_entities(
    tab_name: str | None = None, id_: int | None = None
) -> str:
    """Helper function to load entities and render the browsing layout.

    Retrieves the browse list entities, configures sidebar tabs with
    updated item counts, and renders the central entity template.
    """
    data = get_browse_list_entities(id_) or {
        "entities": [],
        "counts": {},
        "totals": {},
    }

    filtered_view_classes = {
        key: tuple(list(d.keys())[0] for d in value)
        for key, value in data["counts"].items()
    }

    sidebar_elements = [
        {
            "order": i + 1,
            "route": key,
            "label": f"{key.capitalize()} ({data['totals'][key]})",
        }
        for i, key in enumerate(data["counts"].keys())
    ]

    if not tab_name and sidebar_elements:
        tab_name = str(sidebar_elements[0]["route"])

    return render_template(
        "entity.html",
        filtered_view_classes=filtered_view_classes,
        data=data,
        sidebar_elements=sidebar_elements,
        entity_id=0,
        page_name="landing",
        active_tab=tab_name,
        typetree_data=type_tree().json,
    )


@app.route("/entities")
@app.route("/entities/<tab_name>")
@app.route("/entities/<tab_name>/<int:id_>")
def entities(tab_name: str | None = None, id_: int | None = None) -> str:
    """Render the main entity browse page.

    Handles routing for the entities list, allowing optional filtering by
    tab name or a specific parent entity ID.
    """
    return return_entities(tab_name, id_)


@app.route("/get_entities/<tab_name>")
def get_entities(tab_name: str) -> str:
    """Render the partial tab template for AJAX loading of browse results.

    Returns the HTML segment corresponding to the specified browse tab.
    """
    return render_template("tabs/browse.html", tab_name=tab_name)
