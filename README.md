# QGIS Utility Network Manager (QUN Manager)

ArcGIS Utility Network concepts for QGIS - domain networks, asset groups/types,
associations, topology, rules and tracing - over a schema in GeoPackage, PostGIS
or SQL Server.

This is a large build, done in phases. Current status: **Phase 1, Core Data
Model & Schema Management.**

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
  - every layer's `assetgroup`/`assettype` fields wired as cascading
    dropdowns against those lookup tables (Asset Type only offers the types
    of whichever Asset Group is currently chosen)
- The classification model (`utility_network_manager/config/classification.py`)
  is plain, JSON/CSV round-trippable Python with no QGIS dependency: add,
  rename, reorder and remove domain networks, asset groups and asset types.
  There's no dialog for it yet (see below) - for now it's edited through
  that module's own API, or by hand-editing the `AssetGroups`/`AssetTypes`
  tables QGIS already lets you open and edit like any other layer.

## Known limitations of this phase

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
- No dedicated Classification Manager dialog, associations, topology, rules,
  tiers/subnetworks, tracing, or any of the later sections of the original
  spec yet. Those are later phases.

## Development

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
& "C:\Program Files\QGIS 4.2.3\bin\python-qgis.bat" -m unittest discover -s tests -v
```

Install from source: copy `utility_network_manager/` into your QGIS profile's
`python/plugins` folder and enable it in the Plugin Manager.
