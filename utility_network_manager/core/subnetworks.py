"""Tiers, Subnetworks & Controllers' feature-facing half: persistence for
Tiers/Subnetworks (the pure model is ``config/tiers.py``), and updating a
subnetwork by tracing connectivity from its controller(s), optionally
bounded by its barrier(s), within its own domain network, writing the
traced extent and summary statistics to a SubnetLine feature - section 6
of the plugin's spec.

Built on the general Tracing Framework's Connected trace (``core/
tracing.py``, section 7) rather than its own - a subnetwork update used to
run its own fixed BFS before that existed; this is the one specific
question it asks of it ("everything connected to the controller(s),
bounded by any barriers"), not the framework itself.
"""

from __future__ import annotations

import json

from ..config.tiers import CLEAN, Controller, Subnetwork, Tier, TierSet
from . import tracing as T
from .table_rows import delete_row, upsert_row


def _scoped_layers(layers_by_table: dict, controllers) -> dict:
    """The conducting layers of each controller's own domain.

    A structure feature, or a feature whose table isn't a network class,
    does not pull the other domains in. An empty result means "this domain
    has no conducting layers", not "trace everything"."""
    from .session import conducting_layers
    from .terminals import domain_and_class_of_table
    scoped = {}
    named = False
    for controller in controllers:
        table = getattr(controller, "table", None)
        if table is None:
            table = controller[0]
        parsed = domain_and_class_of_table(table)
        if parsed is None:
            continue
        named = True
        scoped.update(conducting_layers(layers_by_table, parsed[0]))
    return scoped if named else layers_by_table


def trace_from_controllers(layers_by_table: dict, associations_layer, controllers, tolerance: float = 0.0):
    """Every feature reachable from ``controllers`` (an iterable of
    ``(table_name, fid)`` pairs) by connectivity, coincident or explicit -
    a thin wrapper around the Tracing Framework's Connected trace, kept
    for callers that only want a plain reachability set; ``update_subnetwork``
    calls ``tracing.run_trace`` directly so it can also pass barriers.
    The walk stays in the controllers' own domain."""
    layers = _scoped_layers(layers_by_table, controllers)
    result = T.run_trace(layers, associations_layer, controllers, T.TraceConfig(T.CONNECTED), tolerance)
    return result.features


def _write_subnet_line(subnet_line_layer, subnetwork_name: str, geometry):
    from qgis.core import QgsFeature, QgsFeatureRequest
    quoted = subnetwork_name.replace("'", "''")
    existing = next(subnet_line_layer.getFeatures(
        QgsFeatureRequest().setFilterExpression(f"\"subnetworkname\" = '{quoted}'")), None)
    provider = subnet_line_layer.dataProvider()
    if existing is not None:
        if geometry is not None:
            ok = provider.changeGeometryValues({existing.id(): geometry})
            if not ok:
                raise RuntimeError(f"could not update the SubnetLine feature for {subnetwork_name!r}: "
                                  f"{provider.error().message()}")
        return
    feature = QgsFeature(subnet_line_layer.fields())
    if geometry is not None:
        feature.setGeometry(geometry)
    feature.setAttribute("subnetworkname", subnetwork_name)
    feature.setAttribute("enabled", True)
    ok, _added = provider.addFeatures([feature])
    if not ok:
        raise RuntimeError(f"could not create the SubnetLine feature for {subnetwork_name!r}: "
                          f"{provider.error().message()}")


def update_subnetwork(subnetwork: Subnetwork, layers_by_table: dict,
                      associations_layer, subnet_line_layer=None, tolerance: float = 0.0):
    """Re-trace from ``subnetwork``'s controllers, recompute its feature
    count and line length, write its line extent to ``subnet_line_layer``
    (one feature per subnetwork, found or created by name - pass the
    tier's domain's own ``<Domain>_SubnetLine`` layer, or ``None`` to skip
    writing it), and mark it clean. Mutates and returns ``subnetwork``.

    ``layers_by_table`` is what gets traced - it should *not* include any
    ``*_SubnetLine`` layer (see ``session.traceable_layers()``), since that
    layer is this function's own output, not a real network element."""
    from qgis.core import QgsGeometry, QgsWkbTypes

    controllers = {(c.table, c.fid) for c in subnetwork.controllers}
    barriers = {(c.table, c.fid) for c in subnetwork.barriers}
    config = T.TraceConfig(T.CONNECTED, barriers=barriers)
    layers = _scoped_layers(layers_by_table, subnetwork.controllers)
    traced = T.run_trace(layers, associations_layer, controllers, config, tolerance).features

    geometries = []
    line_length = 0.0
    for table_name, fid in traced:
        layer = layers_by_table.get(table_name)
        if layer is None or layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            continue
        feature = layer.getFeature(fid)
        if not feature.isValid() or not feature.hasGeometry():
            continue
        geometry = feature.geometry()
        geometries.append(geometry)
        line_length += geometry.length()

    if subnet_line_layer is not None:
        merged = QgsGeometry.unaryUnion(geometries) if geometries else None
        _write_subnet_line(subnet_line_layer, subnetwork.name, merged)

    subnetwork.feature_count = len(traced)
    subnetwork.line_length = line_length
    subnetwork.status = CLEAN
    return subnetwork


# ------------------------------------------------------------- persistence
def load_tier_set(tier_table, subnetwork_table) -> TierSet:
    tiers = {int(f["tier_id"]): Tier(int(f["tier_id"]), f["domain_network"], f["name"], int(f["rank"]))
            for f in tier_table.getFeatures()}
    subnetworks = {}
    for f in subnetwork_table.getFeatures():
        controllers = [Controller.from_dict(c) for c in json.loads(f["controllers_json"] or "[]")]
        barriers = [Controller.from_dict(c) for c in json.loads(f["barriers_json"] or "[]")]
        subnetwork = Subnetwork(int(f["subnetwork_id"]), int(f["tier_id"]), f["name"], controllers,
                                barriers, f["status"], int(f["feature_count"]), float(f["line_length"]))
        subnetworks[subnetwork.id] = subnetwork
    return TierSet(tiers, subnetworks)


def save_tier(tier_table, tier: Tier):
    upsert_row(tier_table, "tier_id", tier.id, {
        "tier_id": tier.id, "domain_network": tier.domain_network,
        "name": tier.name, "rank": tier.rank,
    })


def save_subnetwork(subnetwork_table, subnetwork: Subnetwork):
    upsert_row(subnetwork_table, "subnetwork_id", subnetwork.id, {
        "subnetwork_id": subnetwork.id, "tier_id": subnetwork.tier_id, "name": subnetwork.name,
        "status": subnetwork.status,
        "controllers_json": json.dumps([c.to_dict() for c in subnetwork.controllers]),
        "barriers_json": json.dumps([c.to_dict() for c in subnetwork.barriers]),
        "feature_count": subnetwork.feature_count, "line_length": subnetwork.line_length,
    })


def delete_tier(tier_table, subnetwork_table, tier_id: int):
    delete_row(tier_table, "tier_id", tier_id)
    from qgis.core import QgsFeatureRequest
    ids = [f.id() for f in subnetwork_table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"tier_id" = {tier_id}'))]
    if ids:
        subnetwork_table.dataProvider().deleteFeatures(ids)


def delete_subnetwork(subnetwork_table, subnetwork_id: int):
    delete_row(subnetwork_table, "subnetwork_id", subnetwork_id)


def delete_subnet_line(subnet_line_layer, subnetwork_name: str):
    """Remove the drawn line for ``subnetwork_name``, if Update created one."""
    if subnet_line_layer is None:
        return
    from qgis.core import QgsFeatureRequest
    quoted = subnetwork_name.replace("'", "''")
    existing = next(subnet_line_layer.getFeatures(
        QgsFeatureRequest().setFilterExpression(f"\"subnetworkname\" = '{quoted}'")), None)
    if existing is None:
        return
    provider = subnet_line_layer.dataProvider()
    ok = provider.deleteFeatures([existing.id()])
    if not ok:
        raise RuntimeError(f"could not remove the SubnetLine feature for {subnetwork_name!r}: "
                          f"{provider.error().message()}")
