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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsFeatureRequest, QgsGeometry, QgsPointXY,
)
from qun_under_test.config.classification import starter_classification
from qun_under_test.config.terminals import TerminalConfiguration
from qun_under_test.core import classification as C
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.core.terminals import assign_terminal_configuration, save_terminal_configuration

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class ClassificationStoreTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "group_table", "type_table")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.group_table = self.layers["AssetGroups"]
        self.type_table = self.layers["AssetTypes"]

    def test_known_domain_classes_includes_empty_and_filled_classes(self):
        pairs = C.known_domain_classes(self.layers)
        self.assertIn(("Electric", "Device"), pairs)
        self.assertIn(("Structure", "StructureJunction"), pairs)
        self.assertNotIn(("Electric", "NotAClass"), pairs)

    def test_load_reproduces_the_starter_groups_and_types(self):
        loaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        device = loaded.domains["Electric"].classes["Device"]
        expected = starter_classification(["Electric"]).domains["Electric"].classes["Device"]
        self.assertEqual([g.name for g in device.asset_groups], [g.name for g in expected.asset_groups])
        self.assertEqual([g.name for g in device.asset_groups][:3], ["Transformer", "Switch", "Breaker"])
        transformer = device.group("Transformer")
        self.assertEqual([t.name for t in transformer.asset_types],
                         [t.name for t in expected.group("Transformer").asset_types])
        self.assertEqual([t.name for t in transformer.asset_types][:3],
                         ["Pad Mounted", "Pole Mounted", "Vault"])

    def test_load_includes_a_class_with_no_asset_groups_yet(self):
        # Every type-6 (SubnetLine) row in the starter template is empty.
        loaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        self.assertEqual(loaded.domains["Electric"].classes["SubnetLine"].asset_groups, [])

    def test_save_round_trips_edits(self):
        loaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        loaded.rename_asset_group("Electric", "Device", "Transformer", "Transformers")
        loaded.add_asset_group("Electric", "Device", "Capacitor Bank")
        loaded.add_asset_type("Electric", "Device", "Capacitor Bank", "Fixed Bank")
        C.save_classification_set(self.group_table, self.type_table, loaded)

        reloaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        device = reloaded.domains["Electric"].classes["Device"]
        names = {g.name for g in device.asset_groups}
        self.assertIn("Transformers", names)
        self.assertIn("Capacitor Bank", names)
        self.assertEqual([t.name for t in device.group("Capacitor Bank").asset_types], ["Fixed Bank"])

    def test_save_preserves_terminal_config_id_across_an_unrelated_edit(self):
        config = TerminalConfiguration(1, "Test")
        save_terminal_configuration(self.layers["TerminalConfigurations"], config)
        assign_terminal_configuration(self.type_table, "Electric", "Device", 1, 1, 1)

        loaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        loaded.add_asset_group("Electric", "Device", "Capacitor Bank")  # unrelated edit
        C.save_classification_set(self.group_table, self.type_table, loaded)

        row = next(self.type_table.getFeatures(QgsFeatureRequest().setFilterExpression(
            '"network_class" = \'Device\' AND "asset_group_code" = 1 AND "asset_type_code" = 1')))
        self.assertEqual(row["terminal_config_id"], 1)

    def test_remove_group_then_save_removes_its_types_too(self):
        loaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        loaded.remove_asset_group("Electric", "Device", "Transformer")
        C.save_classification_set(self.group_table, self.type_table, loaded)

        reloaded = C.load_classification_set(self.layers, self.group_table, self.type_table)
        device = reloaded.domains["Electric"].classes["Device"]
        self.assertIsNone(device.group("Transformer"))
        expected = {g.name for g in starter_classification(["Electric"]).domains["Electric"].classes["Device"].asset_groups}
        self.assertEqual({g.name for g in device.asset_groups}, expected - {"Transformer"})

    def _add_device(self, group=None, kind=None):
        feature = QgsFeature(self.layers["Electric_Device"].fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(0, 0)))
        if group is not None:
            feature.setAttribute("assetgroup", group)
            feature.setAttribute("assettype", kind)
        ok, _added = self.layers["Electric_Device"].dataProvider().addFeatures([feature])
        self.assertTrue(ok)

    def test_count_features_using_group_counts_every_type_under_it(self):
        self._add_device(group=1, kind=1)  # Transformer / Pad Mounted
        self._add_device(group=1, kind=2)  # Transformer / Pole Mounted
        self._add_device(group=2, kind=1)  # Switch / Air Break
        self._add_device()  # unclassified
        self.assertEqual(C.count_features_using_group(self.layers, "Electric", "Device", 1), 2)
        self.assertEqual(C.count_features_using_group(self.layers, "Electric", "Device", 3), 0)

    def test_count_features_using_type_is_scoped_to_one_type(self):
        self._add_device(group=1, kind=1)
        self._add_device(group=1, kind=2)
        self.assertEqual(C.count_features_using_type(self.layers, "Electric", "Device", 1, 1), 1)
        self.assertEqual(C.count_features_using_type(self.layers, "Electric", "Device", 1, 2), 1)

    def test_count_features_for_an_unknown_class_is_zero(self):
        self.assertEqual(C.count_features_using_group(self.layers, "Electric", "NoSuchClass", 1), 0)


if __name__ == "__main__":
    unittest.main()
