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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY,
)
from qun_under_test.config.classification import starter_classification
from qun_under_test.core import associations as A
from qun_under_test.core import topology as T
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


def _add_line(layer, points):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in points]))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class TopologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], False)
        if QgsApplication.instance() is None:
            cls.app.initQgis()
        cls.crs = QgsCoordinateReferenceSystem("EPSG:2238")

    def setUp(self):
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        cleanup_gpkg(self, path, "layers", "assoc", "device", "line", "spatial")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.assoc = self.layers["Associations"]
        self.device = self.layers["Electric_Device"]
        self.line = self.layers["Electric_Line"]
        self.spatial = {"Electric_Device": self.device, "Electric_Line": self.line}

    def test_coincident_line_endpoints_connect_the_devices_at_them(self):
        d1 = _add_point(self.device, 0, 0)
        d2 = _add_point(self.device, 10, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        graph = T.build_coincidence_graph(self.spatial)
        self.assertIn(("Electric_Line", 1), T.connected_features(
            graph, self.spatial, self.assoc, "Electric_Device", d1))
        self.assertIn(("Electric_Device", d2), T.connected_features(
            graph, self.spatial, self.assoc, "Electric_Line", 1))

    def test_a_lines_interior_vertex_is_not_a_connection_point(self):
        _add_point(self.device, 5, 5)  # sits exactly on the line's middle vertex
        _add_line(self.line, [(0, 0), (5, 5), (10, 0)])
        graph = T.build_coincidence_graph(self.spatial)
        # the device at the midpoint shares no key with the line: only the
        # line's two endpoints (0,0) and (10,0) are connection points
        self.assertEqual(T.connected_features(graph, self.spatial, self.assoc, "Electric_Device", 1), set())

    def test_logical_connectivity_counts_even_without_coincidence(self):
        d1 = _add_point(self.device, 0, 0)
        d2 = _add_point(self.device, 999, 999)  # nowhere near d1
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, d1, self.device, d2)
        graph = T.build_coincidence_graph(self.spatial)
        self.assertEqual(T.connected_features(graph, self.spatial, self.assoc, "Electric_Device", d1),
                         {("Electric_Device", d2)})

    def test_tolerance_merges_nearby_but_not_exact_coincidence(self):
        _add_point(self.device, 0, 0)
        _add_point(self.device, 0.4, 0)  # 0.4 away: within a 1.0 tolerance, not exact
        graph_exact = T.build_coincidence_graph(self.spatial, tolerance=0.0)
        self.assertEqual(T.connected_features(
            graph_exact, self.spatial, self.assoc, "Electric_Device", 1, tolerance=0.0), set())
        graph_tol = T.build_coincidence_graph(self.spatial, tolerance=1.0)
        self.assertEqual(T.connected_features(
            graph_tol, self.spatial, self.assoc, "Electric_Device", 1, tolerance=1.0),
                         {("Electric_Device", 2)})

    def test_tolerance_joins_points_across_a_cell_boundary(self):
        _add_point(self.device, 0.4, 0)
        _add_point(self.device, 1.2, 0)  # 0.8 apart, on either side of a cell edge
        graph = T.build_coincidence_graph(self.spatial, tolerance=1.0)
        self.assertEqual(T.connected_features(
            graph, self.spatial, self.assoc, "Electric_Device", 1, tolerance=1.0),
                         {("Electric_Device", 2)})

    def test_tolerance_does_not_join_a_diagonal_past_the_distance(self):
        _add_point(self.device, -0.49, -0.49)
        _add_point(self.device, 0.49, 0.49)  # about 1.39 apart
        graph = T.build_coincidence_graph(self.spatial, tolerance=1.0)
        self.assertEqual(T.connected_features(
            graph, self.spatial, self.assoc, "Electric_Device", 1, tolerance=1.0), set())

    def test_validate_topology_flags_isolated_point_and_fully_dangling_line(self):
        _add_point(self.device, 0, 0)  # d1: isolated
        d2 = _add_point(self.device, 10, 0)
        _add_line(self.line, [(10, 0), (20, 0)])  # l1: connects to d2 at one end, dangles at the other
        _add_line(self.line, [(50, 50), (60, 60)])  # l2: dangles at both ends
        issues = T.validate_topology(self.spatial, self.assoc)
        flagged = {(i["table"], i["fid"]) for i in issues}
        self.assertIn(("Electric_Device", 1), flagged)
        self.assertIn(("Electric_Line", 2), flagged)
        self.assertNotIn(("Electric_Device", 2), flagged)  # connects to l1
        self.assertIn(("Electric_Line", 1), flagged)  # the far end is open
        open_ends = [i for i in issues if i["table"] == "Electric_Line" and i["fid"] == 2]
        self.assertEqual(len(open_ends), 2)

    def test_validate_topology_does_not_flag_an_explicitly_connected_isolated_point(self):
        d1 = _add_point(self.device, 0, 0)
        d2 = _add_point(self.device, 999, 999)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, d1, self.device, d2)
        issues = T.validate_topology(self.spatial, self.assoc)
        self.assertEqual(issues, [])

    def test_dirty_area_tracker_records_adds_and_geometry_changes_then_can_be_cleared(self):
        tracker = T.DirtyAreaTracker(self.spatial)
        self.addCleanup(tracker.stop)
        self.device.startEditing()
        feature = QgsFeature(self.device.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
        self.device.addFeature(feature)
        self.device.commitChanges()
        self.assertEqual(len(tracker.dirty_extents()), 1)

        tracker.clear()
        self.assertEqual(tracker.dirty_extents(), [])

        fid = next(self.device.getFeatures()).id()
        self.device.startEditing()
        self.device.changeGeometry(fid, QgsGeometry.fromPointXY(QgsPointXY(50, 50)))
        self.device.commitChanges()
        self.assertEqual(len(tracker.dirty_extents()), 1)

    def test_dirty_area_tracker_records_a_delete(self):
        tracker = T.DirtyAreaTracker(self.spatial)
        self.addCleanup(tracker.stop)
        fid = _add_point(self.device, 3, 4)
        tracker.clear()
        self.device.startEditing()
        self.device.deleteFeature(fid)
        self.assertEqual(len(tracker.dirty_extents()), 1)

    def test_dirty_area_tracker_stop_disconnects(self):
        tracker = T.DirtyAreaTracker(self.spatial)
        tracker.stop()
        self.device.startEditing()
        feature = QgsFeature(self.device.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
        self.device.addFeature(feature)
        self.device.commitChanges()
        self.assertEqual(tracker.dirty_extents(), [])


if __name__ == "__main__":
    unittest.main()
