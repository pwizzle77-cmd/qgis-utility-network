"""QGIS Utility Network Manager plugin entry point."""

from pathlib import Path

from qgis.PyQt.QtGui import QAction, QIcon

from . import util

PLUGIN_DIR = Path(__file__).resolve().parent
MENU_NAME = "&Utility Network Manager"


class UtilityNetworkPlugin:
    """QGIS plugin entry point."""

    def __init__(self, iface):
        self.iface = iface
        self.actions = []

    def initGui(self):  # noqa: N802 (QGIS API name)
        icon = QIcon(str(PLUGIN_DIR / "resources" / "icons" / "icon.svg"))
        self.new_network_action = self._add_action(
            icon, util.tr("Create New Utility Network…"), self.create_new_network)

    def unload(self):
        for action in self.actions:
            self.iface.removePluginMenu(MENU_NAME, action)
            self.iface.removeToolBarIcon(action)

    def _add_action(self, icon, text, slot):
        action = QAction(icon, text, self.iface.mainWindow())
        action.triggered.connect(slot)
        self.iface.addPluginToMenu(MENU_NAME, action)
        self.actions.append(action)
        return action

    def create_new_network(self):
        from .ui.new_network_dialog import NewNetworkDialog
        NewNetworkDialog(self.iface).exec()
