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
from qun_under_test.config.tiers import CLEAN, DIRTY, Controller, TierSet
from qun_under_test.core import session
from qun_under_test.core import subnetworks as S
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class TierSetModelTests(unittest.TestCase):
    """Pure Python: config/tiers.py, independent of QGIS."""

    def test_add_subnetwork_with_a_controller(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution", rank=1)
        sub = ts.add_subnetwork(tier.id, "Feeder 101", Controller("Electric_Device", 5))
        self.assertEqual(sub.controllers, [Controller("Electric_Device", 5)])
        self.assertEqual(sub.status, DIRTY)

    def test_duplicate_subnetwork_name_in_the_same_tier_is_rejected(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        ts.add_subnetwork(tier.id, "Feeder 101")
        with self.assertRaises(ValueError):
            ts.add_subnetwork(tier.id, "Feeder 101")

    def test_add_and_remove_controller_marks_dirty(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        sub = ts.add_subnetwork(tier.id, "Feeder 101")
        sub.status = CLEAN
        ts.add_controller(sub.id, "Electric_Device", 7)
        self.assertEqual(sub.status, DIRTY)
        sub.status = CLEAN
        ts.remove_controller(sub.id, "Electric_Device", 7)
        self.assertEqual(sub.controllers, [])
        self.assertEqual(sub.status, DIRTY)

    def test_add_and_remove_barrier_marks_dirty(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        sub = ts.add_subnetwork(tier.id, "Feeder 101")
        sub.status = CLEAN
        ts.add_barrier(sub.id, "Electric_Device", 9)
        self.assertEqual(sub.barriers, [Controller("Electric_Device", 9)])
        self.assertEqual(sub.status, DIRTY)
        sub.status = CLEAN
        ts.remove_barrier(sub.id, "Electric_Device", 9)
        self.assertEqual(sub.barriers, [])
        self.assertEqual(sub.status, DIRTY)

    def test_duplicate_barrier_is_rejected(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        sub = ts.add_subnetwork(tier.id, "Feeder 101")
        ts.add_barrier(sub.id, "Electric_Device", 9)
        with self.assertRaises(ValueError):
            ts.add_barrier(sub.id, "Electric_Device", 9)

    def test_duplicate_controller_is_rejected(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        sub = ts.add_subnetwork(tier.id, "Feeder 101", Controller("Electric_Device", 7))
        with self.assertRaises(ValueError):
            ts.add_controller(sub.id, "Electric_Device", 7)

    def test_removing_a_tier_removes_its_subnetworks_too(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution")
        other_tier = ts.add_tier("Electric", "Transmission")
        ts.add_subnetwork(tier.id, "Feeder 101")
        kept = ts.add_subnetwork(other_tier.id, "Feeder 201")
        ts.remove_tier(tier.id)
        self.assertEqual(set(ts.subnetworks), {kept.id})

    def test_json_round_trip(self):
        ts = TierSet()
        tier = ts.add_tier("Electric", "Distribution", rank=1)
        ts.add_subnetwork(tier.id, "Feeder 101", Controller("Electric_Device", 5))
        again = TierSet.from_json(ts.to_json())
        self.assertEqual(again.to_dict(), ts.to_dict())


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


class SubnetworkUpdateTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "line", "subnet_line", "assoc",
                    "tiers_table", "subs_table")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.line = self.layers["Electric_Line"]
        self.subnet_line = self.layers["Electric_SubnetLine"]
        self.assoc = self.layers["Associations"]
        self.tiers_table = self.layers["Tiers"]
        self.subs_table = self.layers["Subnetworks"]
        self.traceable = session.traceable_layers(self.layers)

    def test_traceable_layers_excludes_subnetline_but_keeps_device_and_line(self):
        self.assertIn("Electric_Device", self.traceable)
        self.assertIn("Electric_Line", self.traceable)
        self.assertNotIn("Electric_SubnetLine", self.traceable)

    def test_trace_from_controller_follows_a_radial_feeder_and_stops_at_the_edge(self):
        controller = _add_point(self.device, 0, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        d1 = _add_point(self.device, 10, 0)
        _add_line(self.line, [(10, 0), (20, 0)])
        d2 = _add_point(self.device, 20, 0)
        far = _add_point(self.device, 999, 999)  # not connected

        traced = S.trace_from_controllers(
            self.traceable, self.assoc, {("Electric_Device", controller)})
        self.assertEqual(traced, {
            ("Electric_Device", controller), ("Electric_Line", 1), ("Electric_Device", d1),
            ("Electric_Line", 2), ("Electric_Device", d2),
        })

    def test_trace_does_not_hang_on_a_loop(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 10, 0)
        c = _add_point(self.device, 10, 10)
        _add_line(self.line, [(0, 0), (10, 0)])
        _add_line(self.line, [(10, 0), (10, 10)])
        _add_line(self.line, [(10, 10), (0, 0)])  # closes the loop back to a
        traced = S.trace_from_controllers(self.traceable, self.assoc, {("Electric_Device", a)})
        self.assertEqual({t for t in traced if t[0] == "Electric_Device"},
                         {("Electric_Device", a), ("Electric_Device", b), ("Electric_Device", c)})

    def _make_feeder(self):
        controller = _add_point(self.device, 0, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        _add_point(self.device, 10, 0)
        tier_set = TierSet()
        tier = tier_set.add_tier("Electric", "Distribution", rank=1)
        subnetwork = tier_set.add_subnetwork(tier.id, "Feeder 101", Controller("Electric_Device", controller))
        return tier_set, tier, subnetwork

    def test_update_does_not_count_a_structure_snapped_to_the_controller(self):
        tier_set, tier, subnetwork = self._make_feeder()
        _add_point(self.layers["StructureJunction"], 0, 0)
        S.update_subnetwork(subnetwork, self.traceable, self.assoc, subnet_line_layer=self.subnet_line)
        self.assertEqual(subnetwork.feature_count, 3)

    def test_delete_subnet_line_removes_the_drawn_line(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.update_subnetwork(subnetwork, self.traceable, self.assoc, subnet_line_layer=self.subnet_line)
        self.assertEqual(self.subnet_line.featureCount(), 1)
        S.delete_subnet_line(self.subnet_line, subnetwork.name)
        self.assertEqual(self.subnet_line.featureCount(), 0)

    def test_update_subnetwork_computes_stats_and_writes_subnetline(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.update_subnetwork(subnetwork, self.traceable, self.assoc,
                            subnet_line_layer=self.subnet_line)
        self.assertEqual(subnetwork.feature_count, 3)  # controller + line + device
        self.assertAlmostEqual(subnetwork.line_length, 10.0)
        self.assertEqual(subnetwork.status, CLEAN)
        self.assertEqual(self.subnet_line.featureCount(), 1)
        feature = next(self.subnet_line.getFeatures())
        self.assertEqual(feature["subnetworkname"], "Feeder 101")
        self.assertAlmostEqual(feature.geometry().length(), 10.0)

    def test_updating_again_replaces_the_subnetline_geometry_not_duplicates_it(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.update_subnetwork(subnetwork, self.traceable, self.assoc,
                            subnet_line_layer=self.subnet_line)
        _add_line(self.line, [(10, 0), (30, 0)])
        _add_point(self.device, 30, 0)
        self.traceable = session.traceable_layers(self.layers)  # pick up the new features
        S.update_subnetwork(subnetwork, self.traceable, self.assoc,
                            subnet_line_layer=self.subnet_line)
        self.assertEqual(self.subnet_line.featureCount(), 1)  # still one row, not two
        feature = next(self.subnet_line.getFeatures())
        self.assertAlmostEqual(feature.geometry().length(), 30.0)
        self.assertAlmostEqual(subnetwork.line_length, 30.0)

    def test_update_without_a_subnetline_layer_still_computes_stats(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.update_subnetwork(subnetwork, self.traceable, self.assoc, subnet_line_layer=None)
        self.assertEqual(subnetwork.feature_count, 3)

    def test_update_is_bounded_by_a_barrier(self):
        """The real point of rebuilding this on tracing.run_trace(): a
        subnetwork can now be bounded the same way Run A Trace is."""
        controller = _add_point(self.device, 0, 0)
        _add_line(self.line, [(0, 0), (10, 0)])
        barrier_fid = _add_point(self.device, 10, 0)
        _add_line(self.line, [(10, 0), (20, 0)])
        _add_point(self.device, 20, 0)
        tier_set = TierSet()
        tier = tier_set.add_tier("Electric", "Distribution", rank=1)
        subnetwork = tier_set.add_subnetwork(tier.id, "Feeder 101", Controller("Electric_Device", controller))

        S.update_subnetwork(subnetwork, self.traceable, self.assoc, subnet_line_layer=self.subnet_line)
        self.assertEqual(subnetwork.feature_count, 5)  # reaches the far device with no barrier

        tier_set.add_barrier(subnetwork.id, "Electric_Device", barrier_fid)
        S.update_subnetwork(subnetwork, self.traceable, self.assoc, subnet_line_layer=self.subnet_line)
        self.assertEqual(subnetwork.feature_count, 3)  # controller, first line, barrier - no further
        self.assertAlmostEqual(subnetwork.line_length, 10.0)

    def test_barriers_round_trip_through_persistence(self):
        tier_set, tier, subnetwork = self._make_feeder()
        tier_set.add_barrier(subnetwork.id, "Electric_Device", 999)
        S.save_tier(self.tiers_table, tier)
        S.save_subnetwork(self.subs_table, subnetwork)

        reloaded = S.load_tier_set(self.tiers_table, self.subs_table)
        self.assertEqual(reloaded.subnetworks[subnetwork.id].barriers, subnetwork.barriers)

    def test_persistence_round_trip_including_an_updated_subnetwork(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.save_tier(self.tiers_table, tier)
        S.save_subnetwork(self.subs_table, subnetwork)
        S.update_subnetwork(subnetwork, self.traceable, self.assoc,
                            subnet_line_layer=self.subnet_line)
        S.save_subnetwork(self.subs_table, subnetwork)

        reloaded = S.load_tier_set(self.tiers_table, self.subs_table)
        self.assertEqual(reloaded.tiers[tier.id].to_dict(), tier.to_dict())
        self.assertEqual(reloaded.subnetworks[subnetwork.id].to_dict(), subnetwork.to_dict())

    def test_delete_tier_cascades_to_its_subnetworks(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.save_tier(self.tiers_table, tier)
        S.save_subnetwork(self.subs_table, subnetwork)
        S.delete_tier(self.tiers_table, self.subs_table, tier.id)
        self.assertEqual(self.tiers_table.featureCount(), 0)
        self.assertEqual(self.subs_table.featureCount(), 0)

    def test_delete_subnetwork_leaves_its_tier_alone(self):
        tier_set, tier, subnetwork = self._make_feeder()
        S.save_tier(self.tiers_table, tier)
        S.save_subnetwork(self.subs_table, subnetwork)
        S.delete_subnetwork(self.subs_table, subnetwork.id)
        self.assertEqual(self.tiers_table.featureCount(), 1)
        self.assertEqual(self.subs_table.featureCount(), 0)


if __name__ == "__main__":
    unittest.main()
