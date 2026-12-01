"""The Rules Engine's feature-facing half: loads/saves a network's
``NetworkRules``/``AttributeRules`` tables (the pure model is
``config/rules.py``), resolves a feature down to the (domain, class,
asset group, asset type) its rules are scoped by, and applies enabled
Attribute Rules onto QGIS's own field constraint / default-value
mechanisms, so they're enforced the normal QGIS way - a constraint rule
blocks a bad save with QGIS's own form validation; a calculation rule
recomputes the field QGIS's own way, on every edit, without this plugin
needing to watch for edits itself.
"""

from __future__ import annotations

from ..config.rules import CALCULATION, CONSTRAINT, RuleSet
from .terminals import asset_type_row, domain_and_class_of_table


def _group_name(asset_group_table, domain_network: str, network_class: str, asset_group_code) -> str | None:
    if asset_group_code is None:
        return None
    from qgis.core import QgsFeatureRequest
    expr = (f"\"domain_network\" = '{domain_network}' AND \"network_class\" = '{network_class}' "
           f"AND \"asset_group_code\" = {int(asset_group_code)}")
    for feature in asset_group_table.getFeatures(QgsFeatureRequest().setFilterExpression(expr)):
        return feature["asset_group"]
    return None


def feature_scope(layer, table_name: str, fid: int, asset_group_table, asset_type_table):
    """``(domain, network_class, asset_group_name, asset_type_name)`` for a
    feature - ``None`` for either name it doesn't have set, ``None``
    altogether if ``table_name`` isn't a classified network class at all."""
    parsed = domain_and_class_of_table(table_name)
    if parsed is None:
        return None
    domain_network, network_class = parsed
    feature = layer.getFeature(fid)
    if not feature.isValid():
        return None
    group_code = feature["assetgroup"] if "assetgroup" in feature.fields().names() else None
    type_code = feature["assettype"] if "assettype" in feature.fields().names() else None
    group_name = _group_name(asset_group_table, domain_network, network_class, group_code)
    type_name = None
    if type_code is not None and group_code is not None:
        type_row = asset_type_row(asset_type_table, domain_network, network_class,
                                 int(group_code), int(type_code))
        type_name = type_row["asset_type"] if type_row is not None else None
    return domain_network, network_class, group_name, type_name


# ------------------------------------------------------------- persistence
def load_rule_set(network_rule_table, attribute_rule_table) -> RuleSet:
    from ..config.rules import AttributeRule, NetworkRule
    network_rules, attribute_rules = {}, {}
    for f in network_rule_table.getFeatures():
        rule = NetworkRule(int(f["rule_id"]), f["rule_type"], f["from_domain"], f["from_class"],
                          f["to_domain"], f["to_class"], f["from_asset_group"], f["from_asset_type"],
                          f["to_asset_group"], f["to_asset_type"], bool(f["enabled"]), f["description"] or "")
        network_rules[rule.id] = rule
    for f in attribute_rule_table.getFeatures():
        rule = AttributeRule(int(f["rule_id"]), f["kind"], f["domain"], f["network_class"],
                            f["field_name"], f["expression"], f["asset_group"], f["asset_type"],
                            bool(f["enabled"]), f["description"] or "")
        attribute_rules[rule.id] = rule
    return RuleSet(network_rules, attribute_rules)


def _upsert(table, id_field: str, rule_id: int, values: dict):
    from qgis.core import QgsFeature, QgsFeatureRequest
    existing = next(table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"{id_field}" = {rule_id}')), None)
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
        raise RuntimeError(f"could not save rule {rule_id}: {provider.error().message()}")


def save_network_rule(network_rule_table, rule):
    _upsert(network_rule_table, "rule_id", rule.id, {
        "rule_id": rule.id, "rule_type": rule.rule_type,
        "from_domain": rule.from_domain, "from_class": rule.from_class,
        "from_asset_group": rule.from_asset_group, "from_asset_type": rule.from_asset_type,
        "to_domain": rule.to_domain, "to_class": rule.to_class,
        "to_asset_group": rule.to_asset_group, "to_asset_type": rule.to_asset_type,
        "enabled": rule.enabled, "description": rule.description,
    })


def save_attribute_rule(attribute_rule_table, rule):
    _upsert(attribute_rule_table, "rule_id", rule.id, {
        "rule_id": rule.id, "kind": rule.kind, "domain": rule.domain,
        "network_class": rule.network_class, "asset_group": rule.asset_group,
        "asset_type": rule.asset_type, "field_name": rule.field_name,
        "expression": rule.expression, "enabled": rule.enabled, "description": rule.description,
    })


def _delete(table, id_field: str, rule_id: int):
    from qgis.core import QgsFeatureRequest
    existing = next(table.getFeatures(
        QgsFeatureRequest().setFilterExpression(f'"{id_field}" = {rule_id}')), None)
    if existing is not None:
        table.dataProvider().deleteFeatures([existing.id()])


def delete_network_rule(network_rule_table, rule_id: int):
    _delete(network_rule_table, "rule_id", rule_id)


def delete_attribute_rule(attribute_rule_table, rule_id: int):
    _delete(attribute_rule_table, "rule_id", rule_id)


# ------------------------------------------------------------- application
def _code_for_name(table, code_field: str, name_field: str,
                   domain_network: str, network_class: str, name: str | None):
    if name is None:
        return None
    from qgis.core import QgsFeatureRequest
    expr = (f"\"domain_network\" = '{domain_network}' AND \"network_class\" = '{network_class}' "
           f"AND \"{name_field}\" = '{name}'")
    for feature in table.getFeatures(QgsFeatureRequest().setFilterExpression(expr)):
        return feature[code_field]
    return None


def _scoped_expression(rule, asset_group_table, asset_type_table,
                       domain_network: str, network_class: str) -> str:
    """``rule.expression``, guarded so it only applies to features of the
    rule's own asset group/type scope - a feature outside that scope passes
    the guard automatically, which is what lets several differently-scoped
    rules share one field without fighting over it."""
    conditions = []
    group_code = _code_for_name(asset_group_table, "asset_group_code", "asset_group",
                                domain_network, network_class, rule.asset_group)
    if group_code is not None:
        conditions.append(f'"assetgroup" != {group_code}')
    type_code = _code_for_name(asset_type_table, "asset_type_code", "asset_type",
                               domain_network, network_class, rule.asset_type)
    if type_code is not None:
        conditions.append(f'"assettype" != {type_code}')
    if not conditions:
        return rule.expression
    guard = " OR ".join(conditions)
    return f"({guard}) OR ({rule.expression})"


def apply_attribute_rules(layer, table_name: str, rule_set: RuleSet,
                          asset_group_table, asset_type_table):
    """Push every enabled Attribute Rule for ``layer``'s own (domain,
    network_class) onto QGIS's own field constraint (``CONSTRAINT``) or
    default-value-on-update (``CALCULATION``) expressions, guarded to each
    rule's own asset group/type scope. Several rules can target the same
    field: constraints are ANDed together; calculations only keep the last
    one applied, same as QGIS allows only one default-value expression per
    field - two calculation rules on the same field is a configuration
    mistake this doesn't try to merge for you."""
    from qgis.core import QgsDefaultValue, QgsFieldConstraints

    parsed = domain_and_class_of_table(table_name)
    if parsed is None:
        return
    domain_network, network_class = parsed
    by_field_constraint = {}
    by_field_calculation = {}
    for rule in rule_set.attribute_rules.values():
        if not rule.enabled or rule.domain != domain_network or rule.network_class != network_class:
            continue
        scoped = _scoped_expression(rule, asset_group_table, asset_type_table,
                                   domain_network, network_class)
        if rule.kind == CONSTRAINT:
            by_field_constraint.setdefault(rule.field_name, []).append(scoped)
        elif rule.kind == CALCULATION:
            by_field_calculation[rule.field_name] = scoped

    fields = layer.fields()
    for field_name, expressions in by_field_constraint.items():
        idx = fields.indexFromName(field_name)
        if idx < 0:
            continue
        combined = " AND ".join(f"({e})" for e in expressions)
        layer.setConstraintExpression(idx, combined)
        layer.setFieldConstraint(idx, QgsFieldConstraints.Constraint.ConstraintExpression)
    for field_name, expression in by_field_calculation.items():
        idx = fields.indexFromName(field_name)
        if idx < 0:
            continue
        layer.setDefaultValueDefinition(idx, QgsDefaultValue(expression, applyOnUpdate=True))


def clear_attribute_rules(layer, table_name: str, rule_set: RuleSet):
    """Undo :func:`apply_attribute_rules` - clears only the fields this
    network's rules actually touch, leaving anything else on the layer alone."""
    from qgis.core import QgsDefaultValue, QgsFieldConstraints

    parsed = domain_and_class_of_table(table_name)
    if parsed is None:
        return
    domain_network, network_class = parsed
    fields = layer.fields()
    for rule in rule_set.attribute_rules.values():
        if rule.domain != domain_network or rule.network_class != network_class:
            continue
        idx = fields.indexFromName(rule.field_name)
        if idx < 0:
            continue
        if rule.kind == CONSTRAINT:
            # The expression text is stored separately from the constraint
            # flag - removing the flag alone leaves constraintExpression()
            # still returning the old text.
            layer.removeFieldConstraint(idx, QgsFieldConstraints.Constraint.ConstraintExpression)
            layer.setConstraintExpression(idx, "")
        elif rule.kind == CALCULATION:
            layer.setDefaultValueDefinition(idx, QgsDefaultValue())
