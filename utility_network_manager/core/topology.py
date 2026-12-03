"""Network Topology Engine: a connectivity graph built from geometric
coincidence (shared vertices) plus explicit, non-coincident connectivity
associations; structural validation, optionally alongside Network Rule
validation (section 5's Rules Engine, see ``core/rules.py``); and
dirty-area tracking - section 4 of the plugin's spec.
"""

from __future__ import annotations

import math

from .associations import CONNECTIVITY, logical_connections_of


def connection_points(geometry):
    """The point(s) of ``geometry`` that can connect to another feature:
    the point itself for a point geometry; both endpoints of a line, not
    its interior vertices, which don't represent a connection; nothing for
    a polygon (a structural boundary doesn't connect to anything)."""
    from qgis.core import QgsWkbTypes
    if geometry is None or geometry.isEmpty():
        return []
    kind = geometry.type()
    if kind == QgsWkbTypes.GeometryType.PointGeometry:
        if geometry.isMultipart():
            return list(geometry.asMultiPoint())
        return [geometry.asPoint()]
    if kind == QgsWkbTypes.GeometryType.LineGeometry:
        parts = geometry.asMultiPolyline() if geometry.isMultipart() else [geometry.asPolyline()]
        points = []
        for part in parts:
            if part:
                points += [part[0], part[-1]]
        return points
    return []


def snap_key(point, tolerance: float):
    """Grid cell for ``point``. ``tolerance`` 0 keeps the exact coordinate.
    A positive tolerance uses ``floor(coord / tolerance)`` so a later lookup
    can check the neighboring cells. The cell is only a bucket: two vertices
    count as the same point when :func:`features_at` says the real distance
    is within ``tolerance``."""
    if tolerance <= 0:
        return (point.x(), point.y())
    return (math.floor(point.x() / tolerance), math.floor(point.y() / tolerance))


def _cells_near(point, tolerance: float):
    key = snap_key(point, tolerance)
    if tolerance <= 0:
        return (key,)
    cx, cy = key
    return ((cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))


def _within(ax, ay, bx, by, tolerance: float) -> bool:
    if tolerance <= 0:
        return ax == bx and ay == by
    dx = ax - bx
    dy = ay - by
    return dx * dx + dy * dy <= tolerance * tolerance


def build_coincidence_graph(layers_by_table: dict, tolerance: float = 0.0) -> dict:
    """``{cell: [(table, fid, x, y), ...]}`` for every network feature's
    connection point(s) in ``layers_by_table`` (``{table_name: QgsVectorLayer}``,
    spatial layers only - pass a subset, not the whole schema, to leave out
    the lookup/Associations tables and any layer that shouldn't take part,
    such as StructureBoundary)."""
    graph: dict = {}
    for table_name, layer in layers_by_table.items():
        for feature in layer.getFeatures():
            for point in connection_points(feature.geometry()):
                graph.setdefault(snap_key(point, tolerance), []).append(
                    (table_name, feature.id(), point.x(), point.y()))
    return graph


def features_at(graph: dict, point, tolerance: float = 0.0, ignore=None) -> set:
    """``(table, fid)`` of features with a stored connection point within
    ``tolerance`` of ``point``. ``ignore`` is one ``(table, fid)`` left out
    (the feature being queried)."""
    found = set()
    px, py = point.x(), point.y()
    for key in _cells_near(point, tolerance):
        for table_name, fid, x, y in graph.get(key, ()):
            if ignore == (table_name, fid):
                continue
            if _within(px, py, x, y, tolerance):
                found.add((table_name, fid))
    return found


def coincident_neighbors(graph: dict, layers_by_table: dict, table_name: str, fid: int,
                         tolerance: float = 0.0):
    """``(table, fid)`` of every feature sharing a connection point with
    ``(table_name, fid)``, from ``graph`` (see :func:`build_coincidence_graph`)."""
    layer = layers_by_table[table_name]
    geometry = layer.getFeature(fid).geometry()
    neighbors = set()
    for point in connection_points(geometry):
        neighbors |= features_at(graph, point, tolerance, ignore=(table_name, fid))
    return neighbors


def connected_features(graph: dict, layers_by_table: dict, associations_layer,
                       table_name: str, fid: int, tolerance: float = 0.0):
    """Every feature directly connected to ``(table_name, fid)``: by shared
    vertex, or by an explicit, non-coincident connectivity association."""
    neighbors = coincident_neighbors(graph, layers_by_table, table_name, fid, tolerance)
    neighbors.update(logical_connections_of(associations_layer, table_name, fid))
    return neighbors


def _structural_issues(table_name, fid, points, is_line, graph, associations_layer, tolerance):
    """Warnings for a point feature with no connection at all, or one
    warning per line endpoint that touches nothing. A line open at one end
    is included. Warnings, not errors: a feature flagged here may still be
    perfectly valid mid-edit (the next click might connect it)."""
    ignore = (table_name, fid)
    if not is_line:
        if logical_connections_of(associations_layer, table_name, fid):
            return []
        if any(features_at(graph, point, tolerance, ignore) for point in points):
            return []
        return [{"severity": "warning",
                "message": f"{table_name} #{fid} is not connected to anything",
                "table": table_name, "fid": fid}]
    issues = []
    for point in points:
        if features_at(graph, point, tolerance, ignore):
            continue
        issues.append({
            "severity": "warning",
            "message": (f"{table_name} #{fid} has an open end at "
                       f"({point.x():.3f}, {point.y():.3f})"),
            "table": table_name, "fid": fid,
        })
    return issues


def _rule_violations_for(layer, table_name, fid, layers_by_table, associations_layer, graph,
                         tolerance, rule_set, asset_group_table, asset_type_table, checked_pairs):
    """A connection (coincident or explicit) that no enabled Network Rule
    permits, as ``{"severity": "error", ...}`` dicts - an "error", not a
    warning, since unlike an unfinished edit it's already wrong. Each pair
    is checked once (``checked_pairs``, shared across the whole validation
    run), not once per side."""
    from .rules import feature_scope
    from_scope = feature_scope(layer, table_name, fid, asset_group_table, asset_type_table)
    if from_scope is None:
        return []
    issues = []
    for other_table, other_fid in connected_features(
            graph, layers_by_table, associations_layer, table_name, fid, tolerance):
        pair_key = frozenset({(table_name, fid), (other_table, other_fid)})
        if pair_key in checked_pairs:
            continue
        checked_pairs.add(pair_key)
        to_scope = feature_scope(layers_by_table[other_table], other_table, other_fid,
                                 asset_group_table, asset_type_table)
        if to_scope is None:
            continue
        if not rule_set.connection_is_allowed(CONNECTIVITY, *from_scope, *to_scope):
            issues.append({
                "severity": "error",
                "message": (f"{table_name} #{fid} is connected to {other_table} #{other_fid}, "
                           "which no network rule permits"),
                "table": table_name, "fid": fid,
            })
    return issues


def validate_topology(layers_by_table: dict, associations_layer, tolerance: float = 0.0,
                      rule_set=None, asset_group_table=None, asset_type_table=None):
    """Basic structural problems (see :func:`_structural_issues`), plus,
    when ``rule_set`` (and ``asset_group_table``/``asset_type_table``) are
    given, every actual connection checked against its enabled Network
    Rules of type "connectivity" (see :func:`_rule_violations_for`). With
    no rules of that type defined at all, nothing is restricted (see
    ``RuleSet.connection_is_allowed``), same as before this existed.
    Returns a list of ``{"severity", "message", "table", "fid"}`` dicts;
    empty means clean."""
    from qgis.core import QgsWkbTypes
    graph = build_coincidence_graph(layers_by_table, tolerance)
    check_rules = rule_set is not None and asset_group_table is not None and asset_type_table is not None
    issues = []
    checked_pairs = set()
    for table_name, layer in layers_by_table.items():
        is_line = layer.geometryType() == QgsWkbTypes.GeometryType.LineGeometry
        for feature in layer.getFeatures():
            points = connection_points(feature.geometry())
            if not points:
                continue
            fid = feature.id()
            issues.extend(_structural_issues(
                table_name, fid, points, is_line, graph, associations_layer, tolerance))
            if check_rules:
                issues += _rule_violations_for(
                    layer, table_name, fid, layers_by_table, associations_layer, graph, tolerance,
                    rule_set, asset_group_table, asset_type_table, checked_pairs)
    return issues


class DirtyAreaTracker:
    """Tracks which areas have been edited since the last topology build, by
    watching ``layers_by_table``'s edit signals - section 4's "dirty areas"."""

    def __init__(self, layers_by_table: dict):
        self._layers = dict(layers_by_table)
        self._extents = []
        self._connections = []
        for layer in self._layers.values():
            # committedFeaturesAdded carries the added features (with their
            # geometry) directly; featureAdded only carries a feature id, and
            # re-querying it via getFeature() right after a commit isn't
            # reliable on every provider - this avoids needing that requery.
            added = lambda _layer_id, features: self._on_features_added(features)
            changed = lambda _fid, geometry: self._add_extent(geometry.boundingBox())
            deleted = lambda fid, layer=layer: self._on_deleted(layer, fid)
            layer.committedFeaturesAdded.connect(added)
            layer.geometryChanged.connect(changed)
            layer.featureDeleted.connect(deleted)
            self._connections.append((layer.committedFeaturesAdded, added))
            self._connections.append((layer.geometryChanged, changed))
            self._connections.append((layer.featureDeleted, deleted))

    def stop(self):
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._connections = []

    def _add_extent(self, rect):
        # isNull(), not isEmpty(): a point's own bounding box has zero width
        # and height, which isEmpty() treats as empty too, wrongly excluding
        # every point feature. isNull() is the one that means "no rectangle
        # at all" (an uninitialized QgsRectangle).
        if rect is not None and not rect.isNull():
            self._extents.append(rect)

    def _on_features_added(self, features):
        for feature in features:
            if feature.hasGeometry():
                self._add_extent(feature.geometry().boundingBox())

    def _on_deleted(self, layer, fid):
        # The edit buffer has already dropped the feature. The provider still
        # has it until the user saves, which is where the old location lives.
        from qgis.core import QgsFeatureRequest
        feature = next(layer.dataProvider().getFeatures(QgsFeatureRequest().setFilterFid(fid)), None)
        if feature is not None and feature.hasGeometry():
            self._add_extent(feature.geometry().boundingBox())

    def dirty_extents(self):
        """Every bounding box touched since the tracker started, or was last cleared."""
        return list(self._extents)

    def clear(self):
        self._extents = []
