"""Feature Templates: a named, saved combination of a network class's own
asset group/type plus default attribute values, so creating (or retrofitting)
a feature of that kind doesn't mean retyping its classification and common
attributes by hand every time - section 8 of the plugin's spec (Editing
Tools & Templates).

Not a replacement for Attribute Rules (``config/rules.py``'s calculation
rules): a rule keeps a field correct on every edit, forever; a template is
a one-off stamp applied when you ask for it.

Plain, JSON-round-trippable Python with no QGIS dependency, same as
``config/classification.py``, ``config/terminals.py`` and ``config/rules.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FeatureTemplate:
    id: int
    name: str
    table_name: str
    asset_group_code: int
    asset_type_code: int
    defaults: dict = field(default_factory=dict)  # {field_name: value}

    def to_dict(self):
        return {"id": self.id, "name": self.name, "table_name": self.table_name,
                "asset_group_code": self.asset_group_code, "asset_type_code": self.asset_type_code,
                "defaults": dict(self.defaults)}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), str(data["name"]), str(data["table_name"]),
                   int(data["asset_group_code"]), int(data["asset_type_code"]),
                   dict(data.get("defaults", {})))


@dataclass
class TemplateSet:
    templates: dict[int, FeatureTemplate] = field(default_factory=dict)

    def next_id(self) -> int:
        return max(self.templates, default=0) + 1

    def add(self, name: str, table_name: str, asset_group_code: int, asset_type_code: int,
            defaults: dict | None = None) -> FeatureTemplate:
        if any(t.name == name and t.table_name == table_name for t in self.templates.values()):
            raise ValueError(f"{name!r} already exists for {table_name}")
        template = FeatureTemplate(self.next_id(), name, table_name,
                                   asset_group_code, asset_type_code, dict(defaults or {}))
        self.templates[template.id] = template
        return template

    def remove(self, template_id: int):
        self.templates.pop(template_id, None)

    def templates_for_table(self, table_name: str):
        return [t for t in self.templates.values() if t.table_name == table_name]

    def to_dict(self):
        return {"templates": {str(k): v.to_dict() for k, v in self.templates.items()}}

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data):
        return cls({int(k): FeatureTemplate.from_dict(v)
                   for k, v in data.get("templates", {}).items()})

    @classmethod
    def from_json(cls, text: str) -> "TemplateSet":
        import json
        return cls.from_dict(json.loads(text))
