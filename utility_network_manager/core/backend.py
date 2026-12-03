"""Where a utility network's tables live: GeoPackage, PostGIS or SQL Server.

Kept separate from QGIS: building the destination URI for a table is plain
string/URI work, testable without a running QGIS or database. Creating the
table itself (``create_layer`` in schema.py) is the only part that needs
PyQGIS, via ``QgsVectorLayerExporter``, which already knows how to create a
table on any of these three providers from a template layer's fields.
"""

from __future__ import annotations

from dataclasses import dataclass

GEOPACKAGE = "gpkg"
POSTGIS = "postgres"
SQL_SERVER = "mssql"
PROVIDER_KEY = {GEOPACKAGE: "ogr", POSTGIS: "postgres", SQL_SERVER: "mssql"}


@dataclass
class GeoPackageTarget:
    """A new or existing ``.gpkg`` file; every table is a layer inside it."""
    path: str
    kind: str = GEOPACKAGE

    def provider_key(self) -> str:
        return PROVIDER_KEY[self.kind]

    def table_uri(self, table_name: str, first_layer: bool) -> tuple[str, dict]:
        # The first layer creates the file; later ones must update it, or
        # QgsVectorLayerExporter would overwrite what's already there.
        options = {"driverName": "GPKG", "layerName": table_name}
        if not first_layer:
            options["update"] = True
        return self.path, options


@dataclass
class DatabaseTarget:
    """A PostGIS or SQL Server connection; every table is created in it."""
    kind: str  # POSTGIS or SQL_SERVER
    host: str
    database: str
    schema: str = "public"
    port: str | None = None
    user: str = ""
    password: str = ""
    service: str | None = None  # a connection service name, instead of host/port/user/password
    authcfg: str = ""  # a saved QGIS authentication config, when the password is not stored on the layer

    def provider_key(self) -> str:
        return PROVIDER_KEY[self.kind]

    def _uri(self):
        from qgis.core import QgsDataSourceUri
        uri = QgsDataSourceUri()
        if self.service:
            uri.setConnection(self.service, self.database, self.user, self.password)
        else:
            port = self.port or ("5432" if self.kind == POSTGIS else "1433")
            uri.setConnection(self.host, port, self.database, self.user, self.password)
        if self.authcfg:
            uri.setAuthConfigId(self.authcfg)
        return uri

    def table_uri(self, table_name: str, first_layer: bool) -> tuple[str, dict]:
        uri = self._uri()
        uri.setDataSource(self.schema, table_name, "geom")
        return uri.uri(False), {}

    def nonspatial_table_uri(self, table_name: str) -> tuple[str, dict]:
        uri = self._uri()
        uri.setDataSource(self.schema, table_name, None)
        return uri.uri(False), {}


def table_uri(target, table_name: str, first_layer: bool, spatial: bool = True):
    """``(uri, options)`` for ``table_name`` on ``target``, whatever kind it is."""
    if isinstance(target, GeoPackageTarget):
        return target.table_uri(table_name, first_layer)
    if not spatial:
        return target.nonspatial_table_uri(table_name)
    return target.table_uri(table_name, first_layer)
