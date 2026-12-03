"""Creates a utility network's tables: one Device, Line, Junction, Assembly
and SubnetLine layer per domain network; one shared set of Structure Line,
Structure Junction and Structure Boundary layers; the non-spatial
JunctionObject and EdgeObject tables; and the classification table every
Asset Group / Asset Type dropdown is filtered against.

Backend-agnostic: the same field set and the same
``QgsVectorLayerExporter`` call create the tables whether ``target`` is a
:class:`~.backend.GeoPackageTarget` or a PostGIS/SQL Server
:class:`~.backend.DatabaseTarget` - only the destination URI differs
(``backend.table_uri``).
"""

from __future__ import annotations

from ..config.classification import ClassificationSet
from .backend import table_uri

ASSET_GROUP_TABLE = "AssetGroups"
ASSET_TYPE_TABLE = "AssetTypes"
ASSOCIATIONS_TABLE = "Associations"
TERMINAL_CONFIG_TABLE = "TerminalConfigurations"
NETWORK_RULE_TABLE = "NetworkRules"
ATTRIBUTE_RULE_TABLE = "AttributeRules"
TIER_TABLE = "Tiers"
SUBNETWORK_TABLE = "Subnetworks"
TEMPLATE_TABLE = "FeatureTemplates"
NONSPATIAL_CLASSES = {"JunctionObject": None, "EdgeObject": None}

# Explicit (non-geometric) associations only: a "connectivity" row is for two
# features connected without sharing a vertex ("logical"/non-coincident
# connectivity) - coincident connectivity needs no row, the topology engine
# finds it from the geometry itself. "containment": from = container, to =
# content. "attachment": from = structure, to = the feature attached to it.
# ``from_terminal``/``to_terminal`` are only meaningful on a "connectivity"
# row, and only when both features' asset types have a terminal
# configuration (config/terminals.py) - null otherwise.
ASSOCIATION_TYPES = ("connectivity", "containment", "attachment")
ASSOCIATION_FIELDS = ("association_type", "from_table", "from_fid", "to_table", "to_fid",
                     "from_terminal", "to_terminal")

GROUP_TABLE_FIELDS = ("domain_network", "network_class", "asset_group_code", "asset_group")
# terminal_config_id is nullable and not part of classification.type_rows():
# every asset type starts with none, and an admin assigns one by editing the
# AssetTypes table's own row, the same way the rest of the taxonomy is edited.
TYPE_TABLE_FIELDS = ("domain_network", "network_class", "asset_group_code",
                     "asset_type_code", "asset_type", "description", "terminal_config_id")
TERMINAL_CONFIG_FIELDS = ("config_id", "name", "terminals_json", "paths_json")
NETWORK_RULE_FIELDS = ("rule_id", "rule_type", "from_domain", "from_class",
                       "from_asset_group", "from_asset_type", "to_domain", "to_class",
                       "to_asset_group", "to_asset_type", "enabled", "description")
ATTRIBUTE_RULE_FIELDS = ("rule_id", "kind", "domain", "network_class", "asset_group",
                         "asset_type", "field_name", "expression", "enabled", "description")
TIER_FIELDS = ("tier_id", "domain_network", "name", "rank")
SUBNETWORK_FIELDS = ("subnetwork_id", "tier_id", "name", "status", "controllers_json",
                     "barriers_json", "feature_count", "line_length")
# defaults_json holds {field_name: value} for whatever extra attributes the
# template sets beyond its asset group/type; table_name names the network
# class it applies to, same spelling as that layer's own table name.
TEMPLATE_FIELDS = ("template_id", "name", "table_name", "asset_group_code", "asset_type_code",
                   "defaults_json")

GEOMETRY_QGIS_TYPE = {"point": "Point", "line": "LineString", "polygon": "Polygon", None: "None"}


def _common_fields():
    """Fields on every network class, spatial or not - names match ArcGIS
    Utility Network's own field names, so data moves between the two."""
    from qgis.core import QgsField
    from qgis.PyQt.QtCore import QMetaType
    return [
        QgsField("assetgroup", QMetaType.Type.Int),
        QgsField("assettype", QMetaType.Type.Int),
        QgsField("lifecyclestatus", QMetaType.Type.QString, len=32),
        QgsField("enabled", QMetaType.Type.Bool),
    ]


def _extra_fields(class_name: str):
    from qgis.core import QgsField
    from qgis.PyQt.QtCore import QMetaType
    if class_name == "SubnetLine":
        return [QgsField("subnetworkname", QMetaType.Type.QString, len=120)]
    return []


def _template_layer(name: str, geometry_type: str | None, crs, extra_fields=()):
    from qgis.core import QgsVectorLayer
    geom = GEOMETRY_QGIS_TYPE[geometry_type]
    uri = f"{geom}?crs={crs.authid()}" if geom != "None" else "None"
    layer = QgsVectorLayer(uri, name, "memory")
    provider = layer.dataProvider()
    provider.addAttributes(list(_common_fields()) + list(extra_fields))
    layer.updateFields()
    return layer


def create_layer(target, table_name: str, geometry_type: str | None, crs,
                 first_layer: bool, extra_fields=()):
    """Create one table on ``target``; returns the loaded :class:`QgsVectorLayer`."""
    from qgis.core import Qgis, QgsVectorLayer, QgsVectorLayerExporter
    template = _template_layer(table_name, geometry_type, crs, extra_fields)
    uri, options = table_uri(target, table_name, first_layer, spatial=geometry_type is not None)
    result, message = QgsVectorLayerExporter.exportLayer(
        template, uri, target.provider_key(), crs, options=options)
    if result != Qgis.VectorExportResult.NoError:
        raise RuntimeError(f"{table_name}: {message}")
    final_uri = uri if geometry_type is None or target.provider_key() != "ogr" else f"{uri}|layername={table_name}"
    layer = QgsVectorLayer(final_uri, table_name, target.provider_key())
    if not layer.isValid():
        raise RuntimeError(f"{table_name}: created but could not be reopened at {final_uri!r}")
    return layer


# Every field any system (non-spatial) table uses, however many tables share
# the name: one place to say what type and length each one is.
SYSTEM_FIELD_LENGTHS = {
    "domain_network": 64, "network_class": 64, "asset_group": 120, "asset_type": 120,
    "description": 255, "association_type": 32, "from_table": 64, "to_table": 64,
    "name": 120, "terminals_json": 0, "paths_json": 0,
    "rule_type": 32, "from_domain": 64, "from_class": 64, "from_asset_group": 120,
    "from_asset_type": 120, "to_domain": 64, "to_class": 64, "to_asset_group": 120,
    "to_asset_type": 120, "kind": 16, "domain": 64,
    "field_name": 64, "expression": 0, "controllers_json": 0, "barriers_json": 0, "status": 16,
    "table_name": 64, "defaults_json": 0,
}
# These stay boolean/double, not the Int default every other non-text field gets.
SYSTEM_BOOL_FIELDS = {"enabled"}
SYSTEM_DOUBLE_FIELDS = {"line_length"}


def _lookup_fields(field_names):
    from qgis.core import QgsField
    from qgis.PyQt.QtCore import QMetaType
    fields = []
    for name in field_names:
        if name in SYSTEM_BOOL_FIELDS:
            fields.append(QgsField(name, QMetaType.Type.Bool))
        elif name in SYSTEM_DOUBLE_FIELDS:
            fields.append(QgsField(name, QMetaType.Type.Double))
        elif name in SYSTEM_FIELD_LENGTHS:
            fields.append(QgsField(name, QMetaType.Type.QString, len=SYSTEM_FIELD_LENGTHS[name]))
        else:
            fields.append(QgsField(name, QMetaType.Type.Int))
    return fields


# System tables an older network may not have. Each can be created empty
# beside the tables that are already there.
LOOKUP_TABLES = (
    (ASSET_GROUP_TABLE, GROUP_TABLE_FIELDS),
    (ASSET_TYPE_TABLE, TYPE_TABLE_FIELDS),
    (TERMINAL_CONFIG_TABLE, TERMINAL_CONFIG_FIELDS),
    (ASSOCIATIONS_TABLE, ASSOCIATION_FIELDS),
    (NETWORK_RULE_TABLE, NETWORK_RULE_FIELDS),
    (ATTRIBUTE_RULE_TABLE, ATTRIBUTE_RULE_FIELDS),
    (TIER_TABLE, TIER_FIELDS),
    (SUBNETWORK_TABLE, SUBNETWORK_FIELDS),
    (TEMPLATE_TABLE, TEMPLATE_FIELDS),
)


def target_from_layer(layer):
    """The GeoPackage or database a loaded network layer was read from,
    so a missing system table can be created in the same place."""
    from .backend import DatabaseTarget, GeoPackageTarget, POSTGIS, SQL_SERVER
    provider = layer.providerType()
    source = layer.source()
    if provider == "ogr":
        return GeoPackageTarget(source.split("|", 1)[0])
    if provider not in ("postgres", "mssql"):
        raise RuntimeError(f"Cannot add a system table on a {provider} layer.")
    from qgis.core import QgsDataSourceUri
    uri = QgsDataSourceUri(source)
    kind = POSTGIS if provider == "postgres" else SQL_SERVER
    return DatabaseTarget(
        kind=kind, host=uri.host() or "", database=uri.database() or "",
        schema=uri.schema() or ("public" if kind == POSTGIS else "dbo"),
        port=uri.port() or None, user=uri.username() or "", password=uri.password() or "",
        service=uri.service() or None, authcfg=uri.authConfigId() or "")


def ensure_lookup_tables(layers_by_table: dict) -> dict:
    """Create any system table ``layers_by_table`` does not already have,
    in the same GeoPackage or database, and add it to the project next to
    the other network layers. An older network has no FeatureTemplates
    table; opening one used to crash the templates dialog."""
    missing = [(name, fields) for name, fields in LOOKUP_TABLES if name not in layers_by_table]
    if not missing or not layers_by_table:
        return layers_by_table
    sample = layers_by_table.get(ASSOCIATIONS_TABLE) or next(iter(layers_by_table.values()))
    target = target_from_layer(sample)
    from qgis.core import QgsProject
    project = QgsProject.instance()
    parent = _legend_group(project, sample)
    for name, fields in missing:
        layer = _create_or_open_lookup(target, name, fields)
        layers_by_table[name] = layer
        project.addMapLayer(layer, False)
        (parent or project.layerTreeRoot()).addLayer(layer)
    return layers_by_table


def _legend_group(project, layer):
    node = project.layerTreeRoot().findLayer(layer.id())
    if node is None:
        return None
    parent = node.parent()
    if parent is None or parent == project.layerTreeRoot():
        return None
    return parent


def _create_or_open_lookup(target, table_name, field_names):
    try:
        return create_lookup_table(target, table_name, field_names, first_layer=False)
    except RuntimeError:
        opened = _open_lookup(target, table_name)
        if opened is None:
            raise
        return opened


def _open_lookup(target, table_name):
    from qgis.core import QgsVectorLayer
    uri, _options = table_uri(target, table_name, False, spatial=False)
    final_uri = uri if target.provider_key() != "ogr" else f"{uri}|layername={table_name}"
    layer = QgsVectorLayer(final_uri, table_name, target.provider_key())
    return layer if layer.isValid() else None


def create_lookup_table(target, table_name: str, field_names, first_layer: bool):
    """A non-spatial table of plain (name, value) rows: the Asset Group and
    Asset Type lookup tables every dropdown is filtered against."""
    from qgis.core import (
        Qgis, QgsCoordinateReferenceSystem, QgsVectorLayer, QgsVectorLayerExporter,
    )
    layer = QgsVectorLayer("None", table_name, "memory")
    layer.dataProvider().addAttributes(_lookup_fields(field_names))
    layer.updateFields()
    uri, options = table_uri(target, table_name, first_layer, spatial=False)
    result, message = QgsVectorLayerExporter.exportLayer(
        layer, uri, target.provider_key(), QgsCoordinateReferenceSystem(), options=options)
    if result != Qgis.VectorExportResult.NoError:
        raise RuntimeError(f"{table_name}: {message}")
    final_uri = uri if target.provider_key() != "ogr" else f"{uri}|layername={table_name}"
    final = QgsVectorLayer(final_uri, table_name, target.provider_key())
    if not final.isValid():
        raise RuntimeError(f"{table_name}: created but could not be reopened")
    return final


def fill_lookup_table(layer, field_names, rows):
    """Write ``rows`` (each matching ``field_names`` in order) into ``layer``.

    Sets attributes by field name, not by position: the table may have a
    leading ``fid``/primary-key field the row data doesn't include, and its
    position varies by provider."""
    from qgis.core import QgsFeature
    provider = layer.dataProvider()
    features = []
    for row in rows:
        feature = QgsFeature(layer.fields())
        for field_name, value in zip(field_names, row):
            feature.setAttribute(field_name, value)
        features.append(feature)
    if not features:
        return
    ok, _added = provider.addFeatures(features)
    if not ok:
        raise RuntimeError(
            f"{layer.name()}: could not write its rows: {provider.error().message()}")


def configure_classification_widgets(layer, group_table, type_table, domain_name, class_name):
    """Wire ``layer``'s assetgroup/assettype fields as cascading dropdowns:
    Asset Group lists every group of this (domain, class); Asset Type lists
    only the asset types of whichever group is currently chosen."""
    from qgis.core import QgsEditorWidgetSetup

    def quoted(text):
        return text.replace("'", "''")

    where = f"\"domain_network\" = '{quoted(domain_name)}' AND \"network_class\" = '{quoted(class_name)}'"
    group_setup = QgsEditorWidgetSetup("ValueRelation", {
        "Layer": group_table.id(), "Key": "asset_group_code", "Value": "asset_group",
        "FilterExpression": where, "OrderByValue": True, "AllowNull": True,
    })
    type_setup = QgsEditorWidgetSetup("ValueRelation", {
        "Layer": type_table.id(), "Key": "asset_type_code", "Value": "asset_type",
        "FilterExpression": f"{where} AND \"asset_group_code\" = current_value('assetgroup')",
        "OrderByValue": True, "AllowNull": True,
    })
    layer.setEditorWidgetSetup(layer.fields().indexFromName("assetgroup"), group_setup)
    layer.setEditorWidgetSetup(layer.fields().indexFromName("assettype"), type_setup)


def configure_terminal_config_widget(type_table, terminal_config_table):
    """Wire the AssetTypes table's own ``terminal_config_id`` field as a
    dropdown of every defined terminal configuration, so an admin picks one
    for an asset type the same way they edit the rest of the taxonomy."""
    from qgis.core import QgsEditorWidgetSetup
    setup = QgsEditorWidgetSetup("ValueRelation", {
        "Layer": terminal_config_table.id(), "Key": "config_id", "Value": "name",
        "OrderByValue": True, "AllowNull": True,
    })
    type_table.setEditorWidgetSetup(type_table.fields().indexFromName("terminal_config_id"), setup)


def configure_all_widgets(layers_by_table: dict):
    """Re-wires every spatial layer's assetgroup/assettype cascading
    dropdowns, and AssetTypes' terminal_config_id dropdown, against
    whichever AssetGroups/AssetTypes/TerminalConfigurations layer objects
    are in ``layers_by_table`` right now.

    A ``QgsEditorWidgetSetup`` of kind "ValueRelation" points at its
    target layer by that layer *object*'s own id, assigned when QGIS loads
    it - not by its GeoPackage table name. ``create_utility_network()``
    calls this once, for the layers it just created, but that wiring isn't
    saved with the GeoPackage, only with a project: open the same
    GeoPackage fresh in a new, unrelated project and every feature's
    assetgroup/assettype reverts to plain integer entry until this runs
    again against the newly-loaded layer objects."""
    from .terminals import domain_and_class_of_table

    group_table = layers_by_table.get(ASSET_GROUP_TABLE)
    type_table = layers_by_table.get(ASSET_TYPE_TABLE)
    if group_table is None or type_table is None:
        return
    for table_name, layer in layers_by_table.items():
        parsed = domain_and_class_of_table(table_name)
        if parsed is not None:
            configure_classification_widgets(layer, group_table, type_table, *parsed)
    terminal_config_table = layers_by_table.get(TERMINAL_CONFIG_TABLE)
    if terminal_config_table is not None:
        configure_terminal_config_widget(type_table, terminal_config_table)


def create_utility_network(target, classification: ClassificationSet, crs):
    """Create every table ``classification`` calls for on ``target``: the
    Asset Group / Asset Type lookup tables (filled with its rows), one
    Device/Line/Junction/Assembly/SubnetLine layer per domain network, the
    shared Structure Line/Junction/Boundary layers, and the non-spatial
    JunctionObject/EdgeObject tables - every layer's assetgroup/assettype
    fields wired as cascading dropdowns against the lookup tables.

    Returns ``{table_name: QgsVectorLayer}`` for everything created."""
    from ..config.classification import STRUCTURE_NETWORK

    layers = {}
    first = True

    def made(layer):
        nonlocal first
        layers[layer.name()] = layer
        first = False

    group_table = create_lookup_table(target, ASSET_GROUP_TABLE, GROUP_TABLE_FIELDS, first)
    made(group_table)
    fill_lookup_table(group_table, GROUP_TABLE_FIELDS, classification.group_rows())

    type_table = create_lookup_table(target, ASSET_TYPE_TABLE, TYPE_TABLE_FIELDS, first)
    made(type_table)
    fill_lookup_table(type_table, TYPE_TABLE_FIELDS, classification.type_rows())

    made(create_lookup_table(target, TERMINAL_CONFIG_TABLE, TERMINAL_CONFIG_FIELDS, first))

    made(create_lookup_table(target, ASSOCIATIONS_TABLE, ASSOCIATION_FIELDS, first))
    made(create_lookup_table(target, NETWORK_RULE_TABLE, NETWORK_RULE_FIELDS, first))
    made(create_lookup_table(target, ATTRIBUTE_RULE_TABLE, ATTRIBUTE_RULE_FIELDS, first))
    from ..config.rules import starter_rules
    from .rules import save_attribute_rule, save_network_rule
    seeded = starter_rules(classification)
    for rule in seeded.network_rules.values():
        save_network_rule(layers[NETWORK_RULE_TABLE], rule)
    for rule in seeded.attribute_rules.values():
        save_attribute_rule(layers[ATTRIBUTE_RULE_TABLE], rule)
    made(create_lookup_table(target, TIER_TABLE, TIER_FIELDS, first))
    made(create_lookup_table(target, SUBNETWORK_TABLE, SUBNETWORK_FIELDS, first))
    made(create_lookup_table(target, TEMPLATE_TABLE, TEMPLATE_FIELDS, first))

    for domain_name, domain in classification.domains.items():
        prefix = "" if domain_name == STRUCTURE_NETWORK else f"{domain_name}_"
        for class_name, net_class in domain.classes.items():
            table_name = f"{prefix}{class_name}"
            made(create_layer(target, table_name, net_class.geometry_type, crs, first,
                             _extra_fields(class_name)))

    for class_name, geometry_type in NONSPATIAL_CLASSES.items():
        made(create_layer(target, class_name, geometry_type, crs, first))

    configure_all_widgets(layers)
    return layers
