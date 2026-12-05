# QGIS Utility Network Manager (QUN Manager)

ArcGIS Utility Network concepts for QGIS - domain networks, asset groups/types,
associations, topology, rules and tracing - over a schema in GeoPackage, PostGIS
or SQL Server.

This is a large build, done in phases. Current status: **0.16.2. Open an
existing network, a fuller starter catalog whose rules stay off until you
turn one on, and a Run A Trace window that stays open so you can click the
map.** Still experimental. That sits on Phase 16, Run A Trace in the
Processing Toolbox and the plugin's own named toolbar (0.16.1), on top of
Phase 1's schema, Phase 2's Associations Framework / Network
Topology Engine, Phase 3's Terminals, Phase 4's Rules Engine, Phase 5's
Tiers, Subnetworks & Controllers, Phase 6's Advanced Tracing Framework,
Phase 7's Feature Templates, Phase 8's Visualization (classification
symbology and an associations overlay), Phase 9's Classification
Manager, Phase 10's Processing Toolbox, Phase 11's live classification
pickers, Phase 12's automatic classification-dropdown repair on reopen,
Phase 13's Subnetwork updates rebuilt on the Tracing Framework, Phase
14's Feature Templates default-attributes editor, and Phase 15's
Classification Manager usage check.**

## What works now

Every action below lives on the Plugins > Utility Network Manager menu
and, as of Phase 16, as its own toolbar button too. Each button has its
own icon. The toolbar is
the plugin's own ("Utility Network Manager", object name
`UtilityNetworkManagerToolBar`), not QGIS's generic shared Plugins
toolbar - a ribbon-style UI that lets you assign named toolbars to custom
tabs (checked against one built from a "Customize Ribbon" feature) sees
and can assign it by that name, the same way it already does for any
other plugin with its own toolbar.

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
    Rules below), `Tiers`/`Subnetworks` tables (see Tiers below), and a
    `FeatureTemplates` table (see Feature Templates below)
  - every layer's `assetgroup`/`assettype` fields wired as cascading
    dropdowns against those lookup tables (Asset Type only offers the types
    of whichever Asset Group is currently chosen)
- The classification model (`utility_network_manager/config/classification.py`)
  is plain, JSON/CSV round-trippable Python with no QGIS dependency: add,
  rename, reorder and remove domain networks, asset groups and asset types.
  **Classification Manager** (Plugins menu, see below) edits an existing
  network's asset groups/types through it; adding or removing a whole
  domain network is still done by hand-editing the model directly, or by
  creating a new one with Create New Utility Network.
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
- **Rules Manager** (Plugins menu), two tabs. Domain/class/asset group/
  asset type on both forms are picked from the live classification
  (cascading combo boxes fed from the AssetGroups/AssetTypes tables, see
  Phase 11 below), not typed by hand:
  - **Network Rules**: which (domain, class, asset group, asset type) may
    connect, contain, or attach to which other one - either end can leave
    the group/type as "(any)". With no enabled rule of a given
    type defined at all, nothing of that type is restricted (so adding your
    first containment rule doesn't suddenly require one for every existing
    connectivity association too). Adding a connectivity association in the
    **Associations Panel** now checks it against these; **Validate
    Topology** checks every actual connection (coincident or explicit)
    against them too, flagging one nothing permits as an **error**, not a
    warning - unlike an unfinished edit, it's already wrong.
  - **Attribute Rules**: a field must satisfy a QGIS expression
    (**constraint**) or gets recomputed from one (**calculation**), scoped
    to a domain/class and optionally one asset group/type (the field
    itself is also picked, from the chosen class's real fields). These
    aren't a separate engine this plugin runs itself - a constraint becomes a real
    field constraint expression on the layer (QGIS's own form validation
    blocks a bad save); a calculation becomes a real default-value
    expression with "apply on update" (QGIS recomputes it on every edit).
    Several scoped rules can share one field without fighting over it: each
    is guarded to its own asset group/type so an out-of-scope feature skips
    it automatically.
  - Enable/disable either kind without deleting it; **Export…**/**Import…**
    the whole rule set as JSON.
- **Find Subnetworks** (Plugins menu): define a **Tier** per domain network
  (picked from the live classification, same as Rules - see Phase 11
  below; e.g. **Transmission**/**Distribution**, with a rank - higher is
  further upstream), then a **Subnetwork** within it, rooted at one or more
  **controller** features and, optionally, one or more **barrier** features
  (click **Add Controller**/**Add Barrier**, then click the map for either).
  **Update** runs the same Connected trace **Run A Trace** does (Phase 6's
  `tracing.run_trace()` - a subnetwork's own update isn't a separate, fixed
  trace anymore, see Phase 13 below), bounded by any barriers, and writes
  the result's total feature count and line length onto the subnetwork,
  plus its traced line extent onto the tier's domain `SubnetLine` layer
  (one feature per subnetwork, replaced in place on the next update, never
  duplicated). A subnetwork starts, and stays, "dirty" until its next
  update; adding or removing a controller or barrier marks it dirty again.
- **Run A Trace** (Plugins menu): pick a trace type - **Connected** (every-
  thing reachable), **Isolation** (the same, meant to be bounded by
  barriers - see below), **Upstream**/**Downstream** (follows the flow
  direction declared on a connectivity association's terminals, passing
  through freely wherever that isn't known - a coincident connection, or
  no terminal recorded), or **Shortest Path** (between exactly two starting
  points) - add one or more starting points (click the map), optionally
  one or more **barriers** (also click the map: the trace reaches a
  barrier feature but doesn't trace past it) and a filter expression (a
  feature failing it is skipped entirely), then **Run Trace**. The result
  is selected on the map, layer by layer. **Function Summary** then
  computes count/sum/min/max/average on one field of one table, over the
  last trace's result.
- **Feature Templates** (Plugins menu): save a named template - a network
  class, an asset group/type (picked from the live classification,
  cascading from the class you choose), and default attribute values (a
  real **Add Row**/**Remove Row** table, the field itself picked per row
  from that class's real fields - see Phase 14 below) - then either
  **New Feature** (click the map to place a brand-new point feature from
  it, with its classification and defaults already set) or **Apply To
  Selected Feature** (click to pick an existing feature of that same
  network class, any geometry type, and stamp the template's
  classification and defaults onto it). Not a replacement for an
  Attribute Rule's calculation (Phase 4): a rule keeps a field correct on
  every edit, forever; a template is a one-off stamp applied only when
  you ask for it.
- **Apply Classification Symbology** (Plugins menu): colors every network
  layer by a categorized renderer keyed on *both* asset group and asset
  type together (asset type codes repeat across groups - see Phase 4's
  README note - so keying on type alone would paint two different asset
  types the same color), with a distinct color per asset type, a label of
  `"<asset group> / <asset type>"`, and a grey "Unclassified" category for
  a feature with no asset group/type set yet. One click, re-run any time.
- **Show Associations** (Plugins menu, a toggle): draws a dashed connector
  line between each association's two features on the map, color-coded by
  type - blue for connectivity, green for containment, orange for
  attachment. The only way to actually see a non-coincident connectivity
  association (by design, it has no shared geometry to look at); for
  containment/attachment it draws one whether or not the two features
  happen to be coincident, the same as ArcGIS Utility Network's own
  associations layer.
- **Classification Manager** (Plugins menu): pick a domain/class (every
  one with real layers, even one with no asset group yet), then Add,
  Rename or Remove its asset groups and, within a group, its asset types
  - no more hand-editing the `AssetGroups`/`AssetTypes` tables to do it.
  Saves immediately, every time, by fully rewriting both tables from the
  in-memory classification - safe, because every dropdown that reads them
  filters by field value (domain/class/code), not by a table row's own
  feature id, and because a type's already-assigned Terminal Configuration
  (Phase 3) is preserved by asset type code across the rewrite, not lost
  on an unrelated edit. **Export CSV…**/**Import CSV…** round-trip the
  whole thing through a spreadsheet; importing merges in by domain/class,
  so reimporting a spreadsheet with only one domain's rows touches only
  that domain, leaving every other domain/class as it was. Adding or
  removing a whole domain network is still Create New Utility Network's
  job, not this dialog's - doing that here without also dropping or
  creating its tables would just orphan every dropdown that points at it.
  **Remove** (group or type) now says how many real features currently
  use it right in the confirmation prompt - "3 feature(s) currently use
  it and will be left with a dangling classification", or "No feature
  currently uses it" - instead of a generic warning that didn't say
  whether removing it was actually safe (see Phase 15 below).
- **Processing Toolbox**: two algorithms under "Utility Network Manager"
  (search the Processing Toolbox panel, or `qgis:` / the Python console's
  `processing.run("utility_network_manager:...", {...})`):
  - **Create Utility Network (GeoPackage)** - the same schema-building
    code as Create New Utility Network, driven entirely by parameters
    (domain networks, CRS, output path) instead of a wizard, so it can run
    unattended or as a step in the Graphical Modeler. GeoPackage only;
    PostGIS/SQL Server still need the dialog.
  - **Validate Network Topology** - the same structural check as Validate
    Topology, over whichever layers and Associations table you pass it,
    outputting one point feature per issue (at the flagged feature's own
    location, with severity/message/table/fid as attributes) instead of a
    list in a dialog - view it, style it, filter it, or feed it into
    another algorithm. Doesn't check Network/Attribute Rules (that needs
    the classification tables and rule set too); use the dialog for that.
  - **Run A Trace** - the same trace as the Run A Trace dialog (Connected,
    Isolation, Upstream, Downstream, Shortest Path). Starting points and
    barriers are each a layer plus a comma-separated feature ID list, not
    a map click or a layer selection (a selection is one layer-wide
    property, so starting points and barriers couldn't both come from the
    same layer that way - two separate fid lists can). Outputs one point
    feature per traced feature with its table/fid, whether it was a
    barrier, and - Shortest Path only - its order along the path.
- **Live classification pickers**: the Rules Manager's two forms, Feature
  Templates' form, and Find Subnetworks' Add Tier all pick domain/class/
  asset group/asset type from the live classification (``ui/
  classification_picker.py``'s cascading combo boxes, fed from the
  AssetGroups/AssetTypes tables) instead of hand-typed text - a typo can
  no longer make a rule silently match nothing. Attribute Rules also pick
  the field itself from the chosen class's real fields. Editing a rule or
  template whose saved group/type/field has since been renamed or removed
  in the Classification Manager keeps that exact value (shown as e.g.
  "(unknown group 7)" for a Feature Template's now-meaningless code)
  instead of silently swapping it for whatever the picker would otherwise
  default to - the whole point of this phase is to stop typos from being
  silently accepted, not to silently destroy a value nobody touched.
- **Reapply classification dropdowns on reopen**: fixes a real bug found
  while deepening this - a `ValueRelation` dropdown (every layer's
  assetgroup/assettype, AssetTypes' own terminal_config_id) points at its
  target lookup table by that *layer object*'s own QGIS-assigned id, not
  by its GeoPackage table name, and that wiring is saved with a project,
  not with the GeoPackage itself. Open the same GeoPackage fresh in a
  new, unrelated project (without the saved `.qgz`/`.qgs`) and every
  feature's classification field silently reverted to plain integer
  entry. Now re-applied automatically whenever a project finishes
  loading (`schema.configure_all_widgets()`, hooked to `QgsProject`'s own
  `readProject` signal), plus a **Reapply Classification Dropdowns**
  action (Plugins menu) for when layers are added to a project without a
  full reload - e.g. dragged in from the Browser panel one at a time.
- **Subnetwork updates on the Tracing Framework**: Find Subnetworks'
  **Update** is rebuilt on top of Phase 6's `tracing.run_trace()` instead
  of its own fixed BFS - `core/subnetworks.py` used to duplicate that
  logic before the Tracing Framework existed to generalize it. A
  subnetwork can now have **Barriers** too (its own list, click the map,
  right next to Controllers): Update stops at a barrier instead of
  tracing past it, the same as **Run A Trace**. Barriers persist with the
  subnetwork (a new `barriers_json` column) and round-trip through JSON
  the same way controllers already did. `trace_from_controllers()` stays
  as a thin wrapper for anything that only wants a plain reachability set.
- **Feature Templates' default attributes editor**: **Add Row**/
  **Remove Row** replaces the old hand-typed `field=value` list, with
  the field itself picked per row from the chosen network class's real
  fields (not `assetgroup`/`assettype` - those already have their own
  pickers above). Switching the template's network class clears every
  row, since a different class's fields don't apply; editing a template
  whose saved field has since stopped existing on that layer keeps it as
  a fallback entry (same "don't silently destroy an untouched value"
  rule as every other picker since Phase 11) rather than dropping it.
- **Classification Manager usage check**: `core/classification.py`
  gains `count_features_using_group()`/`count_features_using_type()` -
  queries the class's own layer directly for its actual `assetgroup`/
  `assettype` attribute values, not a stored count, so it's always
  current. `core/terminals.py` also gains `table_name_for()`, the
  inverse of its own `domain_and_class_of_table()` (needed to find that
  layer from a domain/class pair), de-duplicating a private copy the
  Rules Manager's Attribute Rule form already had of the same mapping.
- **Every action on the toolbar, not just the menu**: fixes a real bug -
  `unload()` was already calling `iface.removeToolBarIcon()` for every
  action, cleaning up a toolbar icon `initGui()` had never actually
  created, so every action was silently missing from the toolbar since
  the plugin's first release. `_add_action()` now calls the matching
  `iface.addToolBarIcon()` too - superseded a patch-release later (see
  0.16.1 below) by giving the plugin its own toolbar outright, rather
  than adding to QGIS's generic shared one.
- **The plugin's own toolbar (0.16.1)**: `initGui()` now calls
  `iface.addToolBar()` to create a toolbar named "Utility Network
  Manager" (object name `UtilityNetworkManagerToolBar`) and adds every
  action to that, instead of the generic shared "Plugins Toolbar"
  `addToolBarIcon()` would use. Found live: a ribbon-style UI's
  "Customize Ribbon" feature lists toolbars by their own name so they can
  be assigned to a custom tab, and the shared generic toolbar only ever
  listed as itself - "Plugins Toolbar" - with every plugin using it
  lumped together and no way to single this one out. Every other plugin
  with its own dedicated toolbar (there, not written by this build)
  already showed up by name; this plugin didn't, because it didn't have
  one of its own yet.

## Known limitations of this phase

- Every action's toolbar button shares the one plugin icon - fine for
  the menu, where the text label carries it, but on the toolbar only the
  hover tooltip tells two buttons apart. Twelve distinct icons would be
  a real design effort, not a code change, so it's not done here.
- Run A Trace's Starting/Barrier Feature IDs aren't checked against the
  layer before running - a typo'd fid that doesn't exist is silently
  included in the output with no geometry, rather than rejected up front.
- The usage check only informs, it doesn't block - **Remove** still
  removes the group/type even when features use it, same as before;
  the prompt now just tells you the real count instead of a generic
  "may leave a dangling classification". It also only counts features
  of that one class's own layer - a Network Rule, Attribute Rule or
  Feature Template that references the group/type by name isn't
  checked, and would keep referring to a name that no longer exists.
- A default row's value is still a plain text cell with no live type
  checking - it's only coerced to the field's real type (int/double/bool/
  text) when the template is actually applied (`core/templates.py`'s own
  job, unchanged this phase). Two rows picking the same field aren't
  prevented either; whichever one happens to come last silently wins,
  the same as a Python dict built from them would.
- A subnetwork's barrier shares the exact same coincidence-clique caveat
  documented for **Run A Trace** in Phase 6: it cuts the update's trace
  only at a point where it's the only barrier present, same mechanism,
  same limits.
- The automatic re-wiring only fires on `QgsProject`'s `readProject`
  signal (opening a project) - adding a utility network's layers to an
  already-open project one at a time with no project load at all (e.g.
  from the Python console, or a script, rather than the Browser panel or
  reopening a project) still needs the manual **Reapply Classification
  Dropdowns** action afterward.
- **New Feature** only places a point feature; a line or polygon template
  is for **Apply To Selected Feature** only, onto one you drew with QGIS's
  own editing tools first - there's no "digitize a line from a template"
  tool yet.
- Still no "activate a subnetwork/trace result for display" (filtering
  what's shown on the map rather than just selecting it) - this phase
  covers symbology and the associations overlay, not that.
- Symbology and the associations overlay are both one-shot: re-run Apply
  Classification Symbology after editing the classification (it doesn't
  watch for changes), and the overlay (being plain ``QgsRubberBand``s, not
  a layer) isn't saved with the project and needs re-toggling after a
  reopen, nor does it refresh itself when you add/remove an association -
  toggle it off and on again to see the current set.
- No non-geographic schematic "network diagram" (laying a trace result out
  in diagram space, detached from real coordinates) - this phase works
  directly on the real map; that piece of the spec's section 9 isn't
  built.
- Choosing a terminal when adding a connectivity association is still a
  dropdown prompt, not true on-map snapping to a terminal's own position
  (the spec's "visual terminal editing").
- Upstream/Downstream only restricts a trace where the connecting
  association actually recorded both sides' terminals *and* exactly one of
  those terminals is marked upstream; a coincident connection, an
  association with no terminal choice, or terminals that don't resolve to
  one upstream/one downstream side, are all passed through in either
  direction - so a trace with no terminals configured anywhere behaves
  like a Connected trace, same as before this phase.
- The coincidence graph treats every feature sharing a vertex as mutually
  adjacent (needed so e.g. three pipes meeting with no device between them
  still read as connected) - so without an explicit barrier, a trace can
  hop directly from one line to another at a junction without passing
  through whatever device sits there. A barrier placed on that device
  does force the trace through it (and no further), which is what fixing
  this for barriers specifically required.
- A trace, and its function summary, are read-only and one-off - neither
  is saved, unlike a Subnetwork.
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
- Reordering asset groups/types (the model's own `reorder_asset_groups`/
  `reorder_asset_types`) isn't exposed in the Classification Manager, and
  wouldn't visibly change anything if it were: every dropdown it feeds is
  already set to sort alphabetically (`OrderByValue: True`, `schema.py`'s
  `configure_classification_widgets`), regardless of row order.
- No Classification Manager support for adding, renaming or removing a
  whole domain network (see its own module's docstring for why).
- Three algorithms now (creating a network, checking its topology,
  running a trace), all naturally parameter-driven even where the dialog
  version needs a map click - a trace's starting points/barriers just
  needed a different way to name a feature (a fid list) than the dialog
  uses (clicking it). Adding an association, assigning a controller, and
  applying a template are different: naming the *two* features an
  association joins, or exactly where a brand-new point feature goes, has
  no parameter-only equivalent that isn't just as fiddly as clicking the
  map, so those stay dialogs.
- No algorithm checks Network/Attribute Rules, updates a subnetwork, or
  applies symbology/templates - those could become algorithms too, just
  not built yet.
- Section 12 of the original spec (the rest of the user-experience/
  polish goals) isn't tracked as its own phase - it's been folded into
  every phase's own work throughout, rather than saved for last.

## Development

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
& "C:\Program Files\QGIS 4.2.3\bin\python-qgis.bat" -m unittest discover -s tests -v
```

Install from source: copy `utility_network_manager/` into your QGIS profile's
`python/plugins` folder and enable it in the Plugin Manager.
