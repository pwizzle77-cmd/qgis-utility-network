"""Looks up a feature's Terminal Configuration, if its asset type has one -
the feature-facing half of section 3; the configuration data model itself
(terminals, valid paths, direction) is in ``config/terminals.py``.

A configuration belongs to an asset type, not a feature directly: every
feature of that asset type has the same terminals. Which terminal of each
feature a connectivity association actually joins is recorded on the
association itself (``from_terminal``/``to_terminal`` in schema.py's
Associations table) - this module is how that choice gets validated against
the feature's own asset type.
"""

from __future__ import annotations

from ..config.classification import DOMAIN_CLASSES, STRUCTURE_CLASSES, STRUCTURE_NETWORK
from ..config.terminals import TerminalConfiguration


def domain_and_class_of_table(table_name: str):
    """``(domain_network, network_class)`` for a network class's own table
    name (``"Electric_Device"`` -> ``("Electric", "Device")``,
    ``"StructureJunction"`` -> ``("Structure", "StructureJunction")``), or
    ``None`` if ``table_name`` isn't one (a lookup table, or
    JunctionObject/EdgeObject, which have no classification entry at all)."""
    if table_name in STRUCTURE_CLASSES:
        return STRUCTURE_NETWORK, table_name
    for suffix in DOMAIN_CLASSES:
        prefix = f"_{suffix}"
        if table_name != suffix and table_name.endswith(prefix):
            return table_name[: -len(prefix)], suffix
    return None


def table_name_for(domain_network: str, network_class: str) -> str:
    """The inverse of :func:`domain_and_class_of_table`:
    (``"Electric"``, ``"Device"``) -> ``"Electric_Device"``,
    (``"Structure"``, ``"StructureJunction"``) -> ``"StructureJunction"``."""
    return network_class if domain_network == STRUCTURE_NETWORK else f"{domain_network}_{network_class}"


def _quoted(text: str) -> str:
    return text.replace("'", "''")


def asset_type_row(asset_type_table, domain_network: str, network_class: str,
                   asset_group_code: int, asset_type_code: int):
    """The one AssetTypes row this names - asset type codes are only unique
    *within* their own asset group (``AssetGroup.next_type_code()`` starts
    every group at 1), so leaving ``asset_group_code`` out would match
    whichever other group's type happens to share that same number."""
    from qgis.core import QgsFeatureRequest
    expr = (f"\"domain_network\" = '{_quoted(domain_network)}' AND "
           f"\"network_class\" = '{_quoted(network_class)}' AND "
           f"\"asset_group_code\" = {asset_group_code} AND "
           f"\"asset_type_code\" = {asset_type_code}")
    for feature in asset_type_table.getFeatures(QgsFeatureRequest().setFilterExpression(expr)):
        return feature
    return None


def _config_from_row(feature) -> TerminalConfiguration:
    import json
    return TerminalConfiguration.from_dict({
        "id": feature["config_id"], "name": feature["name"],
        "terminals": json.loads(feature["terminals_json"] or "[]"),
        "paths": json.loads(feature["paths_json"] or "[]"),
    })


def terminal_configuration_for_asset_type(asset_type_table, terminal_config_table,
                                          domain_network: str, network_class: str,
                                          asset_group_code: int, asset_type_code: int,
                                          ) -> TerminalConfiguration | None:
    """The configuration assigned to this asset type, or ``None`` if it has
    none (every feature of it is then a single, unterminaled connection
    point, as before this phase)."""
    row = asset_type_row(asset_type_table, domain_network, network_class,
                         asset_group_code, asset_type_code)
    if row is None or row["terminal_config_id"] is None:
        return None
    from qgis.core import QgsFeatureRequest
    config_id = int(row["terminal_config_id"])
    for feature in terminal_config_table.getFeatures(
            QgsFeatureRequest().setFilterExpression(f'"config_id" = {config_id}')):
        return _config_from_row(feature)
    return None


def terminal_configuration_for_feature(layer, asset_type_table, terminal_config_table,
                                       table_name: str, fid: int) -> TerminalConfiguration | None:
    """The Terminal Configuration of the feature ``fid`` in ``layer`` (whose
    table is named ``table_name``), or ``None`` if it has none, its asset
    group or type isn't set, or ``table_name`` isn't a classified network class."""
    parsed = domain_and_class_of_table(table_name)
    if parsed is None:
        return None
    feature = layer.getFeature(fid)
    if not feature.isValid() or feature["assetgroup"] is None or feature["assettype"] is None:
        return None
    domain_network, network_class = parsed
    return terminal_configuration_for_asset_type(
        asset_type_table, terminal_config_table, domain_network, network_class,
        int(feature["assetgroup"]), int(feature["assettype"]))


# ------------------------------------------------------------ persistence
def load_terminal_configurations(terminal_config_table) -> dict:
    """Every saved configuration, as ``{config_id: TerminalConfiguration}``."""
    return {int(f["config_id"]): _config_from_row(f) for f in terminal_config_table.getFeatures()}


def save_terminal_configuration(terminal_config_table, config: TerminalConfiguration):
    """Write ``config`` to its row (by ``config_id``), replacing it if one
    already exists, inserting a new row otherwise."""
    import json
    from qgis.core import QgsFeature, QgsFeatureRequest
    provider = terminal_config_table.dataProvider()
    existing = next(terminal_config_table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"config_id" = {config.id}')), None)
    values = {
        "config_id": config.id, "name": config.name,
        "terminals_json": json.dumps([t.to_dict() for t in config.terminals]),
        "paths_json": json.dumps([p.to_dict() for p in config.paths]),
    }
    if existing is not None:
        fields = terminal_config_table.fields()
        ok = provider.changeAttributeValues(
            {existing.id(): {fields.indexFromName(k): v for k, v in values.items()}})
    else:
        feature = QgsFeature(terminal_config_table.fields())
        for key, value in values.items():
            feature.setAttribute(key, value)
        ok, _added = provider.addFeatures([feature])
    if not ok:
        raise RuntimeError(f"could not save terminal configuration {config.name!r}: "
                          f"{provider.error().message()}")


def delete_terminal_configuration(terminal_config_table, config_id: int):
    from qgis.core import QgsFeatureRequest
    existing = next(terminal_config_table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"config_id" = {config_id}')), None)
    if existing is not None:
        terminal_config_table.dataProvider().deleteFeatures([existing.id()])


def assign_terminal_configuration(asset_type_table, domain_network: str, network_class: str,
                                  asset_group_code: int, asset_type_code: int, config_id: int | None):
    """Set (or clear, with ``config_id=None``) the asset type's terminal configuration."""
    row = asset_type_row(asset_type_table, domain_network, network_class,
                         asset_group_code, asset_type_code)
    if row is None:
        raise ValueError(f"no such asset type: {domain_network}/{network_class}/"
                        f"{asset_group_code}/{asset_type_code}")
    provider = asset_type_table.dataProvider()
    idx = asset_type_table.fields().indexFromName("terminal_config_id")
    ok = provider.changeAttributeValues({row.id(): {idx: config_id}})
    if not ok:
        raise RuntimeError(f"could not assign the terminal configuration: {provider.error().message()}")
