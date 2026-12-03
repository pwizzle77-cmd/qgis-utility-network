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

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY
from qun_under_test.config.classification import starter_classification
from qun_under_test.config.terminals import Terminal, TerminalConfiguration, TerminalPath, UPSTREAM_TO_DOWNSTREAM
from qun_under_test.core import session
from qun_under_test.core import tracing as T
from qun_under_test.core.associations import AssociationError, add_association
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.core.terminals import assign_terminal_configuration, save_terminal_configuration

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y, assetgroup=None, assettype=None):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    if assetgroup is not None:
        feature.setAttribute("assetgroup", assetgroup)
        feature.setAttribute("assettype", assettype)
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


def _add_line(layer, points):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in points]))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class TraceConfigTests(unittest.TestCase):
    """Pure Python: TraceConfig's own validation, independent of QGIS."""

    def test_unknown_trace_type_is_rejected(self):
        with self.assertRaises(T.TraceError):
            T.TraceConfig("not-a-trace-type")

    def test_defaults_to_connected_with_no_barriers_or_filter(self):
        config = T.TraceConfig()
        self.assertEqual(config.trace_type, T.CONNECTED)
        self.assertEqual(config.barriers, set())
        self.assertIsNone(config.filter_tables)
        self.assertIsNone(config.filter_expression)


class TracingTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "line", "assoc")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.line = self.layers["Electric_Line"]
        self.assoc = self.layers["Associations"]
        self.traceable = session.traceable_layers(self.layers)

    def _make_chain(self):
        """A -- line -- B -- line -- C, a loose point D off on its own."""
        a = _add_point(self.device, 0, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        b = _add_point(self.device, 10, 0)
        _add_line(self.line, [(10, 0), (20, 0)])
        c = _add_point(self.device, 20, 0)
        d = _add_point(self.device, 999, 999)
        return a, b, c, d

    def test_connected_trace_follows_the_chain_but_not_the_loose_point(self):
        a, b, c, d = self._make_chain()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], T.TraceConfig(T.CONNECTED))
        self.assertIn(("Electric_Device", c), result.features)
        self.assertNotIn(("Electric_Device", d), result.features)

    def test_barrier_stops_the_trace_at_the_device_instead_of_crossing_it(self):
        a, b, c, d = self._make_chain()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)],
                             T.TraceConfig(T.CONNECTED, barriers={("Electric_Device", b)}))
        self.assertIn(("Electric_Device", b), result.features)
        self.assertIn(("Electric_Device", b), result.barriers_hit)
        self.assertNotIn(("Electric_Device", c), result.features)

    def test_a_disabled_feature_is_not_traced_through(self):
        a, b, c, d = self._make_chain()
        index = self.device.fields().indexFromName("enabled")
        self.device.dataProvider().changeAttributeValues({b: {index: False}})
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], T.TraceConfig(T.CONNECTED))
        self.assertNotIn(("Electric_Device", b), result.features)
        self.assertNotIn(("Electric_Device", c), result.features)

    def test_isolation_trace_uses_the_same_engine_as_connected(self):
        a, b, c, d = self._make_chain()
        config = T.TraceConfig(T.ISOLATION, barriers={("Electric_Device", b)})
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], config)
        self.assertNotIn(("Electric_Device", c), result.features)

    def test_category_filter_restricts_the_trace_to_one_table(self):
        a, b, c, d = self._make_chain()
        config = T.TraceConfig(T.CONNECTED, filter_tables={"Electric_Device"})
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], config)
        self.assertEqual({t for t, _ in result.features}, {"Electric_Device"})
        self.assertEqual(result.features, {("Electric_Device", a)})  # no Line layer to hop through

    def test_expression_filter_excludes_a_feature_from_the_trace(self):
        a = _add_point(self.device, 0, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        b = _add_point(self.device, 10, 0)
        config = T.TraceConfig(T.CONNECTED, filter_expression='$id != {}'.format(b))
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], config)
        self.assertNotIn(("Electric_Device", b), result.features)

    def test_bad_expression_filter_raises(self):
        a, b, c, d = self._make_chain()
        config = T.TraceConfig(T.CONNECTED, filter_expression="not valid ((( expr")
        with self.assertRaises(T.TraceError):
            T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)], config)

    def test_shortest_path_finds_the_route_through_the_chain(self):
        a, b, c, d = self._make_chain()
        result = T.run_trace(self.traceable, self.assoc,
                             [("Electric_Device", a), ("Electric_Device", c)],
                             T.TraceConfig(T.SHORTEST_PATH))
        self.assertEqual(result.path[0], ("Electric_Device", a))
        self.assertEqual(result.path[-1], ("Electric_Device", c))
        self.assertIn(("Electric_Line", 1), result.path)
        self.assertIn(("Electric_Line", 2), result.path)
        self.assertIn(("Electric_Device", b), result.path)

    def test_shortest_path_is_none_when_unreachable(self):
        a, b, c, d = self._make_chain()
        result = T.run_trace(self.traceable, self.assoc,
                             [("Electric_Device", a), ("Electric_Device", d)],
                             T.TraceConfig(T.SHORTEST_PATH))
        self.assertIsNone(result.path)
        self.assertEqual(result.features, set())

    def test_shortest_path_needs_exactly_two_starting_points(self):
        a, b, c, d = self._make_chain()
        with self.assertRaises(T.TraceError):
            T.run_trace(self.traceable, self.assoc, [("Electric_Device", a)],
                       T.TraceConfig(T.SHORTEST_PATH))

    def _wire_terminals(self):
        """Two Device features of the same asset type, wired as an
        upstream-to-downstream connectivity association."""
        config = TerminalConfiguration(1, "Two-Side", [
            Terminal(1, "Upstream Side", is_upstream=True),
            Terminal(2, "Downstream Side", is_upstream=False),
        ])
        config.paths.append(TerminalPath(1, 2, UPSTREAM_TO_DOWNSTREAM))
        save_terminal_configuration(self.layers["TerminalConfigurations"], config)
        device_type = next(f for f in self.layers["AssetTypes"].getFeatures()
                           if f["network_class"] == "Device")
        group, kind = int(device_type["asset_group_code"]), int(device_type["asset_type_code"])
        assign_terminal_configuration(self.layers["AssetTypes"], "Electric", "Device", group, kind, 1)
        upstream = _add_point(self.device, 0, 0, assetgroup=group, assettype=kind)
        downstream = _add_point(self.device, 10, 0, assetgroup=group, assettype=kind)
        add_association(self.assoc, "connectivity", self.device, upstream, self.device, downstream,
                        from_terminal=1, to_terminal=2,
                        asset_type_table=self.layers["AssetTypes"],
                        terminal_config_table=self.layers["TerminalConfigurations"])
        return upstream, downstream

    def test_downstream_trace_follows_the_declared_direction(self):
        upstream, downstream = self._wire_terminals()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", upstream)],
                             T.TraceConfig(T.DOWNSTREAM), asset_type_table=self.layers["AssetTypes"],
                             terminal_config_table=self.layers["TerminalConfigurations"])
        self.assertIn(("Electric_Device", downstream), result.features)

    def test_downstream_trace_from_the_downstream_side_does_not_go_backward(self):
        upstream, downstream = self._wire_terminals()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", downstream)],
                             T.TraceConfig(T.DOWNSTREAM), asset_type_table=self.layers["AssetTypes"],
                             terminal_config_table=self.layers["TerminalConfigurations"])
        self.assertNotIn(("Electric_Device", upstream), result.features)

    def test_upstream_trace_from_the_downstream_side_reaches_the_source(self):
        upstream, downstream = self._wire_terminals()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", downstream)],
                             T.TraceConfig(T.UPSTREAM), asset_type_table=self.layers["AssetTypes"],
                             terminal_config_table=self.layers["TerminalConfigurations"])
        self.assertIn(("Electric_Device", upstream), result.features)

    def test_without_terminal_tables_a_directional_trace_degrades_to_undirected(self):
        upstream, downstream = self._wire_terminals()
        result = T.run_trace(self.traceable, self.assoc, [("Electric_Device", downstream)],
                             T.TraceConfig(T.DOWNSTREAM))  # no asset_type_table/terminal_config_table
        self.assertIn(("Electric_Device", upstream), result.features)

    def test_summarize_count_sum_min_max_avg(self):
        a = _add_point(self.device, 0, 0, assetgroup=1, assettype=1)
        b = _add_point(self.device, 10, 0, assetgroup=2, assettype=1)
        c = _add_point(self.device, 20, 0, assetgroup=3, assettype=1)
        features = {("Electric_Device", a), ("Electric_Device", b), ("Electric_Device", c)}
        self.assertEqual(T.summarize(self.traceable, features, "Electric_Device", "assetgroup", "count"), 3)
        self.assertAlmostEqual(T.summarize(self.traceable, features, "Electric_Device", "assetgroup", "sum"), 6)
        self.assertAlmostEqual(T.summarize(self.traceable, features, "Electric_Device", "assetgroup", "min"), 1)
        self.assertAlmostEqual(T.summarize(self.traceable, features, "Electric_Device", "assetgroup", "max"), 3)
        self.assertAlmostEqual(T.summarize(self.traceable, features, "Electric_Device", "assetgroup", "avg"), 2)

    def test_summarize_unknown_function_raises(self):
        a = _add_point(self.device, 0, 0, assetgroup=1, assettype=1)
        with self.assertRaises(T.TraceError):
            T.summarize(self.traceable, {("Electric_Device", a)}, "Electric_Device", "assetgroup", "median")


if __name__ == "__main__":
    unittest.main()
