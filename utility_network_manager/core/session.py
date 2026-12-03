"""Finds a utility network's layers already loaded in the project, by name,
so the UI isn't limited to the exact layer objects the moment "Create New
Utility Network" built them - reopening a project with them already loaded
works the same way.

Assumes at most one utility network's layers are loaded in a project at
once: every loaded layer whose name matches the schema's own naming
(schema.py) is treated as part of it.
"""

from __future__ import annotations

from ..config.classification import DOMAIN_CLASSES, STRUCTURE_CLASSES
from .schema import (
    ASSET_GROUP_TABLE, ASSET_TYPE_TABLE, ASSOCIATIONS_TABLE, ATTRIBUTE_RULE_TABLE,
    NETWORK_RULE_TABLE, NONSPATIAL_CLASSES, SUBNETWORK_TABLE, TEMPLATE_TABLE, TERMINAL_CONFIG_TABLE,
    TIER_TABLE,
)

SYSTEM_TABLES = {ASSET_GROUP_TABLE, ASSET_TYPE_TABLE, ASSOCIATIONS_TABLE, TERMINAL_CONFIG_TABLE,
                NETWORK_RULE_TABLE, ATTRIBUTE_RULE_TABLE, TIER_TABLE, SUBNETWORK_TABLE, TEMPLATE_TABLE}
STRUCTURE_NAMES = set(STRUCTURE_CLASSES) | set(NONSPATIAL_CLASSES)
CLASS_SUFFIXES = tuple(DOMAIN_CLASSES)


def is_network_layer_name(name: str) -> bool:
    if name in SYSTEM_TABLES or name in STRUCTURE_NAMES:
        return True
    return any(name == suffix or name.endswith(f"_{suffix}") for suffix in CLASS_SUFFIXES)


def discover_network_layers(project) -> dict:
    """``{layer_name: QgsVectorLayer}`` for every layer in ``project``
    (a :class:`QgsProject`) that looks like part of a utility network."""
    return {layer.name(): layer for layer in project.mapLayers().values()
           if is_network_layer_name(layer.name())}


def prepare_network(layers_by_table: dict):
    """Wire classification dropdowns and attribute rules onto layers that
    were just created or just opened. The widget setup is stored on the
    project, not in the GeoPackage or database."""
    from .rules import apply_attribute_rules, load_rule_set
    from .schema import configure_all_widgets
    configure_all_widgets(layers_by_table)
    groups = layers_by_table.get(ASSET_GROUP_TABLE)
    types = layers_by_table.get(ASSET_TYPE_TABLE)
    rules = layers_by_table.get(NETWORK_RULE_TABLE)
    attributes = layers_by_table.get(ATTRIBUTE_RULE_TABLE)
    if groups is None or types is None or rules is None or attributes is None:
        return
    rule_set = load_rule_set(rules, attributes)
    for name, layer in layers_by_table.items():
        apply_attribute_rules(layer, name, rule_set, groups, types)


def spatial_layers(layers_by_table: dict) -> dict:
    """``layers_by_table`` with the non-spatial system/object tables left
    out - the subset :mod:`.topology` and the Associations map tool want."""
    skip = SYSTEM_TABLES | set(NONSPATIAL_CLASSES)
    from qgis.core import QgsWkbTypes
    return {name: layer for name, layer in layers_by_table.items()
           if name not in skip and layer.geometryType() != QgsWkbTypes.GeometryType.PolygonGeometry}


def conducting_layers(layers_by_table: dict, domain_network: str) -> dict:
    """Layers of one domain that carry flow: Device, Line, Junction, Assembly.

    Structure and every other domain are left out, and so is SubnetLine.
    A trace that included them would walk from an electric device into a
    telecom line snapped to the same pole."""
    from .terminals import domain_and_class_of_table
    keep = {"Device", "Line", "Junction", "Assembly"}
    found = {}
    for name, layer in layers_by_table.items():
        parsed = domain_and_class_of_table(name)
        if parsed is None:
            continue
        domain, network_class = parsed
        if domain == domain_network and network_class in keep:
            found[name] = layer
    return found


def traceable_layers(layers_by_table: dict) -> dict:
    """``spatial_layers()`` with every ``*_SubnetLine`` layer left out too -
    it's a computed summary of a subnetwork's own trace (see
    ``core/subnetworks.py``), not a real network element, so tracing
    through its aggregate geometry would be circular."""
    return {name: layer for name, layer in spatial_layers(layers_by_table).items()
           if not name.endswith("_SubnetLine")}
