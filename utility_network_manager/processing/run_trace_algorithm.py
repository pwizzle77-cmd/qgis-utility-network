"""Run A Trace: the scriptable/batch equivalent of the Run A Trace dialog
(``ui/trace_dialog.py``) - same ``core.tracing.run_trace()`` underneath.
Starting points and barriers are given as a layer plus a comma-separated
list of feature ids, not the layer's current selection: a selection is a
single, layer-wide property, so starting points and barriers couldn't
both come from the same layer that way - two different fid lists can.
"""

from qgis.core import (
    QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsProcessing,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterDistance,
    QgsProcessingParameterEnum, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterMultipleLayers, QgsProcessingParameterString,
    QgsProcessingParameterVectorLayer, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QMetaType

from ..core.session import conducting_layers
from ..core.terminals import domain_and_class_of_table
from ..core.topology import connection_points
from ..core.tracing import OFFERED_TRACE_TYPES, TraceConfig, TraceError, run_trace


def _parse_fids(text: str):
    return [int(part.strip()) for part in text.split(",") if part.strip()]


class RunATraceAlgorithm(QgsProcessingAlgorithm):
    LAYERS = "LAYERS"
    ASSOCIATIONS = "ASSOCIATIONS"
    TRACE_TYPE = "TRACE_TYPE"
    STARTING_LAYER = "STARTING_LAYER"
    STARTING_FIDS = "STARTING_FIDS"
    BARRIER_LAYER = "BARRIER_LAYER"
    BARRIER_FIDS = "BARRIER_FIDS"
    FILTER_EXPRESSION = "FILTER_EXPRESSION"
    TOLERANCE = "TOLERANCE"
    ASSET_TYPES = "ASSET_TYPES"
    TERMINAL_CONFIGS = "TERMINAL_CONFIGS"
    OUTPUT = "OUTPUT"

    def createInstance(self):
        return RunATraceAlgorithm()

    def name(self):
        return "run_a_trace"

    def displayName(self):
        return "Run A Trace"

    def group(self):
        return "Utility Network Manager"

    def groupId(self):
        return "utility_network_manager"

    def shortHelpString(self):
        return ("The same trace as the Run A Trace dialog - connected, "
               "upstream, downstream or shortest_path - driven by parameters instead "
               "of map clicks. Starting points are the Starting Layer's features "
               "named in Starting Feature IDs (comma-separated); barriers, if given, "
               "the same way via the Barrier Layer/Barrier Feature IDs - a separate "
               "layer+id-list pair, not a selection, so both can come from the same "
               "layer. Outputs one point feature per traced feature, at its own "
               "location, with its table/fid, whether it was a barrier reached (not "
               "traced past), and - for shortest_path only - its order along the path.")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterMultipleLayers(
            self.LAYERS, "Network layers to trace", layerType=QgsProcessing.SourceType.TypeVectorAnyGeometry))
        self.addParameter(QgsProcessingParameterVectorLayer(self.ASSOCIATIONS, "Associations table"))
        self.addParameter(QgsProcessingParameterEnum(
            self.TRACE_TYPE, "Trace type", options=list(OFFERED_TRACE_TYPES), defaultValue=0))
        self.addParameter(QgsProcessingParameterVectorLayer(self.STARTING_LAYER, "Starting layer"))
        self.addParameter(QgsProcessingParameterString(
            self.STARTING_FIDS, "Starting feature IDs (comma-separated)"))
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.BARRIER_LAYER, "Barrier layer", optional=True))
        self.addParameter(QgsProcessingParameterString(
            self.BARRIER_FIDS, "Barrier feature IDs (comma-separated)", optional=True))
        self.addParameter(QgsProcessingParameterString(
            self.FILTER_EXPRESSION, "Filter expression", optional=True))
        self.addParameter(QgsProcessingParameterDistance(
            self.TOLERANCE, "Coincidence tolerance", defaultValue=0.0, minValue=0.0,
            parentParameterName=self.LAYERS))
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.ASSET_TYPES, "Asset types table (for upstream/downstream)", optional=True))
        self.addParameter(QgsProcessingParameterVectorLayer(
            self.TERMINAL_CONFIGS, "Terminal configurations table (for upstream/downstream)", optional=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, "Trace result"))

    def processAlgorithm(self, parameters, context, feedback):
        layers = self.parameterAsLayerList(parameters, self.LAYERS, context)
        if not layers:
            raise QgsProcessingException("At least one network layer is required.")
        associations_layer = self.parameterAsVectorLayer(parameters, self.ASSOCIATIONS, context)
        trace_type = OFFERED_TRACE_TYPES[self.parameterAsEnum(parameters, self.TRACE_TYPE, context)]

        starting_layer = self.parameterAsVectorLayer(parameters, self.STARTING_LAYER, context)
        starting_fids = _parse_fids(self.parameterAsString(parameters, self.STARTING_FIDS, context))
        if not starting_fids:
            raise QgsProcessingException("At least one starting feature ID is required.")
        starting_points = [(starting_layer.name(), fid) for fid in starting_fids]

        barrier_layer = self.parameterAsVectorLayer(parameters, self.BARRIER_LAYER, context)
        barrier_fids = _parse_fids(self.parameterAsString(parameters, self.BARRIER_FIDS, context) or "")
        barriers = [(barrier_layer.name(), fid) for fid in barrier_fids] if barrier_layer is not None else []

        filter_expression = self.parameterAsString(parameters, self.FILTER_EXPRESSION, context) or None
        tolerance = self.parameterAsDouble(parameters, self.TOLERANCE, context)
        asset_type_table = self.parameterAsVectorLayer(parameters, self.ASSET_TYPES, context)
        terminal_config_table = self.parameterAsVectorLayer(parameters, self.TERMINAL_CONFIGS, context)

        layers_by_table = {layer.name(): layer for layer in layers}
        parsed = domain_and_class_of_table(starting_layer.name())
        if parsed is not None:
            layers_by_table = conducting_layers(layers_by_table, parsed[0])
        trace_config = TraceConfig(trace_type, barriers=barriers, filter_expression=filter_expression)
        try:
            result = run_trace(layers_by_table, associations_layer, starting_points, trace_config,
                               tolerance, asset_type_table=asset_type_table,
                               terminal_config_table=terminal_config_table)
        except TraceError as err:
            raise QgsProcessingException(str(err))

        fields = QgsFields()
        fields.append(QgsField("table", QMetaType.Type.QString))
        fields.append(QgsField("fid", QMetaType.Type.Int))
        fields.append(QgsField("is_barrier", QMetaType.Type.Bool))
        fields.append(QgsField("path_order", QMetaType.Type.Int))
        sink, dest_id = self.parameterAsSink(
            parameters, self.OUTPUT, context, fields, QgsWkbTypes.Type.Point, layers[0].crs())

        path_order = {feature: index for index, feature in enumerate(result.path)} if result.path else {}
        for table_name, fid in result.features:
            if feedback.isCanceled():
                break
            layer = layers_by_table.get(table_name)
            source_feature = layer.getFeature(fid) if layer is not None else None
            feature = QgsFeature(fields)
            if source_feature is not None and source_feature.isValid() and source_feature.hasGeometry():
                points = connection_points(source_feature.geometry())
                if points:
                    feature.setGeometry(QgsGeometry.fromPointXY(points[0]))
            feature.setAttributes([
                table_name, fid, (table_name, fid) in trace_config.barriers,
                path_order.get((table_name, fid))])
            sink.addFeature(feature, QgsFeatureSink.Flag.FastInsert)

        message = f"{len(result.features)} feature(s) traced"
        if result.barriers_hit:
            message += f", {len(result.barriers_hit)} barrier(s) reached"
        feedback.pushInfo(message + ".")
        return {self.OUTPUT: dest_id}
