"""Open a utility network that already exists.

A GeoPackage is the file itself. PostGIS and SQL Server use a connection
saved in the QGIS Browser, plus the schema the tables live in. Only tables
whose names belong to the network are loaded.
"""

from __future__ import annotations

import os

from .session import is_network_layer_name


def connection_names(provider_key: str) -> list[str]:
    """Names of the connections QGIS has saved for ``provider_key``."""
    found = _metadata(provider_key).connections() or {}
    if isinstance(found, dict):
        return sorted(str(name) for name in found)
    return sorted(str(name) for name in found)


def open_network(provider_key: str, connection: str, schema: str = "") -> dict:
    """``{table_name: QgsVectorLayer}`` for the network tables on ``connection``.

    ``connection`` is a GeoPackage path when ``provider_key`` is ``"ogr"``,
    and a saved connection name for ``"postgres"`` or ``"mssql"``. ``schema``
    is the database schema (``public``, ``dbo``, ...); a GeoPackage ignores it.
    """
    from qgis.core import QgsAbstractDatabaseProviderConnection, QgsVectorLayer

    connection = (connection or "").strip()
    if not connection:
        raise ValueError("Choose a GeoPackage file or a database connection.")
    if provider_key == "ogr" and not os.path.isfile(connection):
        raise RuntimeError(f"GeoPackage not found: {connection}")
    metadata = _metadata(provider_key)
    if provider_key == "ogr":
        conn = metadata.createConnection(connection, {})
    else:
        conn = metadata.createConnection(connection)
    if conn is None:
        raise RuntimeError(f"Could not open {connection}.")
    flags = (QgsAbstractDatabaseProviderConnection.TableFlag.Aspatial
             | QgsAbstractDatabaseProviderConnection.TableFlag.Vector)
    tables = conn.tables(schema or "", int(flags))
    layers = {}
    for table in tables:
        name = table.tableName()
        if not name or not is_network_layer_name(name):
            continue
        uri = conn.tableUri(table.schema() or schema or "", name)
        if provider_key == "ogr" and "layername=" not in uri.lower():
            uri = f"{connection}|layername={name}"
        layer = QgsVectorLayer(uri, name, provider_key)
        if not layer.isValid():
            message = layer.error().message() if layer.error() is not None else ""
            raise RuntimeError(f"Could not open {name}. {message}".strip())
        layers[name] = layer
    return layers


def _metadata(provider_key: str):
    from qgis.core import QgsProviderRegistry
    metadata = QgsProviderRegistry.instance().providerMetadata(provider_key)
    if metadata is None:
        raise RuntimeError(f"QGIS has no {provider_key} data provider.")
    return metadata
