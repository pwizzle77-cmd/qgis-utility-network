"""Small shared helpers."""

from qgis.PyQt.QtCore import QCoreApplication


def tr(text: str) -> str:
    return QCoreApplication.translate("UtilityNetworkManager", text)
