"""Classification symbology: a categorized renderer, one color per (asset
group, asset type), so a network class's features read apart on the map
without opening its attribute table - part of section 9 of the plugin's
spec (Visualization & Diagrams; the rest - non-geographic schematic
diagrams - isn't built yet, see the README).

Keyed on an expression over *both* fields, not a single categorized field:
asset type codes are only unique within their own asset group
(``AssetGroup.next_type_code()`` starts every group at 1 - see
``core/terminals.py``'s own docstring for the same reason), so two
different groups' same-numbered type would otherwise collide onto one
category.
"""

from __future__ import annotations

# NULL-safe: an unclassified feature (assetgroup/assettype not set) maps to
# -1 on each side, landing on UNCLASSIFIED_VALUE below rather than crashing
# the expression or silently joining some real category's bucket.
CLASSIFICATION_EXPRESSION = 'COALESCE("assetgroup", -1) * 10000 + COALESCE("assettype", -1)'
UNCLASSIFIED_VALUE = -1 * 10000 + -1


def category_value(asset_group_code: int, asset_type_code: int) -> int:
    """The value :data:`CLASSIFICATION_EXPRESSION` evaluates to for a
    feature with this asset group/type - what a ``QgsRendererCategory``
    for it must be keyed on."""
    return asset_group_code * 10000 + asset_type_code


def _color_for(index: int):
    from qgis.PyQt.QtGui import QColor
    # A golden-angle-ish hue step spreads any number of categories across
    # the color wheel without two adjacent indices landing on similar hues.
    return QColor.fromHsv((index * 67) % 360, 180, 220)


def _quoted(text: str) -> str:
    return text.replace("'", "''")


def apply_classification_symbology(layer, group_table, type_table,
                                   domain_network: str, network_class: str):
    """Set ``layer``'s renderer to one category per asset type defined for
    (``domain_network``, ``network_class``), colored distinctly, labeled
    ``"<asset group> / <asset type>"``, plus a catch-all "Unclassified"
    category for a feature with no asset group/type set yet."""
    from qgis.core import (
        QgsCategorizedSymbolRenderer, QgsFeatureRequest, QgsRendererCategory, QgsSymbol,
    )

    where = (f"\"domain_network\" = '{_quoted(domain_network)}' AND "
            f"\"network_class\" = '{_quoted(network_class)}'")
    group_names = {int(f["asset_group_code"]): f["asset_group"]
                  for f in group_table.getFeatures(QgsFeatureRequest().setFilterExpression(where))}

    categories = []
    for feature in type_table.getFeatures(QgsFeatureRequest().setFilterExpression(where)):
        group_code = int(feature["asset_group_code"])
        type_code = int(feature["asset_type_code"])
        label = f"{group_names.get(group_code, group_code)} / {feature['asset_type']}"
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(_color_for(len(categories)))
        categories.append(QgsRendererCategory(category_value(group_code, type_code), symbol, label))

    unclassified = QgsSymbol.defaultSymbol(layer.geometryType())
    from qgis.PyQt.QtGui import QColor
    unclassified.setColor(QColor(160, 160, 160))
    categories.append(QgsRendererCategory(UNCLASSIFIED_VALUE, unclassified, "Unclassified"))

    renderer = QgsCategorizedSymbolRenderer(CLASSIFICATION_EXPRESSION, categories)
    layer.setRenderer(renderer)
    return renderer
