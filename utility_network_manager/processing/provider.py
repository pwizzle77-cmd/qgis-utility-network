"""Registers the plugin's Processing algorithms under their own group in
the Processing Toolbox."""

from pathlib import Path

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from .create_network_algorithm import CreateUtilityNetworkAlgorithm
from .run_trace_algorithm import RunATraceAlgorithm
from .validate_topology_algorithm import ValidateTopologyAlgorithm

PLUGIN_DIR = Path(__file__).resolve().parent.parent


class UtilityNetworkProcessingProvider(QgsProcessingProvider):
    def id(self):
        return "utility_network_manager"

    def name(self):
        return "Utility Network Manager"

    def icon(self):
        return QIcon(str(PLUGIN_DIR / "resources" / "icons" / "icon.svg"))

    def loadAlgorithms(self):
        self.addAlgorithm(CreateUtilityNetworkAlgorithm())
        self.addAlgorithm(ValidateTopologyAlgorithm())
        self.addAlgorithm(RunATraceAlgorithm())
