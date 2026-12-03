"""Feature Templates' feature-facing half: applying a saved template to a
brand-new feature (given its geometry) or to one that already exists (given
its id), and persistence - the model itself is ``config/templates.py``.
Section 8 of the plugin's spec (Editing Tools & Templates).
"""

from __future__ import annotations

import json

from ..config.templates import FeatureTemplate, TemplateSet
from .table_rows import delete_row, upsert_row


def _coerced(layer, field_name: str, value):
    """``value`` as whatever type ``field_name`` actually is on ``layer`` -
    a template's defaults are typically typed in by hand as plain text, so
    this is what turns ``"3"`` into ``3`` for an Int field, etc. An already
    correctly-typed value (e.g. from a JSON import) passes through as-is."""
    idx = layer.fields().indexFromName(field_name)
    if idx < 0 or value is None:
        return value
    from qgis.PyQt.QtCore import QMetaType
    field_type = layer.fields().field(idx).type()
    try:
        if field_type == QMetaType.Type.Int:
            return int(value)
        if field_type == QMetaType.Type.Double:
            return float(value)
        if field_type == QMetaType.Type.Bool:
            return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes")
        return str(value)
    except (TypeError, ValueError):
        return value


def apply_template(layer, template: FeatureTemplate, geometry=None, fid: int | None = None):
    """Stamp ``template``'s asset group/type and default attribute values
    onto a feature: a brand-new one (pass ``geometry``) or an existing one
    (pass ``fid``) - exactly one of the two. Returns the feature's id."""
    if (geometry is None) == (fid is None):
        raise ValueError("pass exactly one of geometry or fid")
    values = {"assetgroup": template.asset_group_code, "assettype": template.asset_type_code}
    values.update(template.defaults)
    values = {name: _coerced(layer, name, value) for name, value in values.items()}
    fields = layer.fields()
    from .table_rows import edit_features

    def _apply():
        if fid is not None:
            for name, value in values.items():
                index = fields.indexFromName(name)
                if index < 0:
                    continue
                if not layer.changeAttributeValue(fid, index, value):
                    raise RuntimeError(
                        f"could not apply template to feature {fid}: "
                        f"{layer.dataProvider().error().message()}")
            return fid
        from qgis.core import QgsFeature
        feature = QgsFeature(fields)
        if geometry is not None:
            feature.setGeometry(geometry)
        for name, value in values.items():
            if fields.indexFromName(name) >= 0:
                feature.setAttribute(name, value)
        if not layer.addFeature(feature):
            raise RuntimeError(f"could not create a feature from template {template.name!r}: "
                              f"{layer.dataProvider().error().message()}")
        return feature.id()

    return edit_features(layer, "Apply template", _apply)


# ------------------------------------------------------------- persistence
def load_template_set(template_table) -> TemplateSet:
    templates = {}
    for f in template_table.getFeatures():
        template_id = int(f["template_id"])
        templates[template_id] = FeatureTemplate(
            template_id, f["name"], f["table_name"],
            int(f["asset_group_code"]), int(f["asset_type_code"]),
            json.loads(f["defaults_json"] or "{}"))
    return TemplateSet(templates)


def save_template(template_table, template: FeatureTemplate):
    upsert_row(template_table, "template_id", template.id, {
        "template_id": template.id, "name": template.name, "table_name": template.table_name,
        "asset_group_code": template.asset_group_code, "asset_type_code": template.asset_type_code,
        "defaults_json": json.dumps(template.defaults),
    })


def delete_template(template_table, template_id: int):
    delete_row(template_table, "template_id", template_id)
