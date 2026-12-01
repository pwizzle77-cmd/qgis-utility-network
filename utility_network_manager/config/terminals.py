"""Terminal Configurations, as in ArcGIS Utility Network: a named set of
terminals (e.g. "High Side"/"Low Side" on a transformer) and the valid
paths between them, each with a direction.

An asset type (``AssetTypes`` in schema.py) optionally points at one of
these by id; every feature of that asset type then has those terminals.
Plain, JSON-round-trippable Python with no QGIS dependency, same as
``config/classification.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

UPSTREAM_TO_DOWNSTREAM = "upstream_to_downstream"
BIDIRECTIONAL = "bidirectional"
DIRECTIONS = (UPSTREAM_TO_DOWNSTREAM, BIDIRECTIONAL)


@dataclass
class Terminal:
    id: int
    name: str
    # Upstream terminals are the ones closer to the source/controller in a
    # directed path; a purely bidirectional terminal can leave this False.
    is_upstream: bool = False

    def to_dict(self):
        return {"id": self.id, "name": self.name, "is_upstream": self.is_upstream}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), str(data["name"]), bool(data.get("is_upstream", False)))


@dataclass
class TerminalPath:
    """A connection between two of a configuration's terminals is only
    valid if some path names that (unordered) pair. ``direction`` is read
    from ``from_terminal`` to ``to_terminal``; a bidirectional path works
    either way without needing a second entry for the reverse."""
    from_terminal: int
    to_terminal: int
    direction: str = BIDIRECTIONAL

    def to_dict(self):
        return {"from_terminal": self.from_terminal, "to_terminal": self.to_terminal,
                "direction": self.direction}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["from_terminal"]), int(data["to_terminal"]),
                   str(data.get("direction", BIDIRECTIONAL)))


@dataclass
class TerminalConfiguration:
    id: int
    name: str
    terminals: list[Terminal] = field(default_factory=list)
    paths: list[TerminalPath] = field(default_factory=list)

    def terminal(self, terminal_id: int) -> Terminal | None:
        return next((t for t in self.terminals if t.id == terminal_id), None)

    def next_terminal_id(self) -> int:
        return max((t.id for t in self.terminals), default=0) + 1

    def path_between(self, a: int, b: int) -> TerminalPath | None:
        """The path connecting the unordered pair ``{a, b}`` - a physical
        path exists whichever order its direction happens to be declared in;
        :meth:`direction_from_to` is where that declared direction matters.
        ``None`` if ``a`` and ``b`` aren't connected by any path at all."""
        for path in self.paths:
            if {path.from_terminal, path.to_terminal} == {a, b}:
                return path
        return None

    def direction_from_to(self, a: int, b: int) -> str | None:
        """Flow direction for going from terminal ``a`` to terminal ``b``:
        ``"forward"`` (matches the path's declared direction, or it's
        bidirectional so either way is fine), ``"reverse"`` (a real path
        exists, but only the other way - a one-way path used backwards), or
        ``None`` if ``a``/``b`` aren't connected by any path at all."""
        path = self.path_between(a, b)
        if path is None:
            return None
        if path.direction == BIDIRECTIONAL:
            return "forward"
        return "forward" if (path.from_terminal, path.to_terminal) == (a, b) else "reverse"

    def to_dict(self):
        return {"id": self.id, "name": self.name,
                "terminals": [t.to_dict() for t in self.terminals],
                "paths": [p.to_dict() for p in self.paths]}

    @classmethod
    def from_dict(cls, data):
        return cls(int(data["id"]), str(data["name"]),
                   [Terminal.from_dict(t) for t in data.get("terminals", [])],
                   [TerminalPath.from_dict(p) for p in data.get("paths", [])])

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, text: str) -> "TerminalConfiguration":
        import json
        return cls.from_dict(json.loads(text))


@dataclass
class TerminalConfigurationSet:
    """Every terminal configuration a utility network has, keyed by id."""

    configurations: dict[int, TerminalConfiguration] = field(default_factory=dict)

    def next_id(self) -> int:
        return max(self.configurations, default=0) + 1

    def add(self, name: str) -> TerminalConfiguration:
        config = TerminalConfiguration(self.next_id(), name)
        self.configurations[config.id] = config
        return config

    def remove(self, config_id: int):
        self.configurations.pop(config_id, None)

    def rename(self, config_id: int, new_name: str):
        self.configurations[config_id].name = new_name

    def add_terminal(self, config_id: int, name: str, is_upstream: bool = False) -> Terminal:
        config = self.configurations[config_id]
        if any(t.name == name for t in config.terminals):
            raise ValueError(f"{name!r} already exists in {config.name}")
        terminal = Terminal(config.next_terminal_id(), name, is_upstream)
        config.terminals.append(terminal)
        return terminal

    def remove_terminal(self, config_id: int, terminal_id: int):
        config = self.configurations[config_id]
        config.terminals = [t for t in config.terminals if t.id != terminal_id]
        config.paths = [p for p in config.paths
                       if terminal_id not in (p.from_terminal, p.to_terminal)]

    def add_path(self, config_id: int, from_terminal: int, to_terminal: int,
                direction: str = BIDIRECTIONAL) -> TerminalPath:
        config = self.configurations[config_id]
        if config.terminal(from_terminal) is None or config.terminal(to_terminal) is None:
            raise ValueError("both terminals must already exist in this configuration")
        if from_terminal == to_terminal:
            raise ValueError("a terminal cannot have a path to itself")
        if direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
        if config.path_between(from_terminal, to_terminal) is not None:
            raise ValueError("a path between these terminals already exists")
        path = TerminalPath(from_terminal, to_terminal, direction)
        config.paths.append(path)
        return path

    def remove_path(self, config_id: int, from_terminal: int, to_terminal: int):
        config = self.configurations[config_id]
        config.paths = [p for p in config.paths
                       if (p.from_terminal, p.to_terminal) != (from_terminal, to_terminal)]

    def to_dict(self):
        return {"configurations": {str(k): v.to_dict() for k, v in self.configurations.items()}}

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict(), indent=2)

    @classmethod
    def from_dict(cls, data):
        return cls({int(k): TerminalConfiguration.from_dict(v)
                   for k, v in data.get("configurations", {}).items()})

    @classmethod
    def from_json(cls, text: str) -> "TerminalConfigurationSet":
        import json
        return cls.from_dict(json.loads(text))
