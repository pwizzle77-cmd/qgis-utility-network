"""Shared cascading domain / class / asset-group / asset-type combo boxes,
fed from the live AssetGroups/AssetTypes tables - replaces hand-typed text
in the Rules Manager, Feature Templates and Find Subnetworks (Tiers)
forms, so a typo can no longer make a rule silently match nothing.

Every ``populate_*`` function keeps whatever value the combo is already
showing (or an explicit ``current``) as an extra item if it isn't in the
live list, rather than silently swapping it for the first available one -
editing a rule/template saved before this phase, or one whose group/type
was since removed in the Classification Manager, must not have its value
quietly changed just by opening and closing the form.

Asset group/type combos always carry the asset group/type *code* as their
item data (``currentData()``), since that's what Feature Templates needs;
Rules and Tiers only ever read ``currentText()`` (the name), since that's
what they store - see ``config/rules.py``'s own docstring for why rules
match by name, not code.
"""

from qgis.core import QgsFeatureRequest

from ..core.classification import known_domain_classes

ANY_LABEL = "(any)"


def _quoted(text: str) -> str:
    return text.replace("'", "''")


def domain_names(layers_by_table: dict):
    return sorted({domain for domain, _class in known_domain_classes(layers_by_table)})


def class_names(layers_by_table: dict, domain_name: str):
    return sorted(class_name for domain, class_name in known_domain_classes(layers_by_table)
                 if domain == domain_name)


def group_rows(group_table, domain_name: str, class_name: str):
    """``[(asset_group_name, asset_group_code), ...]``, sorted by name."""
    where = (f"\"domain_network\" = '{_quoted(domain_name)}' AND "
            f"\"network_class\" = '{_quoted(class_name)}'")
    rows = [(f["asset_group"], int(f["asset_group_code"]))
           for f in group_table.getFeatures(QgsFeatureRequest().setFilterExpression(where))]
    return sorted(rows)


def type_rows(type_table, domain_name: str, class_name: str, group_code: int | None):
    """``[(asset_type_name, asset_type_code), ...]``, sorted by name. With
    ``group_code`` ``None``, every type of (domain, class) across every
    group, deduplicated by name - matches how a Rule scopes by name alone,
    with no group/type referential link enforced."""
    where = (f"\"domain_network\" = '{_quoted(domain_name)}' AND "
            f"\"network_class\" = '{_quoted(class_name)}'")
    if group_code is not None:
        where += f" AND \"asset_group_code\" = {group_code}"
    rows = {(f["asset_type"], int(f["asset_type_code"]))
           for f in type_table.getFeatures(QgsFeatureRequest().setFilterExpression(where))}
    return sorted(rows)


def _populate(combo, items, current):
    """``items`` is ``[(label, data), ...]``; ``current`` (a label) is kept
    as an extra entry, data ``None``, if it isn't already one of them."""
    combo.blockSignals(True)
    combo.clear()
    labels = [label for label, _data in items]
    if current and current not in labels:
        items = list(items) + [(current, None)]
    for label, data in items:
        combo.addItem(label, data)
    index = combo.findText(current) if current else 0
    combo.setCurrentIndex(max(index, 0))
    combo.blockSignals(False)


def populate_domain_combo(combo, layers_by_table: dict, current: str | None = None):
    _populate(combo, [(name, None) for name in domain_names(layers_by_table)], current)


def populate_class_combo(combo, layers_by_table: dict, domain_name: str, current: str | None = None):
    _populate(combo, [(name, None) for name in class_names(layers_by_table, domain_name)], current)


def populate_group_combo(combo, group_table, domain_name: str, class_name: str,
                         current: str | None = None, allow_blank: bool = False):
    items = group_rows(group_table, domain_name, class_name)
    if allow_blank:
        items = [(ANY_LABEL, None)] + items
    _populate(combo, items, current if current else (ANY_LABEL if allow_blank else None))


def populate_type_combo(combo, type_table, domain_name: str, class_name: str, group_code: int | None,
                        current: str | None = None, allow_blank: bool = False):
    items = type_rows(type_table, domain_name, class_name, group_code)
    if allow_blank:
        items = [(ANY_LABEL, None)] + items
    _populate(combo, items, current if current else (ANY_LABEL if allow_blank else None))


def wire_cascade(domain_combo, class_combo, group_combo, type_combo,
                 layers_by_table: dict, group_table, type_table,
                 allow_blank_group: bool = False, allow_blank_type: bool = False):
    """Connects the four combos so picking a domain refreshes the class
    list, picking a class refreshes the group list, and picking a group
    refreshes the type list - then populates them from scratch. Call this
    once per form; set an existing rule/template's values afterward with
    plain ``setCurrentText``/``findData`` + ``setCurrentIndex`` calls, the
    same way any other combo is pre-filled."""

    def on_domain_changed():
        populate_class_combo(class_combo, layers_by_table, domain_combo.currentText())
        on_class_changed()

    def on_class_changed():
        populate_group_combo(group_combo, group_table, domain_combo.currentText(),
                             class_combo.currentText(), allow_blank=allow_blank_group)
        on_group_changed()

    def on_group_changed():
        group_code = group_combo.currentData() if group_combo.count() else None
        populate_type_combo(type_combo, type_table, domain_combo.currentText(),
                           class_combo.currentText(), group_code, allow_blank=allow_blank_type)

    domain_combo.currentTextChanged.connect(on_domain_changed)
    class_combo.currentTextChanged.connect(on_class_changed)
    group_combo.currentTextChanged.connect(on_group_changed)
    populate_domain_combo(domain_combo, layers_by_table)
    on_domain_changed()
