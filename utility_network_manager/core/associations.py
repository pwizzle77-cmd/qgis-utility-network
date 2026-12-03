"""Containment, structural attachment, and non-coincident ("logical")
connectivity between features - the Associations Framework, section 2 of
the plugin's spec.

Stored as rows in the ``Associations`` table every utility network has
(``schema.ASSOCIATIONS_TABLE``), referencing each end by its layer's table
name and feature id. Coincident connectivity - two features sharing a
vertex - needs no row at all; that's :mod:`.topology`'s job, reading
geometry rather than this table.

Every function here takes the ``Associations`` layer explicitly (never
looks it up itself), so callers control which utility network's table is
in play and tests can use a throwaway one.
"""

from __future__ import annotations

from .schema import ASSOCIATION_TYPES

CONNECTIVITY, CONTAINMENT, ATTACHMENT = ASSOCIATION_TYPES


class AssociationError(Exception):
    """An association could not be created, removed, or found."""


def _quoted(text: str) -> str:
    return text.replace("'", "''")


def _rows_where(associations_layer, expression: str):
    from qgis.core import QgsFeatureRequest
    return associations_layer.getFeatures(QgsFeatureRequest().setFilterExpression(expression))


def _find(associations_layer, association_type, from_table, from_fid, to_table, to_fid):
    expr = (f"\"association_type\" = '{association_type}' AND "
           f"\"from_table\" = '{_quoted(from_table)}' AND \"from_fid\" = {from_fid} AND "
           f"\"to_table\" = '{_quoted(to_table)}' AND \"to_fid\" = {to_fid}")
    for feature in _rows_where(associations_layer, expr):
        return feature
    return None


def _validate_terminal(config, terminal_id, table_name: str):
    if terminal_id is None:
        return
    if config is None:
        raise AssociationError(f"{table_name}'s asset type has no terminal configuration")
    if config.terminal(terminal_id) is None:
        raise AssociationError(f"{table_name}'s terminal configuration has no terminal {terminal_id}")


def add_association(associations_layer, association_type: str,
                    from_layer, from_fid: int, to_layer, to_fid: int,
                    from_terminal: int | None = None, to_terminal: int | None = None,
                    asset_type_table=None, terminal_config_table=None,
                    asset_group_table=None, rule_set=None):
    """Create an association; raises :class:`AssociationError` if either
    feature doesn't exist, they're the same feature, it already exists, or
    (when ``rule_set`` is given) no enabled Network Rule of this type
    permits it between these two asset types.

    ``from_terminal``/``to_terminal`` only apply to a connectivity
    association, and only when ``asset_type_table`` and
    ``terminal_config_table`` are also given, so the choice can be checked
    against each feature's own asset type (see ``core/terminals.py``)."""
    if association_type not in ASSOCIATION_TYPES:
        raise AssociationError(
            f"{association_type!r} is not one of {', '.join(ASSOCIATION_TYPES)}")
    if from_layer.name() == to_layer.name() and from_fid == to_fid:
        raise AssociationError("a feature cannot be associated with itself")
    if not from_layer.getFeature(from_fid).isValid():
        raise AssociationError(f"{from_layer.name()} has no feature {from_fid}")
    if not to_layer.getFeature(to_fid).isValid():
        raise AssociationError(f"{to_layer.name()} has no feature {to_fid}")
    if _find(associations_layer, association_type, from_layer.name(), from_fid,
            to_layer.name(), to_fid) is not None:
        raise AssociationError("that association already exists")
    if rule_set is not None:
        if asset_group_table is None or asset_type_table is None:
            raise AssociationError(
                "checking network rules needs the asset group and asset type tables")
        from .rules import feature_scope
        from_scope = feature_scope(from_layer, from_layer.name(), from_fid,
                                   asset_group_table, asset_type_table)
        to_scope = feature_scope(to_layer, to_layer.name(), to_fid,
                                 asset_group_table, asset_type_table)
        if from_scope is None or to_scope is None:
            raise AssociationError(
                "could not resolve an asset type for one of these features to check network rules")
        if not rule_set.connection_is_allowed(association_type, *from_scope, *to_scope):
            raise AssociationError(
                f"no network rule allows a {association_type} association between these asset types")
    if from_terminal is not None or to_terminal is not None:
        if association_type != CONNECTIVITY:
            raise AssociationError("a terminal only applies to a connectivity association")
        if asset_type_table is None or terminal_config_table is None:
            raise AssociationError(
                "checking a terminal choice needs the asset type and terminal configuration tables")
        from .terminals import terminal_configuration_for_feature
        _validate_terminal(
            terminal_configuration_for_feature(
                from_layer, asset_type_table, terminal_config_table, from_layer.name(), from_fid),
            from_terminal, from_layer.name())
        _validate_terminal(
            terminal_configuration_for_feature(
                to_layer, asset_type_table, terminal_config_table, to_layer.name(), to_fid),
            to_terminal, to_layer.name())

    from qgis.core import QgsFeature
    from .table_rows import edit_features

    def _write():
        feature = QgsFeature(associations_layer.fields())
        feature.setAttribute("association_type", association_type)
        feature.setAttribute("from_table", from_layer.name())
        feature.setAttribute("from_fid", from_fid)
        feature.setAttribute("to_table", to_layer.name())
        feature.setAttribute("to_fid", to_fid)
        feature.setAttribute("from_terminal", from_terminal)
        feature.setAttribute("to_terminal", to_terminal)
        if not associations_layer.addFeature(feature):
            raise AssociationError(
                f"could not save the association: {associations_layer.dataProvider().error().message()}")

    edit_features(associations_layer, "Add association", _write)


def remove_association(associations_layer, association_type: str,
                       from_table: str, from_fid: int, to_table: str, to_fid: int):
    """Delete an association; raises :class:`AssociationError` if it doesn't exist."""
    feature = _find(associations_layer, association_type, from_table, from_fid, to_table, to_fid)
    if feature is None:
        raise AssociationError("that association does not exist")
    from .table_rows import edit_features

    def _delete():
        if not associations_layer.deleteFeature(feature.id()):
            raise AssociationError(
                f"could not remove the association: {associations_layer.dataProvider().error().message()}")

    edit_features(associations_layer, "Remove association", _delete)


def associations_for(associations_layer, table_name: str, fid: int, association_type: str | None = None):
    """Every association row where ``(table_name, fid)`` is either end, as
    ``(association_type, from_table, from_fid, to_table, to_fid)`` tuples."""
    type_clause = f"\"association_type\" = '{association_type}' AND " if association_type else ""
    expr = (f"{type_clause}((\"from_table\" = '{_quoted(table_name)}' AND \"from_fid\" = {fid}) OR "
           f"(\"to_table\" = '{_quoted(table_name)}' AND \"to_fid\" = {fid}))")
    return [(f["association_type"], f["from_table"], f["from_fid"], f["to_table"], f["to_fid"])
           for f in _rows_where(associations_layer, expr)]


def _other_end(rows, table_name, fid, this_side, other_side):
    """From rows where either end matches, the OTHER end - but only where
    THIS feature was on ``this_side`` (e.g. only where it was the container,
    for contents_of; only where it was the content, for containers_of)."""
    results = []
    for association_type, from_table, from_fid, to_table, to_fid in rows:
        if this_side == "from" and from_table == table_name and from_fid == fid:
            results.append((to_table, to_fid))
        elif this_side == "to" and to_table == table_name and to_fid == fid:
            results.append((from_table, from_fid))
    return results


def contents_of(associations_layer, table_name: str, fid: int):
    """``(table, fid)`` of every feature ``(table_name, fid)`` contains."""
    rows = associations_for(associations_layer, table_name, fid, CONTAINMENT)
    return _other_end(rows, table_name, fid, "from", "to")


def containers_of(associations_layer, table_name: str, fid: int):
    """``(table, fid)`` of every feature that contains ``(table_name, fid)``."""
    rows = associations_for(associations_layer, table_name, fid, CONTAINMENT)
    return _other_end(rows, table_name, fid, "to", "from")


def attachments_of(associations_layer, table_name: str, fid: int):
    """``(table, fid)`` of every feature attached to structure ``(table_name, fid)``."""
    rows = associations_for(associations_layer, table_name, fid, ATTACHMENT)
    return _other_end(rows, table_name, fid, "from", "to")


def attached_structures_of(associations_layer, table_name: str, fid: int):
    """``(table, fid)`` of every structure ``(table_name, fid)`` is attached to."""
    rows = associations_for(associations_layer, table_name, fid, ATTACHMENT)
    return _other_end(rows, table_name, fid, "to", "from")


def logical_connections_of(associations_layer, table_name: str, fid: int):
    """``(table, fid)`` of every feature explicitly (non-coincidentally)
    connected to ``(table_name, fid)`` - either end, connectivity is symmetric."""
    rows = associations_for(associations_layer, table_name, fid, CONNECTIVITY)
    return (_other_end(rows, table_name, fid, "from", "to")
           + _other_end(rows, table_name, fid, "to", "from"))


def connectivity_terminals_between(associations_layer, table_a: str, fid_a: int,
                                   table_b: str, fid_b: int):
    """``(from_table, from_fid, to_table, to_fid, from_terminal, to_terminal)``
    of the connectivity association between these two features (either
    order), or ``None`` if there isn't one. Used by the Tracing Framework
    to resolve flow direction from the terminals each side actually used."""
    expr = (f"\"association_type\" = '{CONNECTIVITY}' AND "
           f"((\"from_table\" = '{_quoted(table_a)}' AND \"from_fid\" = {fid_a} AND "
           f"\"to_table\" = '{_quoted(table_b)}' AND \"to_fid\" = {fid_b}) OR "
           f"(\"from_table\" = '{_quoted(table_b)}' AND \"from_fid\" = {fid_b} AND "
           f"\"to_table\" = '{_quoted(table_a)}' AND \"to_fid\" = {fid_a}))")
    for feature in _rows_where(associations_layer, expr):
        return (feature["from_table"], feature["from_fid"], feature["to_table"], feature["to_fid"],
               feature["from_terminal"], feature["to_terminal"])
    return None


def containment_tree(associations_layer, table_name: str, fid: int, _seen=None):
    """``{"table": ..., "fid": ..., "content": [...]}``, recursively, for
    everything ``(table_name, fid)`` contains, directly or through another
    container. ``_seen`` guards against a containment cycle looping forever."""
    seen = _seen if _seen is not None else set()
    node = {"table": table_name, "fid": fid, "content": []}
    if (table_name, fid) in seen:
        return node  # cycle: stop here instead of recursing forever
    seen.add((table_name, fid))
    for child_table, child_fid in contents_of(associations_layer, table_name, fid):
        node["content"].append(containment_tree(associations_layer, child_table, child_fid, seen))
    return node
