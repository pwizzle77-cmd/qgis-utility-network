"""Generic "one row, found by an id field" persistence for the plugin's
system tables (Network/Attribute Rules, Tiers, Subnetworks, ...): update
the row if one with this id already exists, insert it otherwise.
"""

from __future__ import annotations


def upsert_row(table, id_field: str, row_id: int, values: dict):
    from qgis.core import QgsFeature, QgsFeatureRequest
    existing = next(table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"{id_field}" = {row_id}')), None)
    provider = table.dataProvider()
    if existing is not None:
        fields = table.fields()
        ok = provider.changeAttributeValues(
            {existing.id(): {fields.indexFromName(k): v for k, v in values.items()}})
    else:
        feature = QgsFeature(table.fields())
        for key, value in values.items():
            feature.setAttribute(key, value)
        ok, _added = provider.addFeatures([feature])
    if not ok:
        raise RuntimeError(f"could not save {table.name()} row {row_id}: {provider.error().message()}")


def edit_features(layer, title, change):
    """Run ``change()`` inside an edit command so Ctrl+Z can undo it.

    Starts an edit session when the layer is not editable, and leaves that
    session open. Committing here would clear the undo stack.
    """
    if not layer.isEditable() and not layer.startEditing():
        message = layer.dataProvider().error().message()
        raise RuntimeError(f"could not start editing {layer.name()}: {message}")
    layer.beginEditCommand(title)
    try:
        result = change()
    except Exception:
        layer.destroyEditCommand()
        raise
    layer.endEditCommand()
    return result


def delete_row(table, id_field: str, row_id: int):
    from qgis.core import QgsFeatureRequest
    existing = next(table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"{id_field}" = {row_id}')), None)
    if existing is not None:
        table.dataProvider().deleteFeatures([existing.id()])
