# QGIS Utility Network Manager (QUN Manager)

ArcGIS Utility Network concepts for QGIS - domain networks, asset groups/types,
associations, topology, rules and tracing - over a schema in GeoPackage, PostGIS
or SQL Server.

This is a large build, done in phases. Current status: **Phase 5, Tiers,
Subnetworks & Controllers, on top of Phase 1's schema, Phase 2's
Associations Framework / Network Topology Engine, Phase 3's Terminals, and
Phase 4's Rules Engine.**

## What works now

- **Create New Utility Network** (Plugins > Utility Network Manager): pick a
  GeoPackage file, or a PostGIS/SQL Server connection, and which domain
  networks to start with (Electric, Gas, Water, Sewer, Stormwater, Telecom, or
  your own name), and it builds:
  - `Device`, `Line`, `Junction`, `Assembly` and `SubnetLine` layers for each
    domain network you picked, prefixed with its name (`Electric_Device`, …)
  - a shared `StructureLine`, `StructureJunction` and `StructureBoundary`
    (one set, not per domain)
  - the non-spatial `JunctionObject` and `EdgeObject` tables
  - `AssetGroups` and `AssetTypes` lookup tables, filled with a starter
    classification for each industry picked (a few realistic groups/types per
    layer, not an exhaustive taxonomy - meant to be edited, not final)
  - an `Associations` table (see below), a `TerminalConfigurations` table
    (see Terminals below), `NetworkRules`/`AttributeRules` tables (see
    Rules below), and `Tiers`/`Subnetworks` tables (see Tiers below)
  - every layer's `assetgroup`/`assettype` fields wired as cascading
    dropdowns against those lookup tables (Asset Type only offers the types
    of whichever Asset Group is currently chosen)
- The classification model (`utility_network_manager/config/classification.py`)
  is plain, JSON/CSV round-trippable Python with no QGIS dependency: add,
  rename, reorder and remove domain networks, asset groups and asset types.
  There's no dialog for it yet (see below) - for now it's edited through
  that module's own API, or by hand-editing the `AssetGroups`/`AssetTypes`
  tables QGIS already lets you open and edit like any other layer.
- **Associations Panel** (Plugins menu): select a feature on any network
  layer to see what contains it, what it contains, what it's attached to
  (or what's attached to it), and what it's explicitly connected to. Pick an
  association type and click two features on the map to add a containment,
  attachment or connectivity association; select one in the list and
  **Remove** to delete it. Works on whichever utility network's layers are
  already loaded in the project - it doesn't need to have been created in
  the current session.
- **Validate Topology** (Plugins menu): builds a connectivity graph from
  geometric coincidence (shared endpoints) plus explicit connectivity
  associations, and lists point features with no connection at all and
  lines with a fully dangling end. These are reported as warnings, not
  errors - a feature flagged here may simply not be finished yet. Tracks
  which areas have been edited since the last check (section 4's "dirty
  areas") and clears that each time you validate.
- **Terminal Configurations** (Plugins menu): name a configuration, give it
  terminals (e.g. a transformer's **High Side**/**Low Side**), and the valid
  paths between them, each with a direction (one-way **upstream to
  downstream**, or **bidirectional**). Assign a configuration to an asset
  type by setting its `terminal_config_id` in the `AssetTypes` table - the
  same way the rest of the taxonomy is edited, with a dropdown of every
  configuration you've defined. Every feature of that asset type then has
  those terminals. When the **Associations Panel** adds a connectivity
  association and either feature's asset type has terminals, it asks which
  terminal on that side the connection actually uses, and saves the choice
  on the association (`from_terminal`/`to_terminal`); a feature with no
  terminal configuration is skipped, exactly as before this phase.
- **Rules Manager** (Plugins menu), two tabs:
  - **Network Rules**: which (domain, class, asset group, asset type) may
    connect, contain, or attach to which other one - either end can leave
    the group/type blank to mean "any". With no enabled rule of a given
    type defined at all, nothing of that type is restricted (so adding your
    first containment rule doesn't suddenly require one for every existing
    connectivity association too). Adding a connectivity association in the
    **Associations Panel** now checks it against these; **Validate
    Topology** checks every actual connection (coincident or explicit)
    against them too, flagging one nothing permits as an **error**, not a
    warning - unlike an unfinished edit, it's already wrong.
  - **Attribute Rules**: a field must satisfy a QGIS expression
    (**constraint**) or gets recomputed from one (**calculation**), scoped
    to a domain/class and optionally one asset group/type. These aren't a
    separate engine this plugin runs itself - a constraint becomes a real
    field constraint expression on the layer (QGIS's own form validation
    blocks a bad save); a calculation becomes a real default-value
    expression with "apply on update" (QGIS recomputes it on every edit).
    Several scoped rules can share one field without fighting over it: each
    is guarded to its own asset group/type so an out-of-scope feature skips
    it automatically.
  - Enable/disable either kind without deleting it; **Export…**/**Import…**
    the whole rule set as JSON.
- **Find Subnetworks** (Plugins menu): define a **Tier** per domain network
  (e.g. **Transmission**/**Distribution**, with a rank - higher is further
  upstream), then a **Subnetwork** within it, rooted at one or more
  **controller** features (click **Add Controller** then click the map).
  **Update** traces everything connected to the controllers - coincident or
  explicit, the same engine Validate Topology uses - and writes the result's
  total feature count and line length onto the subnetwork, plus its traced
  line extent onto the tier's domain `SubnetLine` layer (one feature per
  subnetwork, replaced in place on the next update, never duplicated). A
  subnetwork starts, and stays, "dirty" until its next update; adding or
  removing a controller marks it dirty again.

## Known limitations of this phase

- Network and Attribute Rules are typed by hand (domain/class/asset group/
  type as plain text in the Rules Manager's Add/Edit forms) - there's no
  live picker fed from the actual classification yet, so a typo just means
  the rule silently never matches anything. Tiers' domain network is typed
  by hand the same way.
- A subnetwork's summary is a feature count and total line length only -
  no "function summaries" (count/sum/average/min/max on an arbitrary
  numeric field) yet; that's part of the Tracing Framework, a later phase,
  which this phase's trace also doesn't yet expose barriers, filters, or
  any of the other trace options from - it's the one fixed "everything
  connected to the controller(s)" trace a subnetwork update needs.
- No "activate a subnetwork for display" (filtering what's shown on the
  map to just this subnetwork); that's a Visualization-phase concern.
- Choosing a terminal is a dropdown prompt, not true on-map snapping to a
  terminal's own position (the spec's "visual terminal editing"). There's
  also no flow-direction computation yet that actually *uses* a
  configuration's declared directions - that's for the Tracing phase to
  build on top of `TerminalConfiguration.direction_from_to()`.
- The cascading dropdown widget setup is applied to the in-memory layer
  objects when the network is created and added to the current project; it's
  stored with your project (`.qgz`/`.qgs`) once you save it, but isn't yet
  re-applied automatically if you open the same GeoPackage fresh in a new,
  unrelated project.
- PostGIS and SQL Server are implemented with the same code path as
  GeoPackage (`QgsVectorLayerExporter`, provider keys `postgres`/`mssql`),
  but only GeoPackage has been exercised against a real database so far -
  there's no PostgreSQL or SQL Server server in this development environment
  to test against yet.
- Associations reference features by table name + feature id, not a
  stable global id - fine for a single GeoPackage/PostGIS/SQL Server table
  with auto-incrementing keys (the normal case), but a feature id reused
  after a row is deleted and the table vacuumed would point an old
  association at the wrong feature.
- No dedicated Classification Manager dialog, Advanced Tracing Framework,
  or any of the later sections of the original spec yet. Those are later
  phases.

## Development

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
& "C:\Program Files\QGIS 4.2.3\bin\python-qgis.bat" -m unittest discover -s tests -v
```

Install from source: copy `utility_network_manager/` into your QGIS profile's
`python/plugins` folder and enable it in the Plugin Manager.
