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
from qun_under_test.config.terminals import (
    BIDIRECTIONAL, TerminalConfigurationSet, UPSTREAM_TO_DOWNSTREAM,
)
from qun_under_test.core import associations as A
from qun_under_test.core import terminals as T
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class TerminalConfigurationModelTests(unittest.TestCase):
    """Pure Python: config/terminals.py, independent of QGIS."""

    def test_directional_path_is_forward_one_way_and_reverse_the_other(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer")
        high = cs.add_terminal(config.id, "High Side", is_upstream=True)
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id, UPSTREAM_TO_DOWNSTREAM)
        self.assertEqual(config.direction_from_to(high.id, low.id), "forward")
        self.assertEqual(config.direction_from_to(low.id, high.id), "reverse")

    def test_bidirectional_path_is_forward_either_way(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Switch")
        a = cs.add_terminal(config.id, "A")
        b = cs.add_terminal(config.id, "B")
        cs.add_path(config.id, a.id, b.id, BIDIRECTIONAL)
        self.assertEqual(config.direction_from_to(a.id, b.id), "forward")
        self.assertEqual(config.direction_from_to(b.id, a.id), "forward")

    def test_unrelated_terminals_have_no_direction_at_all(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Three way")
        x = cs.add_terminal(config.id, "X")
        y = cs.add_terminal(config.id, "Y")
        z = cs.add_terminal(config.id, "Z")
        cs.add_path(config.id, x.id, y.id)
        self.assertIsNone(config.direction_from_to(x.id, z.id))

    def test_removing_a_terminal_removes_its_paths_too(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer")
        high = cs.add_terminal(config.id, "High Side")
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id)
        cs.remove_terminal(config.id, low.id)
        self.assertEqual(config.paths, [])

    def test_self_path_and_duplicate_path_are_rejected(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer")
        high = cs.add_terminal(config.id, "High Side")
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id)
        with self.assertRaises(ValueError):
            cs.add_path(config.id, high.id, high.id)
        with self.assertRaises(ValueError):
            cs.add_path(config.id, high.id, low.id)

    def test_json_round_trip(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer")
        high = cs.add_terminal(config.id, "High Side", is_upstream=True)
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id, UPSTREAM_TO_DOWNSTREAM)
        again = TerminalConfigurationSet.from_json(cs.to_json())
        self.assertEqual(again.to_dict(), cs.to_dict())


def _add_point(layer, x, y, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class FeatureTerminalsTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "at", "tc", "assoc")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.at = self.layers["AssetTypes"]
        self.tc = self.layers["TerminalConfigurations"]
        self.assoc = self.layers["Associations"]
        transformer_row = next(
            f for f in self.at.getFeatures()
            if f["network_class"] == "Device" and f["asset_type"] == "Pad Mounted")
        self.transformer_group, self.transformer_type = (
            transformer_row["asset_group_code"], transformer_row["asset_type_code"])
        fuse_row = next(
            f for f in self.at.getFeatures()
            if f["network_class"] == "Device" and f["asset_type"] == "Fuse")
        self.fuse_group, self.fuse_type = fuse_row["asset_group_code"], fuse_row["asset_type_code"]

    def _make_config(self):
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer: High/Low Side")
        high = cs.add_terminal(config.id, "High Side", is_upstream=True)
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id, UPSTREAM_TO_DOWNSTREAM)
        T.save_terminal_configuration(self.tc, config)
        T.assign_terminal_configuration(self.at, "Electric", "Device",
                                        self.transformer_group, self.transformer_type, config.id)
        return config, high, low

    def test_domain_and_class_of_table(self):
        self.assertEqual(T.domain_and_class_of_table("Electric_Device"), ("Electric", "Device"))
        self.assertEqual(T.domain_and_class_of_table("StructureJunction"), ("Structure", "StructureJunction"))
        self.assertIsNone(T.domain_and_class_of_table("AssetGroups"))
        self.assertIsNone(T.domain_and_class_of_table("JunctionObject"))

    def test_table_name_for_is_the_inverse_of_domain_and_class_of_table(self):
        self.assertEqual(T.table_name_for("Electric", "Device"), "Electric_Device")
        self.assertEqual(T.table_name_for("Structure", "StructureJunction"), "StructureJunction")

    def test_asset_type_with_no_configuration_returns_none(self):
        self.assertIsNone(T.terminal_configuration_for_asset_type(
            self.at, self.tc, "Electric", "Device", self.transformer_group, self.transformer_type))

    def test_asset_type_lookup_does_not_cross_into_another_groups_same_numbered_type(self):
        # Every asset group's own type codes start at 1 independently, so
        # the Transformer group's type 1 (Pad Mounted) and the Switch
        # group's type 1 (Air Break) share the same number - a lookup that
        # forgot to scope by asset_group_code would silently find whichever
        # of the two came first, instead of raising "no such asset type".
        air_break_group, air_break_type = next(
            (f["asset_group_code"], f["asset_type_code"]) for f in self.at.getFeatures()
            if f["network_class"] == "Device" and f["asset_type"] == "Air Break")
        self.assertEqual(air_break_type, self.transformer_type)
        self.assertNotEqual(air_break_group, self.transformer_group)
        self.assertIsNone(T.asset_type_row(self.at, "Electric", "Device",
                                          self.transformer_group, air_break_type + 100))
        row = T.asset_type_row(self.at, "Electric", "Device", air_break_group, air_break_type)
        self.assertEqual(row["asset_type"], "Air Break")

    def test_assigning_and_loading_a_configuration(self):
        config, high, low = self._make_config()
        loaded = T.terminal_configuration_for_asset_type(
            self.at, self.tc, "Electric", "Device", self.transformer_group, self.transformer_type)
        self.assertEqual(loaded.name, config.name)
        self.assertEqual({t.name for t in loaded.terminals}, {"High Side", "Low Side"})
        self.assertEqual(loaded.direction_from_to(high.id, low.id), "forward")

    def test_feature_without_an_assigned_type_or_type_has_no_configuration(self):
        config, _high, _low = self._make_config()
        fuse_fid = _add_point(self.device, 0, 0, assetgroup=self.fuse_group, assettype=self.fuse_type)
        self.assertIsNone(T.terminal_configuration_for_feature(
            self.device, self.at, self.tc, "Electric_Device", fuse_fid))
        unset_fid = _add_point(self.device, 1, 1)  # no assetgroup/assettype at all
        self.assertIsNone(T.terminal_configuration_for_feature(
            self.device, self.at, self.tc, "Electric_Device", unset_fid))

    def test_feature_with_the_assigned_type_has_the_configuration(self):
        config, _high, _low = self._make_config()
        transformer_fid = _add_point(self.device, 0, 0, assetgroup=self.transformer_group,
                                    assettype=self.transformer_type)
        found = T.terminal_configuration_for_feature(
            self.device, self.at, self.tc, "Electric_Device", transformer_fid)
        self.assertEqual(found.name, config.name)

    def test_saving_again_updates_rather_than_duplicates_the_row(self):
        config, _high, _low = self._make_config()
        config.name = "Renamed"
        T.save_terminal_configuration(self.tc, config)
        self.assertEqual(self.tc.featureCount(), 1)
        self.assertEqual(T.terminal_configuration_for_asset_type(
            self.at, self.tc, "Electric", "Device", self.transformer_group, self.transformer_type).name,
            "Renamed")

    def test_delete_configuration(self):
        config, _high, _low = self._make_config()
        T.delete_terminal_configuration(self.tc, config.id)
        self.assertEqual(self.tc.featureCount(), 0)

    def test_add_association_accepts_a_valid_terminal_pair(self):
        config, high, low = self._make_config()
        transformer_fid = _add_point(self.device, 0, 0, assetgroup=self.transformer_group,
                                    assettype=self.transformer_type)
        fuse_fid = _add_point(self.device, 1, 1, assetgroup=self.fuse_group, assettype=self.fuse_type)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, transformer_fid,
                          self.device, fuse_fid, from_terminal=low.id,
                          asset_type_table=self.at, terminal_config_table=self.tc)
        rows = A.associations_for(self.assoc, "Electric_Device", transformer_fid, A.CONNECTIVITY)
        self.assertEqual(rows[0][1:], ("Electric_Device", transformer_fid, "Electric_Device", fuse_fid))

    def test_add_association_rejects_an_unknown_terminal(self):
        config, high, low = self._make_config()
        transformer_fid = _add_point(self.device, 0, 0, assetgroup=self.transformer_group,
                                    assettype=self.transformer_type)
        fuse_fid = _add_point(self.device, 1, 1, assetgroup=self.fuse_group, assettype=self.fuse_type)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, transformer_fid,
                              self.device, fuse_fid, from_terminal=999,
                              asset_type_table=self.at, terminal_config_table=self.tc)

    def test_add_association_rejects_a_terminal_on_a_feature_with_no_configuration(self):
        fuse_fid = _add_point(self.device, 0, 0, assetgroup=self.fuse_group, assettype=self.fuse_type)
        other_fid = _add_point(self.device, 1, 1, assetgroup=self.fuse_group, assettype=self.fuse_type)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, fuse_fid,
                              self.device, other_fid, from_terminal=1,
                              asset_type_table=self.at, terminal_config_table=self.tc)

    def test_add_association_rejects_a_terminal_on_containment_or_attachment(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONTAINMENT, self.device, a, self.device, b,
                              from_terminal=1, asset_type_table=self.at, terminal_config_table=self.tc)

    def test_add_association_rejects_a_terminal_without_the_lookup_tables(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b, from_terminal=1)

    def test_add_association_without_terminals_still_works_as_before(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", a), [("Electric_Device", b)])


if __name__ == "__main__":
    unittest.main()
