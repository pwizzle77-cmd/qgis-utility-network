"""Asset Group / Asset Type classification, as in ArcGIS Utility Network.

Each network class (Device, Line, Junction, Assembly, SubnetLine, within a
domain network, or Structure Line/Junction/Boundary in the shared structure
network) has its own list of Asset Groups, each with its own list of Asset
Types. This is the one thing every dropdown and config dialog in the plugin
reads from, so it is a plain, JSON-round-trippable data structure with no
QGIS dependency - safe to unit test on its own and to import/export.
"""

from __future__ import annotations

from dataclasses import dataclass, field

STRUCTURE_NETWORK = "Structure"

# Network classes every domain network gets; Structure gets its own set.
DOMAIN_CLASSES = {
    "Device": "point",
    "Line": "line",
    "Junction": "point",
    "Assembly": "point",
    "SubnetLine": "line",
}
STRUCTURE_CLASSES = {
    "StructureLine": "line",
    "StructureJunction": "point",
    "StructureBoundary": "polygon",
}


@dataclass
class AssetType:
    code: int
    name: str
    description: str = ""

    def to_dict(self):
        return {"code": self.code, "name": self.name, "description": self.description}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["code"]), str(data["name"]), str(data.get("description", "")))


@dataclass
class AssetGroup:
    code: int
    name: str
    asset_types: list[AssetType] = field(default_factory=list)

    def next_type_code(self) -> int:
        return max((t.code for t in self.asset_types), default=0) + 1

    def to_dict(self):
        return {"code": self.code, "name": self.name,
                "asset_types": [t.to_dict() for t in self.asset_types]}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["code"]), str(data["name"]),
                   [AssetType.from_dict(t) for t in data.get("asset_types", [])])


@dataclass
class NetworkClass:
    name: str
    geometry_type: str | None
    asset_groups: list[AssetGroup] = field(default_factory=list)

    def next_group_code(self) -> int:
        return max((g.code for g in self.asset_groups), default=0) + 1

    def group(self, name: str) -> AssetGroup | None:
        return next((g for g in self.asset_groups if g.name == name), None)

    def to_dict(self):
        return {"name": self.name, "geometry_type": self.geometry_type,
                "asset_groups": [g.to_dict() for g in self.asset_groups]}

    @classmethod
    def from_dict(cls, data):
        return cls(str(data["name"]), data.get("geometry_type"),
                   [AssetGroup.from_dict(g) for g in data.get("asset_groups", [])])


@dataclass
class DomainNetwork:
    name: str
    classes: dict[str, NetworkClass] = field(default_factory=dict)

    def to_dict(self):
        return {"name": self.name,
                "classes": {k: c.to_dict() for k, c in self.classes.items()}}

    @classmethod
    def from_dict(cls, data):
        return cls(str(data["name"]),
                   {k: NetworkClass.from_dict(c) for k, c in data.get("classes", {}).items()})


def _empty_classes(kinds: dict) -> dict:
    return {name: NetworkClass(name, geometry) for name, geometry in kinds.items()}


def new_domain_network(name: str) -> DomainNetwork:
    """An empty domain network with its five network classes, no groups yet."""
    return DomainNetwork(name, _empty_classes(DOMAIN_CLASSES))


def new_structure_network() -> DomainNetwork:
    """The shared structure network: same shape as a domain network, so the
    rest of the plugin (and the classification editor) can treat it the same
    way, but with its own structure-specific classes."""
    return DomainNetwork(STRUCTURE_NETWORK, _empty_classes(STRUCTURE_CLASSES))


@dataclass
class ClassificationSet:
    """Every domain network's (and the structure network's) classification,
    keyed by domain network name. The one object the plugin saves, loads,
    and every dropdown is filtered against."""

    domains: dict[str, DomainNetwork] = field(default_factory=dict)

    def domain_names(self) -> list[str]:
        """Domain networks only, in insertion order, Structure last if present."""
        return [n for n in self.domains if n != STRUCTURE_NETWORK]

    def add_domain(self, name: str) -> DomainNetwork:
        if name in self.domains:
            raise ValueError(f"{name!r} already exists")
        domain = new_domain_network(name)
        self.domains[name] = domain
        return domain

    def ensure_structure(self) -> DomainNetwork:
        if STRUCTURE_NETWORK not in self.domains:
            self.domains[STRUCTURE_NETWORK] = new_structure_network()
        return self.domains[STRUCTURE_NETWORK]

    def rename_domain(self, old: str, new: str):
        if old not in self.domains:
            raise KeyError(old)
        if new in self.domains:
            raise ValueError(f"{new!r} already exists")
        domain = self.domains.pop(old)
        domain.name = new
        self.domains[new] = domain

    def remove_domain(self, name: str):
        self.domains.pop(name, None)

    def add_asset_group(self, domain: str, class_name: str, group_name: str) -> AssetGroup:
        net_class = self.domains[domain].classes[class_name]
        if net_class.group(group_name) is not None:
            raise ValueError(f"{group_name!r} already exists in {class_name}")
        group = AssetGroup(net_class.next_group_code(), group_name)
        net_class.asset_groups.append(group)
        return group

    def rename_asset_group(self, domain: str, class_name: str, old: str, new: str):
        net_class = self.domains[domain].classes[class_name]
        if net_class.group(new) is not None:
            raise ValueError(f"{new!r} already exists in {class_name}")
        group = net_class.group(old)
        if group is None:
            raise KeyError(old)
        group.name = new

    def remove_asset_group(self, domain: str, class_name: str, group_name: str):
        net_class = self.domains[domain].classes[class_name]
        net_class.asset_groups = [g for g in net_class.asset_groups if g.name != group_name]

    def reorder_asset_groups(self, domain: str, class_name: str, names_in_order: list[str]):
        net_class = self.domains[domain].classes[class_name]
        by_name = {g.name: g for g in net_class.asset_groups}
        if set(by_name) != set(names_in_order):
            raise ValueError("reorder must name every existing asset group exactly once")
        net_class.asset_groups = [by_name[n] for n in names_in_order]

    def add_asset_type(self, domain: str, class_name: str, group_name: str,
                       type_name: str, description: str = "") -> AssetType:
        group = self.domains[domain].classes[class_name].group(group_name)
        if group is None:
            raise KeyError(group_name)
        if any(t.name == type_name for t in group.asset_types):
            raise ValueError(f"{type_name!r} already exists in {group_name}")
        asset_type = AssetType(group.next_type_code(), type_name, description)
        group.asset_types.append(asset_type)
        return asset_type

    def rename_asset_type(self, domain: str, class_name: str, group_name: str,
                          old: str, new: str):
        group = self.domains[domain].classes[class_name].group(group_name)
        if group is None:
            raise KeyError(group_name)
        if any(t.name == new for t in group.asset_types):
            raise ValueError(f"{new!r} already exists in {group_name}")
        asset_type = next((t for t in group.asset_types if t.name == old), None)
        if asset_type is None:
            raise KeyError(old)
        asset_type.name = new

    def remove_asset_type(self, domain: str, class_name: str, group_name: str, type_name: str):
        group = self.domains[domain].classes[class_name].group(group_name)
        if group is not None:
            group.asset_types = [t for t in group.asset_types if t.name != type_name]

    def reorder_asset_types(self, domain: str, class_name: str, group_name: str,
                            names_in_order: list[str]):
        group = self.domains[domain].classes[class_name].group(group_name)
        if group is None:
            raise KeyError(group_name)
        by_name = {t.name: t for t in group.asset_types}
        if set(by_name) != set(names_in_order):
            raise ValueError("reorder must name every existing asset type exactly once")
        group.asset_types = [by_name[n] for n in names_in_order]

    def rows(self):
        """Every (domain, class, asset_group code/name, asset_type code/name)
        combination, flattened - the shape the CSV export needs."""
        for domain_name, domain in self.domains.items():
            for class_name, net_class in domain.classes.items():
                for group in net_class.asset_groups:
                    for asset_type in group.asset_types:
                        yield (domain_name, class_name, group.code, group.name,
                              asset_type.code, asset_type.name, asset_type.description)

    def group_rows(self):
        """``(domain, class, asset_group_code, asset_group)`` for every
        asset group, including one with no asset types yet - the shape the
        Asset Group dropdown's lookup table needs (one row per group, not
        per type, so a group isn't offered once per type under it)."""
        for domain_name, domain in self.domains.items():
            for class_name, net_class in domain.classes.items():
                for group in net_class.asset_groups:
                    yield (domain_name, class_name, group.code, group.name)

    def type_rows(self):
        """``(domain, class, asset_group_code, asset_type_code, asset_type,
        description)`` for every asset type - the shape the Asset Type
        dropdown's lookup table needs, filterable by the chosen asset group
        without needing the group's name repeated on every row."""
        for domain_name, domain in self.domains.items():
            for class_name, net_class in domain.classes.items():
                for group in net_class.asset_groups:
                    for asset_type in group.asset_types:
                        yield (domain_name, class_name, group.code,
                              asset_type.code, asset_type.name, asset_type.description)

    def to_dict(self):
        return {"domains": {k: d.to_dict() for k, d in self.domains.items()}}

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data):
        return cls({k: DomainNetwork.from_dict(d) for k, d in data.get("domains", {}).items()})

    @classmethod
    def from_json(cls, text: str) -> "ClassificationSet":
        import json
        return cls.from_dict(json.loads(text))

    def to_csv(self) -> str:
        import csv
        import io
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["domain_network", "network_class", "asset_group_code",
                         "asset_group", "asset_type_code", "asset_type", "description"])
        writer.writerows(self.rows())
        return buf.getvalue()

    @classmethod
    def from_csv(cls, text: str) -> "ClassificationSet":
        import csv
        import io
        result = cls()
        for row in csv.DictReader(io.StringIO(text)):
            domain_name = row["domain_network"]
            if domain_name not in result.domains:
                result.domains[domain_name] = (
                    new_structure_network() if domain_name == STRUCTURE_NETWORK
                    else new_domain_network(domain_name))
            domain = result.domains[domain_name]
            class_name = row["network_class"]
            if class_name not in domain.classes:
                domain.classes[class_name] = NetworkClass(class_name, None)
            net_class = domain.classes[class_name]
            group = net_class.group(row["asset_group"])
            if group is None:
                group = AssetGroup(int(row["asset_group_code"]), row["asset_group"])
                net_class.asset_groups.append(group)
            group.asset_types.append(AssetType(
                int(row["asset_type_code"]), row["asset_type"], row.get("description", "")))
        return result


def _starter(class_name: str, geometry: str, groups: dict[str, list[str]]) -> NetworkClass:
    net_class = NetworkClass(class_name, geometry)
    for group_code, (group_name, type_names) in enumerate(groups.items(), start=1):
        group = AssetGroup(group_code, group_name)
        group.asset_types = [AssetType(i, name) for i, name in enumerate(type_names, start=1)]
        net_class.asset_groups.append(group)
    return net_class


# A few realistic, editable starting points per industry - not an exhaustive
# taxonomy. The admin is expected to add to or replace these.
STARTER_TEMPLATES = {
    "Electric": DomainNetwork("Electric", {
        "Device": _starter("Device", "point", {
            "Transformer": ["Pad Mounted", "Pole Mounted", "Vault"],
            "Switch": ["Air Break", "Recloser", "Fuse"],
            "Breaker": ["Circuit Breaker"],
        }),
        "Line": _starter("Line", "line", {
            "Overhead Conductor": ["Primary", "Secondary", "Service"],
            "Underground Conductor": ["Primary", "Secondary", "Service"],
        }),
        "Junction": _starter("Junction", "point", {
            "Connector": ["Splice", "Tap"],
        }),
        "Assembly": _starter("Assembly", "point", {
            "Pole": ["Wood Pole", "Steel Pole"],
            "Cabinet": ["Padmount Cabinet"],
        }),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
    "Gas": DomainNetwork("Gas", {
        "Device": _starter("Device", "point", {
            "Valve": ["Isolation Valve", "Regulator"],
            "Meter": ["Residential Meter", "Commercial Meter"],
        }),
        "Line": _starter("Line", "line", {
            "Main": ["Transmission", "Distribution"],
            "Service": ["Residential Service", "Commercial Service"],
        }),
        "Junction": _starter("Junction", "point", {"Connector": ["Tee", "Coupling"]}),
        "Assembly": _starter("Assembly", "point", {"Regulator Station": ["District Station"]}),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
    "Water": DomainNetwork("Water", {
        "Device": _starter("Device", "point", {
            "Valve": ["Gate Valve", "Check Valve", "Pressure Reducing Valve"],
            "Pump": ["Booster Pump"],
            "Meter": ["Service Meter"],
        }),
        "Line": _starter("Line", "line", {
            "Main": ["Transmission Main", "Distribution Main"],
            "Service": ["Service Line"],
        }),
        "Junction": _starter("Junction", "point", {"Fitting": ["Tee", "Cross", "Elbow"]}),
        "Assembly": _starter("Assembly", "point", {"Hydrant": ["Fire Hydrant"],
                                                    "Vault": ["Valve Vault"]}),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
    "Sewer": DomainNetwork("Sewer", {
        "Device": _starter("Device", "point", {"Pump": ["Lift Station Pump"]}),
        "Line": _starter("Line", "line", {"Gravity Main": ["Collection Line", "Trunk Line"],
                                          "Force Main": ["Force Main"]}),
        "Junction": _starter("Junction", "point", {"Manhole": ["Standard Manhole", "Drop Manhole"]}),
        "Assembly": _starter("Assembly", "point", {"Lift Station": ["Lift Station"]}),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
    "Stormwater": DomainNetwork("Stormwater", {
        "Device": _starter("Device", "point", {"Control": ["Flow Control Structure"]}),
        "Line": _starter("Line", "line", {"Culvert": ["Pipe Culvert"], "Ditch": ["Open Ditch"]}),
        "Junction": _starter("Junction", "point", {"Inlet": ["Curb Inlet", "Grate Inlet"]}),
        "Assembly": _starter("Assembly", "point", {"Basin": ["Detention Basin", "Retention Basin"]}),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
    "Telecom": DomainNetwork("Telecom", {
        "Device": _starter("Device", "point", {
            "Splitter": ["Optical Splitter"], "ONT": ["Residential ONT"]}),
        "Line": _starter("Line", "line", {
            "Fiber Cable": ["Aerial Fiber", "Buried Fiber", "Conduit Fiber"],
            "Copper Cable": ["Aerial Copper", "Buried Copper"]}),
        "Junction": _starter("Junction", "point", {"Closure": ["Splice Closure"]}),
        "Assembly": _starter("Assembly", "point", {
            "Cabinet": ["Distribution Cabinet"], "Pedestal": ["Pedestal"]}),
        "SubnetLine": NetworkClass("SubnetLine", "line"),
    }),
}


def starter_classification(domain_names: list[str], include_structure: bool = True) -> ClassificationSet:
    """A new ClassificationSet with a starter template for each requested
    domain network (by name, case-insensitive match against STARTER_TEMPLATES;
    an unrecognised name gets an empty domain network to fill in by hand)."""
    import copy
    result = ClassificationSet()
    by_lower = {name.lower(): name for name in STARTER_TEMPLATES}
    for name in domain_names:
        template_name = by_lower.get(name.lower())
        result.domains[name] = (copy.deepcopy(STARTER_TEMPLATES[template_name])
                                if template_name else new_domain_network(name))
        result.domains[name].name = name
    if include_structure:
        result.ensure_structure()
    return result
