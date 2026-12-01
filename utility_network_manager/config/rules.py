"""The Rules Engine's data model, as in ArcGIS Utility Network: Network
Rules say which (domain, class, asset group, asset type) combinations may
connect, contain or attach to which others; Attribute Rules say a field
must satisfy an expression (a constraint) or gets recomputed from one (a
calculation). Plain, JSON-round-trippable Python with no QGIS dependency,
same as ``config/classification.py`` and ``config/terminals.py``.

A scope of ``None`` for ``asset_group``/``asset_type`` means "any" - a rule
scoped only to a domain + network class applies to every asset group and
type in it; one scoped to a group but not a type applies to every type in
that group.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CONSTRAINT, CALCULATION = "constraint", "calculation"
ATTRIBUTE_RULE_KINDS = (CONSTRAINT, CALCULATION)


def _scope_matches(rule_group, rule_type, actual_group, actual_type) -> bool:
    if rule_group is not None and rule_group != actual_group:
        return False
    if rule_type is not None and rule_type != actual_type:
        return False
    return True


@dataclass
class NetworkRule:
    id: int
    rule_type: str  # one of schema.ASSOCIATION_TYPES ("connectivity", "containment", "attachment")
    from_domain: str
    from_class: str
    to_domain: str
    to_class: str
    from_asset_group: str | None = None
    from_asset_type: str | None = None
    to_asset_group: str | None = None
    to_asset_type: str | None = None
    enabled: bool = True
    description: str = ""

    def matches(self, rule_type: str,
               from_domain: str, from_class: str, from_group: str | None, from_type: str | None,
               to_domain: str, to_class: str, to_group: str | None, to_type: str | None) -> bool:
        """True if this rule permits a connection of ``rule_type`` between
        these two (domain, class, group, type) ends - either way around,
        since "A can connect to B" also means "B can connect to A"."""
        if rule_type != self.rule_type:
            return False
        forward = (self.from_domain == from_domain and self.from_class == from_class
                  and _scope_matches(self.from_asset_group, self.from_asset_type, from_group, from_type)
                  and self.to_domain == to_domain and self.to_class == to_class
                  and _scope_matches(self.to_asset_group, self.to_asset_type, to_group, to_type))
        if forward:
            return True
        return (self.from_domain == to_domain and self.from_class == to_class
               and _scope_matches(self.from_asset_group, self.from_asset_type, to_group, to_type)
               and self.to_domain == from_domain and self.to_class == from_class
               and _scope_matches(self.to_asset_group, self.to_asset_type, from_group, from_type))

    def to_dict(self):
        return {
            "id": self.id, "rule_type": self.rule_type,
            "from_domain": self.from_domain, "from_class": self.from_class,
            "from_asset_group": self.from_asset_group, "from_asset_type": self.from_asset_type,
            "to_domain": self.to_domain, "to_class": self.to_class,
            "to_asset_group": self.to_asset_group, "to_asset_type": self.to_asset_type,
            "enabled": self.enabled, "description": self.description,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            int(data["id"]), str(data["rule_type"]), str(data["from_domain"]), str(data["from_class"]),
            str(data["to_domain"]), str(data["to_class"]),
            data.get("from_asset_group"), data.get("from_asset_type"),
            data.get("to_asset_group"), data.get("to_asset_type"),
            bool(data.get("enabled", True)), str(data.get("description", "")))


@dataclass
class AttributeRule:
    id: int
    kind: str  # CONSTRAINT or CALCULATION
    domain: str
    network_class: str
    field_name: str
    expression: str
    asset_group: str | None = None
    asset_type: str | None = None
    enabled: bool = True
    description: str = ""

    def applies_to(self, domain: str, network_class: str, group: str | None, asset_type: str | None) -> bool:
        return (self.domain == domain and self.network_class == network_class
               and _scope_matches(self.asset_group, self.asset_type, group, asset_type))

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "domain": self.domain,
                "network_class": self.network_class, "asset_group": self.asset_group,
                "asset_type": self.asset_type, "field_name": self.field_name,
                "expression": self.expression, "enabled": self.enabled,
                "description": self.description}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), str(data["kind"]), str(data["domain"]), str(data["network_class"]),
                   str(data["field_name"]), str(data["expression"]),
                   data.get("asset_group"), data.get("asset_type"),
                   bool(data.get("enabled", True)), str(data.get("description", "")))


@dataclass
class RuleSet:
    """Every Network Rule and Attribute Rule a utility network has."""

    network_rules: dict[int, NetworkRule] = field(default_factory=dict)
    attribute_rules: dict[int, AttributeRule] = field(default_factory=dict)

    def next_network_rule_id(self) -> int:
        return max(self.network_rules, default=0) + 1

    def next_attribute_rule_id(self) -> int:
        return max(self.attribute_rules, default=0) + 1

    def add_network_rule(self, **kwargs) -> NetworkRule:
        rule = NetworkRule(self.next_network_rule_id(), **kwargs)
        self.network_rules[rule.id] = rule
        return rule

    def add_attribute_rule(self, **kwargs) -> AttributeRule:
        rule = AttributeRule(self.next_attribute_rule_id(), **kwargs)
        self.attribute_rules[rule.id] = rule
        return rule

    def connection_is_allowed(self, rule_type: str,
                              from_domain: str, from_class: str, from_group, from_type,
                              to_domain: str, to_class: str, to_group, to_type) -> bool:
        """True if nothing restricts this - no enabled rule of ``rule_type``
        exists at all (nothing has been configured, so nothing is denied),
        or at least one enabled one of that type permits it."""
        relevant = [r for r in self.network_rules.values() if r.enabled and r.rule_type == rule_type]
        if not relevant:
            return True
        return any(r.matches(rule_type, from_domain, from_class, from_group, from_type,
                             to_domain, to_class, to_group, to_type) for r in relevant)

    def attribute_rules_for(self, kind: str, domain: str, network_class: str,
                            group=None, asset_type=None):
        return [r for r in self.attribute_rules.values()
               if r.enabled and r.kind == kind and r.applies_to(domain, network_class, group, asset_type)]

    def to_dict(self):
        return {"network_rules": {str(k): v.to_dict() for k, v in self.network_rules.items()},
                "attribute_rules": {str(k): v.to_dict() for k, v in self.attribute_rules.items()}}

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data):
        return cls(
            {int(k): NetworkRule.from_dict(v) for k, v in data.get("network_rules", {}).items()},
            {int(k): AttributeRule.from_dict(v) for k, v in data.get("attribute_rules", {}).items()})

    @classmethod
    def from_json(cls, text: str) -> "RuleSet":
        import json
        return cls.from_dict(json.loads(text))
