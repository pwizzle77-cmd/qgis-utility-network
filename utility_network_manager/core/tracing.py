"""The Advanced Tracing Framework: trace types (connected, isolation,
upstream, downstream, shortest path), barriers, category/expression
filters, and function summaries over a trace's result - section 7 of the
plugin's spec.

Reuses :mod:`.topology`'s connectivity graph and :mod:`.associations`'s
connectivity rows rather than building a second one - the same primitive
``core/subnetworks.py`` already reuses for its one fixed trace. Not stored:
unlike a Subnetwork, a trace is a one-off question, run and read on demand.
"""

from __future__ import annotations

from collections import deque

from .associations import CONNECTIVITY, connectivity_terminals_between, logical_connections_of
from .topology import build_coincidence_graph, connection_points, features_at

CONNECTED = "connected"
# Kept so an older caller can still pass it. It runs the connected search.
# The dialog and the processing tool do not offer it.
ISOLATION = "isolation"
UPSTREAM = "upstream"
DOWNSTREAM = "downstream"
SHORTEST_PATH = "shortest_path"
TRACE_TYPES = (CONNECTED, ISOLATION, UPSTREAM, DOWNSTREAM, SHORTEST_PATH)

FUNCTIONS = ("count", "sum", "min", "max", "avg")
# What Run A Trace and the processing tool offer. Isolation is not one of them.
OFFERED_TRACE_TYPES = (CONNECTED, UPSTREAM, DOWNSTREAM, SHORTEST_PATH)


class TraceError(Exception):
    """A trace could not be run as configured."""


class TraceConfig:
    """``trace_type`` is one of :data:`TRACE_TYPES`. ``barriers`` (an
    iterable of ``(table, fid)``) are included in the result but never
    traced past - the "feature barrier" of the spec. ``filter_tables``
    (a category filter: only these tables take part at all) and
    ``filter_expression`` (a QGIS expression; a candidate feature failing
    it is skipped - excluded and not traced through) are both optional."""

    def __init__(self, trace_type: str = CONNECTED, barriers=None,
                filter_tables=None, filter_expression: str | None = None):
        if trace_type not in TRACE_TYPES:
            raise TraceError(f"{trace_type!r} is not one of {', '.join(TRACE_TYPES)}")
        self.trace_type = trace_type
        self.barriers = set(barriers or ())
        self.filter_tables = set(filter_tables) if filter_tables is not None else None
        self.filter_expression = filter_expression


class TraceResult:
    def __init__(self, features, barriers_hit, path=None):
        self.features = features
        self.barriers_hit = barriers_hit
        self.path = path  # ordered [(table, fid), ...], shortest-path trace only


def _passes_filter(table_name: str, fid: int, layer, config: TraceConfig) -> bool:
    if config.filter_tables is not None and table_name not in config.filter_tables:
        return False
    if config.filter_expression:
        from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils
        expr = QgsExpression(config.filter_expression)
        if expr.hasParserError():
            raise TraceError(f"filter expression error: {expr.parserErrorString()}")
        ctx = QgsExpressionContext()
        ctx.appendScope(QgsExpressionContextUtils.layerScope(layer))
        ctx.setFeature(layer.getFeature(fid))
        result = expr.evaluate(ctx)
        if expr.hasEvalError():
            raise TraceError(f"filter expression error: {expr.evalErrorString()}")
        return bool(result)
    return True


def _conducts(layer, fid) -> bool:
    """False when this feature's ``enabled`` field is explicitly false.
    An empty value stays traceable: new features leave the field unset."""
    feature = layer.getFeature(fid)
    if not feature.isValid():
        return False
    index = feature.fields().indexFromName("enabled")
    if index < 0:
        return True
    value = feature[index]
    if value is None:
        return True
    return bool(value)


def _edge_direction(associations_layer, layers_by_table: dict, asset_type_table, terminal_config_table,
                    table_x: str, fid_x: int, table_y: str, fid_y: int):
    """``"downstream"``/``"upstream"`` if going from X to Y is known (from
    the terminals the connecting association actually used) to move that
    way, or ``None`` if undetermined - a coincident connection, no terminal
    recorded on the association, or neither/both side(s) marked upstream.
    An undetermined connection is always passable, same limitation already
    documented for Terminal Configurations before this phase."""
    if asset_type_table is None or terminal_config_table is None:
        return None
    row = connectivity_terminals_between(associations_layer, table_x, fid_x, table_y, fid_y)
    if row is None:
        return None
    from_table, from_fid, to_table, to_fid, from_terminal, to_terminal = row
    if from_terminal is None or to_terminal is None:
        return None
    from .terminals import terminal_configuration_for_feature
    from_config = terminal_configuration_for_feature(
        layers_by_table[from_table], asset_type_table, terminal_config_table, from_table, from_fid)
    to_config = terminal_configuration_for_feature(
        layers_by_table[to_table], asset_type_table, terminal_config_table, to_table, to_fid)
    from_terminal_obj = from_config.terminal(from_terminal) if from_config else None
    to_terminal_obj = to_config.terminal(to_terminal) if to_config else None
    if from_terminal_obj is None or to_terminal_obj is None:
        return None
    if from_terminal_obj.is_upstream and not to_terminal_obj.is_upstream:
        downstream_from_to = True
    elif to_terminal_obj.is_upstream and not from_terminal_obj.is_upstream:
        downstream_from_to = False
    else:
        return None
    going_forward = (from_table, from_fid) == (table_x, fid_x)
    if going_forward == downstream_from_to:
        return "downstream"
    return "upstream"


def _neighbors_of(graph, layers_by_table, associations_layer, table_name, fid, tolerance, barriers):
    """Coincident and explicit neighbors of ``(table_name, fid)``, same as
    ``topology.connected_features`` - except where a barrier feature sits
    on the very point two *other* features merely touch (e.g. a valve
    between two pipe segments): there, nothing passes through to the far
    side except the barrier itself, so the trace actually stops at it
    instead of hopping straight across via their shared vertex."""
    from qgis.core import QgsWkbTypes
    here = (table_name, fid)
    layer = layers_by_table[table_name]
    geometry = layer.getFeature(fid).geometry()
    point_kind = QgsWkbTypes.GeometryType.PointGeometry
    neighbors = set()
    for point in connection_points(geometry):
        others = features_at(graph, point, tolerance, ignore=here)
        # A device sitting on this vertex is part of the path. Step to it,
        # and let it step onward. Lines with no device still hop to each other.
        points = {other for other in others
                 if layers_by_table[other[0]].geometryType() == point_kind}
        if points:
            others = points
        blockers = others & barriers
        if blockers and here not in barriers:
            neighbors |= blockers
        else:
            neighbors |= others
    neighbors |= set(logical_connections_of(associations_layer, table_name, fid))
    return neighbors


def run_trace(layers_by_table: dict, associations_layer, starting_points, config: TraceConfig,
             tolerance: float = 0.0, asset_type_table=None, terminal_config_table=None) -> TraceResult:
    """Trace from ``starting_points`` (an iterable of ``(table, fid)``)
    through ``layers_by_table`` (pass ``session.traceable_layers()``'s
    result, not the whole schema). ``asset_type_table``/
    ``terminal_config_table`` are only needed for an upstream/downstream
    trace, to resolve which side of a connection is upstream."""
    starting_points = list(starting_points)
    if config.trace_type == SHORTEST_PATH:
        if len(starting_points) != 2:
            raise TraceError("a shortest path trace needs exactly two starting points")
        return _shortest_path(layers_by_table, associations_layer, starting_points, config, tolerance)

    graph = build_coincidence_graph(layers_by_table, tolerance)
    directional = config.trace_type in (UPSTREAM, DOWNSTREAM)
    wanted_direction = config.trace_type if directional else None

    seen = set(starting_points)
    barriers_hit = set()
    frontier = deque(starting_points)
    while frontier:
        table_name, fid = frontier.popleft()
        if (table_name, fid) in config.barriers:
            barriers_hit.add((table_name, fid))
            continue  # included, but not traced past
        if table_name not in layers_by_table:
            continue
        for other_table, other_fid in _neighbors_of(
                graph, layers_by_table, associations_layer, table_name, fid, tolerance, config.barriers):
            if (other_table, other_fid) in seen or other_table not in layers_by_table:
                continue
            other_layer = layers_by_table[other_table]
            if not _conducts(other_layer, other_fid):
                continue
            if not _passes_filter(other_table, other_fid, other_layer, config):
                continue
            if directional:
                direction = _edge_direction(
                    associations_layer, layers_by_table, asset_type_table, terminal_config_table,
                    table_name, fid, other_table, other_fid)
                if direction is not None and direction != wanted_direction:
                    continue
            seen.add((other_table, other_fid))
            frontier.append((other_table, other_fid))
    return TraceResult(seen, barriers_hit)


def _shortest_path(layers_by_table, associations_layer, starting_points, config, tolerance):
    start, end = starting_points
    graph = build_coincidence_graph(layers_by_table, tolerance)
    came_from = {start: None}
    barriers_hit = set()
    frontier = deque([start])
    while frontier:
        table_name, fid = frontier.popleft()
        if (table_name, fid) == end:
            break
        if (table_name, fid) in config.barriers and (table_name, fid) != start:
            barriers_hit.add((table_name, fid))
            continue
        if table_name not in layers_by_table:
            continue
        for other in _neighbors_of(graph, layers_by_table, associations_layer, table_name, fid, tolerance,
                                   config.barriers):
            if other in came_from:
                continue
            other_table, other_fid = other
            if other_table not in layers_by_table:
                continue
            other_layer = layers_by_table[other_table]
            if not _conducts(other_layer, other_fid):
                continue
            if not _passes_filter(other_table, other_fid, other_layer, config):
                continue
            came_from[other] = (table_name, fid)
            frontier.append(other)
    if end not in came_from:
        return TraceResult(set(), barriers_hit, path=None)
    path = []
    node = end
    while node is not None:
        path.append(node)
        node = came_from[node]
    path.reverse()
    return TraceResult(set(path), barriers_hit, path=path)


def summarize(layers_by_table: dict, features, table_name: str, field_name: str, function: str):
    """A function summary (count/sum/min/max/avg) of ``field_name`` on
    ``table_name``, over the ``(table, fid)`` pairs in ``features`` (a
    :class:`TraceResult`'s ``.features``, or any such set) that belong to
    it. ``None`` if no feature of that table has a value, except for
    "count" which is always a number (possibly 0)."""
    if function not in FUNCTIONS:
        raise TraceError(f"{function!r} is not one of {', '.join(FUNCTIONS)}")
    layer = layers_by_table[table_name]
    values = []
    count = 0
    for t, fid in features:
        if t != table_name:
            continue
        count += 1
        feature = layer.getFeature(fid)
        if feature.isValid() and feature[field_name] is not None:
            values.append(float(feature[field_name]))
    if function == "count":
        return count
    if not values:
        return None
    if function == "sum":
        return sum(values)
    if function == "min":
        return min(values)
    if function == "max":
        return max(values)
    return sum(values) / len(values)
