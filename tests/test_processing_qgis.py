"""Run with QGIS Python: python-qgis.bat -m unittest discover -s tests -v"""
import importlib.util
import os
from pathlib import Path
import sys
import unittest

plugin_root = Path(__file__).resolve().parents[1] / "utility_network_manager"
spec = importlib.util.spec_from_file_location(
    "qun_under_test", plugin_root / "__init__.py", submodule_search_locations=[str(plugin_root)])
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)

from qgis.core import (
    QgsApplication, QgsFeature, QgsGeometry, QgsPointXY, QgsProcessingContext,
    QgsProcessingException, QgsProcessingFeedback, QgsVectorLayer,
)
from qun_under_test.processing.create_network_algorithm import CreateUtilityNetworkAlgorithm
from qun_under_test.processing.provider import UtilityNetworkProcessingProvider
from qun_under_test.processing.run_trace_algorithm import RunATraceAlgorithm
from qun_under_test.processing.validate_topology_algorithm import ValidateTopologyAlgorithm


def _add_point(layer, x, y):
    layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    layer.addFeature(feature)
    layer.commitChanges()


def _add_line(layer, points):
    layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in points]))
    layer.addFeature(feature)
    layer.commitChanges()


class ProcessingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], False)
        if QgsApplication.instance() is None:
            cls.app.initQgis()

    def setUp(self):
        self.context = QgsProcessingContext()
        self.feedback = QgsProcessingFeedback()

    def test_provider_registers_every_algorithm(self):
        provider = UtilityNetworkProcessingProvider()
        self.addCleanup(lambda: QgsApplication.processingRegistry().removeProvider(provider)
                        if provider in QgsApplication.processingRegistry().providers() else None)
        QgsApplication.processingRegistry().addProvider(provider)
        algorithm_ids = {a.id() for a in provider.algorithms()}
        self.assertEqual(algorithm_ids, {"utility_network_manager:create_utility_network",
                                        "utility_network_manager:validate_topology",
                                        "utility_network_manager:run_a_trace"})

    def test_create_network_builds_a_geopackage_with_requested_domains(self):
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        alg = CreateUtilityNetworkAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(
            {"DOMAINS": "Electric, Gas", "INCLUDE_STRUCTURE": True, "CRS": "EPSG:2238", "OUTPUT": path},
            self.context, self.feedback)
        self.assertEqual(result["OUTPUT"], path)
        self.assertTrue(os.path.exists(path))
        for name in ("Electric_Device", "Gas_Device", "StructureJunction", "AssetGroups"):
            layer = QgsVectorLayer(f"{path}|layername={name}", name, "ogr")
            self.assertTrue(layer.isValid(), name)

    def test_create_network_rejects_an_empty_domain_list(self):
        alg = CreateUtilityNetworkAlgorithm()
        alg.initAlgorithm({})
        with self.assertRaises(QgsProcessingException):
            alg.processAlgorithm(
                {"DOMAINS": "   ", "INCLUDE_STRUCTURE": True, "CRS": "EPSG:4326", "OUTPUT": "/tmp/x.gpkg"},
                self.context, self.feedback)

    def test_validate_topology_flags_an_isolated_point_as_a_point_feature(self):
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        create_alg = CreateUtilityNetworkAlgorithm()
        create_alg.initAlgorithm({})
        create_alg.processAlgorithm(
            {"DOMAINS": "Electric", "INCLUDE_STRUCTURE": False, "CRS": "EPSG:2238", "OUTPUT": path},
            self.context, self.feedback)

        device = QgsVectorLayer(f"{path}|layername=Electric_Device", "Electric_Device", "ogr")
        line = QgsVectorLayer(f"{path}|layername=Electric_Line", "Electric_Line", "ogr")
        assoc = QgsVectorLayer(f"{path}|layername=Associations", "Associations", "ogr")
        _add_point(device, 0, 0)

        alg = ValidateTopologyAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(
            {"LAYERS": [device, line], "ASSOCIATIONS": assoc, "TOLERANCE": 0.0, "OUTPUT": "memory:"},
            self.context, self.feedback)
        sink_layer = self.context.getMapLayer(result["OUTPUT"])
        self.assertEqual(sink_layer.featureCount(), 1)
        issue = next(sink_layer.getFeatures())
        self.assertEqual(issue["severity"], "warning")
        self.assertEqual(issue["table"], "Electric_Device")
        self.assertTrue(issue.hasGeometry())
        self.assertEqual(issue.geometry().asPoint(), QgsPointXY(0, 0))

    def test_validate_topology_with_no_issues_still_produces_an_empty_sink(self):
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        create_alg = CreateUtilityNetworkAlgorithm()
        create_alg.initAlgorithm({})
        create_alg.processAlgorithm(
            {"DOMAINS": "Electric", "INCLUDE_STRUCTURE": False, "CRS": "EPSG:2238", "OUTPUT": path},
            self.context, self.feedback)
        device = QgsVectorLayer(f"{path}|layername=Electric_Device", "Electric_Device", "ogr")
        assoc = QgsVectorLayer(f"{path}|layername=Associations", "Associations", "ogr")

        alg = ValidateTopologyAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(
            {"LAYERS": [device], "ASSOCIATIONS": assoc, "TOLERANCE": 0.0, "OUTPUT": "memory:"},
            self.context, self.feedback)
        sink_layer = self.context.getMapLayer(result["OUTPUT"])
        self.assertEqual(sink_layer.featureCount(), 0)

    def _build_feeder(self):
        """A -- line -- B -- line -- C, all Electric_Device/Electric_Line."""
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        create_alg = CreateUtilityNetworkAlgorithm()
        create_alg.initAlgorithm({})
        create_alg.processAlgorithm(
            {"DOMAINS": "Electric", "INCLUDE_STRUCTURE": False, "CRS": "EPSG:2238", "OUTPUT": path},
            self.context, self.feedback)
        device = QgsVectorLayer(f"{path}|layername=Electric_Device", "Electric_Device", "ogr")
        line = QgsVectorLayer(f"{path}|layername=Electric_Line", "Electric_Line", "ogr")
        assoc = QgsVectorLayer(f"{path}|layername=Associations", "Associations", "ogr")
        _add_point(device, 0, 0)  # fid 1
        _add_line(line, [(0, 0), (10, 0)])
        _add_point(device, 10, 0)  # fid 2
        _add_line(line, [(10, 0), (20, 0)])
        _add_point(device, 20, 0)  # fid 3
        return device, line, assoc

    def _trace_params(self, device, line, assoc, **overrides):
        params = {
            "LAYERS": [device, line], "ASSOCIATIONS": assoc, "TRACE_TYPE": 0,
            "STARTING_LAYER": device, "STARTING_FIDS": "1",
            "BARRIER_LAYER": None, "BARRIER_FIDS": None,
            "FILTER_EXPRESSION": None, "TOLERANCE": 0.0,
            "ASSET_TYPES": None, "TERMINAL_CONFIGS": None, "OUTPUT": "memory:",
        }
        params.update(overrides)
        return params

    def test_run_a_trace_connected_reaches_every_feature(self):
        device, line, assoc = self._build_feeder()
        alg = RunATraceAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(self._trace_params(device, line, assoc), self.context, self.feedback)
        sink_layer = self.context.getMapLayer(result["OUTPUT"])
        self.assertEqual(sink_layer.featureCount(), 5)

    def test_run_a_trace_barrier_on_the_same_layer_as_the_starting_point(self):
        """The reason for a separate fid-list parameter instead of a layer
        selection: starting point and barrier both come from Electric_Device."""
        device, line, assoc = self._build_feeder()
        alg = RunATraceAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(
            self._trace_params(device, line, assoc, BARRIER_LAYER=device, BARRIER_FIDS="2"),
            self.context, self.feedback)
        sink_layer = self.context.getMapLayer(result["OUTPUT"])
        self.assertEqual(sink_layer.featureCount(), 3)  # controller, first line, barrier - no further
        flags = {f["fid"]: f["is_barrier"] for f in sink_layer.getFeatures() if f["table"] == "Electric_Device"}
        self.assertEqual(flags, {1: False, 2: True})

    def test_run_a_trace_requires_at_least_one_starting_fid(self):
        device, line, assoc = self._build_feeder()
        alg = RunATraceAlgorithm()
        alg.initAlgorithm({})
        with self.assertRaises(QgsProcessingException):
            alg.processAlgorithm(self._trace_params(device, line, assoc, STARTING_FIDS=""),
                                 self.context, self.feedback)

    def test_run_a_trace_shortest_path_sets_path_order(self):
        device, line, assoc = self._build_feeder()
        alg = RunATraceAlgorithm()
        alg.initAlgorithm({})
        result = alg.processAlgorithm(
            self._trace_params(device, line, assoc, TRACE_TYPE=3, STARTING_FIDS="1,3"),
            self.context, self.feedback)
        sink_layer = self.context.getMapLayer(result["OUTPUT"])
        rows = {(f["table"], f["fid"]): f["path_order"] for f in sink_layer.getFeatures()}
        self.assertEqual(rows[("Electric_Device", 1)], 0)
        self.assertIn(("Electric_Device", 3), rows)
        self.assertIn(("Electric_Line", 1), rows)
        self.assertIn(("Electric_Line", 2), rows)


if __name__ == "__main__":
    unittest.main()
