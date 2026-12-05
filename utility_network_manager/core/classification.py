"""Classification Manager's feature-facing half: round-tripping a
``ClassificationSet`` (``config/classification.py``) against the live
AssetGroups/AssetTypes tables a utility network already has, rather than
only being writable once at network-creation time - section 10 of the
plugin's spec (Administration & Configuration UI).

Only covers asset groups and asset types within a domain/class that
already exists as real layers; adding or removing a whole domain network
(and its tables) stays "Create New Utility Network"'s job, not this
dialog's - removing one here without dropping its tables would just orphan
every dropdown that already points at it.
"""

from __future__ import annotations

from ..config.classification import AssetGroup, AssetType, ClassificationSet, DomainNetwork, NetworkClass
from .schema import GROUP_TABLE_FIELDS, TYPE_TABLE_FIELDS
from .terminals import domain_and_class_of_table, table_name_for


def count_features_using_group(layers_by_table: dict, domain_network: str, network_class: str,
                               asset_group_code: int) -> int:
    """How many real features of (``domain_network``, ``network_class``)
    already have ``asset_group_code`` as their ``assetgroup`` - what
    removing that group would actually leave with a dangling
    classification, not just "might"."""
    layer = layers_by_table.get(table_name_for(domain_network, network_class))
    if layer is None:
        return 0
    from qgis.core import QgsFeatureRequest
    request = QgsFeatureRequest().setFilterExpression(f'"assetgroup" = {asset_group_code}')
    return sum(1 for _ in layer.getFeatures(request))


def count_features_using_type(layers_by_table: dict, domain_network: str, network_class: str,
                              asset_group_code: int, asset_type_code: int) -> int:
    """Same as :func:`count_features_using_group`, scoped to one asset type."""
    layer = layers_by_table.get(table_name_for(domain_network, network_class))
    if layer is None:
        return 0
    from qgis.core import QgsFeatureRequest
    request = QgsFeatureRequest().setFilterExpression(
        f'"assetgroup" = {asset_group_code} AND "assettype" = {asset_type_code}')
    return sum(1 for _ in layer.getFeatures(request))


def known_domain_classes(layers_by_table: dict):
    """``{(domain_network, network_class)}`` for every real network class
    (not a lookup/system table) found in ``layers_by_table`` - what the
    editor should offer, even for a class with no asset group yet."""
    found = set()
    for table_name in layers_by_table:
        parsed = domain_and_class_of_table(table_name)
        if parsed is not None:
            found.add(parsed)
    return found


def load_classification_set(layers_by_table: dict, group_table, type_table) -> ClassificationSet:
    """Every asset group/type already in ``group_table``/``type_table``,
    plus an empty entry for every (domain, class) pair ``layers_by_table``
    has that has no asset group yet - so a brand-new class still shows up
    to add its first group to."""
    result = ClassificationSet()

    def ensure_class(domain_name: str, class_name: str) -> NetworkClass:
        domain = result.domains.setdefault(domain_name, DomainNetwork(domain_name, {}))
        return domain.classes.setdefault(class_name, NetworkClass(class_name, None))

    for domain_name, class_name in known_domain_classes(layers_by_table):
        ensure_class(domain_name, class_name)

    groups_by_key = {}
    for feature in group_table.getFeatures():
        net_class = ensure_class(feature["domain_network"], feature["network_class"])
        group = AssetGroup(int(feature["asset_group_code"]), feature["asset_group"])
        net_class.asset_groups.append(group)
        groups_by_key[(feature["domain_network"], feature["network_class"],
                      group.code)] = group

    for feature in type_table.getFeatures():
        key = (feature["domain_network"], feature["network_class"], int(feature["asset_group_code"]))
        group = groups_by_key.get(key)
        if group is None:
            continue  # a type whose group row is missing; shouldn't happen, nothing sane to do
        group.asset_types.append(AssetType(
            int(feature["asset_type_code"]), feature["asset_type"], feature["description"] or ""))

    return result


def _lookup_features(layer, field_names, rows):
    from qgis.core import QgsFeature
    features = []
    for row in rows:
        feature = QgsFeature(layer.fields())
        for field_name, value in zip(field_names, row):
            feature.setAttribute(field_name, value)
        features.append(feature)
    return features


def _copy_rows(layer, field_names):
    """Rows currently stored, without their feature ids, so they can be written back."""
    return _lookup_features(layer, field_names, [
        tuple(feature[name] for name in field_names) for feature in layer.getFeatures()
    ])


def _rewrite_lookup(layer, features):
    """Replace every row inside an edit session, then commit.

    A failure before commit rolls the session back, so a failed insert does
    not leave the table empty. A layer the user is already editing keeps the
    change on that session's undo stack instead of being committed here.
    """
    own = not layer.isEditable()
    if own and not layer.startEditing():
        raise RuntimeError(f"{layer.name()}: could not start editing")
    layer.beginEditCommand("Save classification")
    try:
        ids = [feature.id() for feature in layer.getFeatures()]
        if ids and not layer.deleteFeatures(ids):
            raise RuntimeError(f"{layer.name()}: could not clear its rows")
        if features and not layer.addFeatures(features):
            raise RuntimeError(f"{layer.name()}: could not write its rows")
        layer.endEditCommand()
    except Exception:
        layer.destroyEditCommand()
        if own and layer.isEditable():
            layer.rollBack()
        raise
    if not own:
        return
    if layer.commitChanges():
        return
    message = "; ".join(layer.commitErrors()) or "commit failed"
    if layer.isEditable():
        layer.rollBack()
    raise RuntimeError(f"{layer.name()}: {message}")


def save_classification_set(group_table, type_table, classification: ClassificationSet):
    """Fully rewrites both tables from ``classification`` - safe to call
    after every edit, since every dropdown that reads them filters by field
    value (domain/class/code), not by a table row's own feature id.

    Preserves each asset type's ``terminal_config_id`` (Phase 3's own admin
    field, not part of the classification model) by asset type code,
    across the rewrite - losing an assigned terminal configuration on every
    unrelated classification edit would be a real regression, not just a
    missing nice-to-have.

    Both writes go through an edit session. If the second one fails, the
    first is put back, so a failed save does not leave the lookups empty.
    """
    terminal_config_ids = {
        (f["domain_network"], f["network_class"], int(f["asset_group_code"]), int(f["asset_type_code"])):
        f["terminal_config_id"]
        for f in type_table.getFeatures()
    }
    old_groups = _copy_rows(group_table, GROUP_TABLE_FIELDS)
    old_types = _copy_rows(type_table, TYPE_TABLE_FIELDS)
    group_features = _lookup_features(group_table, GROUP_TABLE_FIELDS, classification.group_rows())
    type_rows = []
    for domain, class_name, group_code, type_code, type_name, description in classification.type_rows():
        terminal_config_id = terminal_config_ids.get((domain, class_name, group_code, type_code))
        type_rows.append((domain, class_name, group_code, type_code, type_name, description, terminal_config_id))
    type_features = _lookup_features(type_table, TYPE_TABLE_FIELDS, type_rows)
    try:
        _rewrite_lookup(group_table, group_features)
        _rewrite_lookup(type_table, type_features)
    except Exception:
        try:
            _rewrite_lookup(group_table, old_groups)
            _rewrite_lookup(type_table, old_types)
        except Exception as restore_error:
            from qgis.core import Qgis, QgsMessageLog
            QgsMessageLog.logMessage(
                f"classification could not restore the lookup tables: {restore_error!r}",
                "Utility Network", Qgis.MessageLevel.Warning)
        raise
