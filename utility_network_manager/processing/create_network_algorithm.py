"""Create Utility Network: the scriptable/batch equivalent of the Create
New Utility Network dialog (``ui/new_network_dialog.py``) - same
``core.schema.create_utility_network()`` underneath, parameter-driven
instead of a wizard, so it can run unattended or chained in the Graphical
Modeler.
"""

from qgis.core import (
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs, QgsProcessingParameterFileDestination, QgsProcessingParameterString,
)

from ..config.classification import starter_classification
from ..core.backend import GeoPackageTarget
from ..core.schema import create_utility_network


class CreateUtilityNetworkAlgorithm(QgsProcessingAlgorithm):
    DOMAINS = "DOMAINS"
    INCLUDE_STRUCTURE = "INCLUDE_STRUCTURE"
    CRS = "CRS"
    OUTPUT = "OUTPUT"

    def createInstance(self):
        return CreateUtilityNetworkAlgorithm()

    def name(self):
        return "create_utility_network"

    def displayName(self):
        return "Create Utility Network (GeoPackage)"

    def group(self):
        return "Utility Network Manager"

    def groupId(self):
        return "utility_network_manager"

    def shortHelpString(self):
        return ("Creates a new utility network's schema in a GeoPackage: one Device, Line, "
               "Junction, Assembly and SubnetLine layer per domain network, the shared "
               "Structure layers, and every system/lookup table (Associations, Terminal "
               "Configurations, Network/Attribute Rules, Tiers, Subnetworks, Feature "
               "Templates) - each domain filled with a starter classification you can "
               "then edit with the Classification Manager. GeoPackage only here; use the "
               "Create New Utility Network dialog for PostGIS or SQL Server.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterString(
            self.DOMAINS, "Domain networks (comma-separated)", defaultValue="Electric"))
        self.addParameter(QgsProcessingParameterBoolean(
            self.INCLUDE_STRUCTURE, "Include the shared Structure network", defaultValue=True))
        self.addParameter(QgsProcessingParameterCrs(self.CRS, "CRS", defaultValue="EPSG:4326"))
        self.addParameter(QgsProcessingParameterFileDestination(
            self.OUTPUT, "Output GeoPackage", fileFilter="GeoPackage files (*.gpkg)"))

    def processAlgorithm(self, parameters, context, feedback):
        domains = [name.strip() for name in
                  self.parameterAsString(parameters, self.DOMAINS, context).split(",") if name.strip()]
        if not domains:
            raise QgsProcessingException("At least one domain network name is required.")
        include_structure = self.parameterAsBoolean(parameters, self.INCLUDE_STRUCTURE, context)
        crs = self.parameterAsCrs(parameters, self.CRS, context)
        output_path = self.parameterAsFileOutput(parameters, self.OUTPUT, context)

        classification = starter_classification(domains, include_structure=include_structure)
        layers = create_utility_network(GeoPackageTarget(output_path), classification, crs)
        feedback.pushInfo(f"Created {len(layers)} table(s) in {output_path}.")
        return {self.OUTPUT: output_path}
