"""Tiers, Subnetworks & Controllers, as in ArcGIS Utility Network: a Tier
is a named level within a domain network (Transmission/Distribution,
Pressure Zone/Isolation Zone, ...); a Subnetwork belongs to one tier, is
rooted at one or more controller features, and is "dirty" until the next
update recomputes its extent and summary statistics. Plain, JSON-
round-trippable Python with no QGIS dependency, same as the other
``config`` modules.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DIRTY, CLEAN = "dirty", "clean"
SUBNETWORK_STATUSES = (DIRTY, CLEAN)


@dataclass
class Tier:
    id: int
    domain_network: str
    name: str
    rank: int = 0  # higher rank = further upstream (e.g. Transmission > Distribution)

    def to_dict(self):
        return {"id": self.id, "domain_network": self.domain_network,
                "name": self.name, "rank": self.rank}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), str(data["domain_network"]), str(data["name"]),
                   int(data.get("rank", 0)))


@dataclass
class Controller:
    table: str
    fid: int

    def to_dict(self):
        return {"table": self.table, "fid": self.fid}

    @classmethod
    def from_dict(cls, data):
        return cls(str(data["table"]), int(data["fid"]))


@dataclass
class Subnetwork:
    id: int
    tier_id: int
    name: str
    controllers: list[Controller] = field(default_factory=list)
    # Barriers bound an update's trace the same way one does in Run A Trace
    # (core/tracing.py) - a feature it reaches but doesn't trace past.
    barriers: list[Controller] = field(default_factory=list)
    status: str = DIRTY
    feature_count: int = 0
    line_length: float = 0.0

    def to_dict(self):
        return {"id": self.id, "tier_id": self.tier_id, "name": self.name,
                "controllers": [c.to_dict() for c in self.controllers],
                "barriers": [c.to_dict() for c in self.barriers],
                "status": self.status, "feature_count": self.feature_count,
                "line_length": self.line_length}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), int(data["tier_id"]), str(data["name"]),
                   [Controller.from_dict(c) for c in data.get("controllers", [])],
                   [Controller.from_dict(c) for c in data.get("barriers", [])],
                   str(data.get("status", DIRTY)), int(data.get("feature_count", 0)),
                   float(data.get("line_length", 0.0)))


@dataclass
class TierSet:
    """Every Tier and Subnetwork a utility network has."""

    tiers: dict[int, Tier] = field(default_factory=dict)
    subnetworks: dict[int, Subnetwork] = field(default_factory=dict)

    def next_tier_id(self) -> int:
        return max(self.tiers, default=0) + 1

    def next_subnetwork_id(self) -> int:
        return max(self.subnetworks, default=0) + 1

    def add_tier(self, domain_network: str, name: str, rank: int = 0) -> Tier:
        tier = Tier(self.next_tier_id(), domain_network, name, rank)
        self.tiers[tier.id] = tier
        return tier

    def remove_tier(self, tier_id: int):
        self.tiers.pop(tier_id, None)
        for subnetwork_id in [s.id for s in self.subnetworks.values() if s.tier_id == tier_id]:
            del self.subnetworks[subnetwork_id]

    def subnetworks_for_tier(self, tier_id: int):
        return [s for s in self.subnetworks.values() if s.tier_id == tier_id]

    def add_subnetwork(self, tier_id: int, name: str, controller: Controller | None = None) -> Subnetwork:
        if tier_id not in self.tiers:
            raise KeyError(tier_id)
        if any(s.tier_id == tier_id and s.name == name for s in self.subnetworks.values()):
            raise ValueError(f"{name!r} already exists in this tier")
        subnetwork = Subnetwork(self.next_subnetwork_id(), tier_id, name,
                                [controller] if controller else [])
        self.subnetworks[subnetwork.id] = subnetwork
        return subnetwork

    def remove_subnetwork(self, subnetwork_id: int):
        self.subnetworks.pop(subnetwork_id, None)

    def add_controller(self, subnetwork_id: int, table: str, fid: int):
        subnetwork = self.subnetworks[subnetwork_id]
        if any(c.table == table and c.fid == fid for c in subnetwork.controllers):
            raise ValueError("that feature is already a controller of this subnetwork")
        subnetwork.controllers.append(Controller(table, fid))
        subnetwork.status = DIRTY

    def remove_controller(self, subnetwork_id: int, table: str, fid: int):
        subnetwork = self.subnetworks[subnetwork_id]
        subnetwork.controllers = [c for c in subnetwork.controllers
                                  if not (c.table == table and c.fid == fid)]
        subnetwork.status = DIRTY

    def add_barrier(self, subnetwork_id: int, table: str, fid: int):
        subnetwork = self.subnetworks[subnetwork_id]
        if any(c.table == table and c.fid == fid for c in subnetwork.barriers):
            raise ValueError("that feature is already a barrier of this subnetwork")
        subnetwork.barriers.append(Controller(table, fid))
        subnetwork.status = DIRTY

    def remove_barrier(self, subnetwork_id: int, table: str, fid: int):
        subnetwork = self.subnetworks[subnetwork_id]
        subnetwork.barriers = [c for c in subnetwork.barriers
                               if not (c.table == table and c.fid == fid)]
        subnetwork.status = DIRTY

    def to_dict(self):
        return {"tiers": {str(k): v.to_dict() for k, v in self.tiers.items()},
                "subnetworks": {str(k): v.to_dict() for k, v in self.subnetworks.items()}}

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data):
        return cls(
            {int(k): Tier.from_dict(v) for k, v in data.get("tiers", {}).items()},
            {int(k): Subnetwork.from_dict(v) for k, v in data.get("subnetworks", {}).items()})

    @classmethod
    def from_json(cls, text: str) -> "TierSet":
        import json
        return cls.from_dict(json.loads(text))
