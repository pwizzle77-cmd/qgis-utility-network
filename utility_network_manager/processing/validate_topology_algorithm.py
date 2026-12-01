"""Validate Network Topology: the scriptable/batch equivalent of the
Validate Topology dialog (``ui/topology_dialog.py``) - same
``core.topology.validate_topology()`` underneath, outputting one point
feature per issue instead of a list in a dialog, so it can be viewed,
styled or filtered like any other layer, or chained in the Modeler.
"""

from qgis.core import (
    QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsProcessing,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterDistance,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterMultipleLayers,
    QgsProcessingParameterVectorLayer, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QMetaType

from ..core.topology import connection_points, validate_topology


class ValidateTopologyAlgorithm(QgsProcessingAlgorithm):
    LAYERS = "LAYERS"
    ASSOCIATIONS = "ASSOCIATIONS"
    TOLERANCE = "TOLERANCE"
    OUTPUT = "OUTPUT"

    def createInstance(self):
        return ValidateTopologyAlgorithm()

    def name(self):
        return "validate_topology"

    def displayName(self):
        return "Validate Network Topology"

    def group(self):
        return "Utility Network Manager"

    def groupId(self):
        return "utility_network_manager"

    def shortHelpString(self):
        return ("Checks a utility network's spatial layers for a point feature with no "
               "connection at all and a line with a dangling end, from geometric "
               "coincidence plus any explicit (non-coincident) connectivity association. "
               "Outputs one point feature per issue, at the flagged feature's own "
               "location, with its severity and message as attributes. Doesn't check "
               "Network/Attribute Rules - that needs the rule set and classification "
               "tables too; use the Validate Topology dialog for that.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterMultipleLayers(
            self.LAYERS, "Network layers to check", layerType=QgsProcessing.SourceType.TypeVectorAnyGeometry))
        self.addParameter(QgsProcessingParameterVectorLayer(self.ASSOCIATIONS, "Associations table"))
        self.addParameter(QgsProcessingParameterDistance(
            self.TOLERANCE, "Coincidence tolerance", defaultValue=0.0, minValue=0.0,
            parentParameterName=self.LAYERS))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Topology issues"))

    def processAlgorithm(self, parameters, context, feedback):
        layers = self.parameterAsLayerList(parameters, self.LAYERS, context)
        if not layers:
            raise QgsProcessingException("At least one network layer is required.")
        associations_layer = self.parameterAsVectorLayer(parameters, self.ASSOCIATIONS, context)
        tolerance = self.parameterAsDouble(parameters, self.TOLERANCE, context)
        layers_by_table = {layer.name(): layer for layer in layers}

        issues = validate_topology(layers_by_table, associations_layer, tolerance)

        fields = QgsFields()
        fields.append(QgsField("severity", QMetaType.Type.QString))
        fields.append(QgsField("message", QMetaType.Type.QString))
        fields.append(QgsField("table", QMetaType.Type.QString))
        fields.append(QgsField("fid", QMetaType.Type.Int))
        sink, dest_id = self.parameterAsSink(
            parameters, self.OUTPUT, context, fields, QgsWkbTypes.Type.Point, layers[0].crs())

        for issue in issues:
            if feedback.isCanceled():
                break
            feature = QgsFeature(fields)
            layer = layers_by_table.get(issue["table"])
            source_feature = layer.getFeature(issue["fid"]) if layer is not None else None
            if source_feature is not None and source_feature.isValid() and source_feature.hasGeometry():
                points = connection_points(source_feature.geometry())
                if points:
                    feature.setGeometry(QgsGeometry.fromPointXY(points[0]))
            feature.setAttributes([issue["severity"], issue["message"], issue["table"], issue["fid"]])
            sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert)

        feedback.pushInfo(f"{len(issues)} issue(s) found.")
        return {self.OUTPUT: dest_id}
