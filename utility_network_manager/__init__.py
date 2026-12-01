"""QGIS Utility Network Manager (QUN Manager): ArcGIS Utility Network
concepts - domain networks, asset groups/types, associations, topology
and tracing - over a schema in GeoPackage, PostGIS or SQL Server.
"""


def classFactory(iface):  # noqa: N802 (QGIS API name)
    from .plugin import UtilityNetworkPlugin

    return UtilityNetworkPlugin(iface)
