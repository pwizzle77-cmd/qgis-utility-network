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

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsVectorLayer
from qun_under_test.config.classification import (
    ClassificationSet, STRUCTURE_NETWORK, starter_classification,
)
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core import schema


class ClassificationTests(unittest.TestCase):
    """Pure Python: the classification model, independent of QGIS."""

    def test_starter_classification_includes_structure_network_by_default(self):
        cs = starter_classification(["Electric", "Water"])
        self.assertEqual(set(cs.domains), {"Electric", "Water", STRUCTURE_NETWORK})
        self.assertEqual(cs.domain_names(), ["Electric", "Water"])

    def test_starter_classification_can_skip_structure_network(self):
        cs = starter_classification(["Electric"], include_structure=False)
        self.assertNotIn(STRUCTURE_NETWORK, cs.domains)

    def test_unrecognised_domain_name_gets_an_empty_but_valid_domain(self):
        cs = starter_classification(["Pneumatic Tube"])
        domain = cs.domains["Pneumatic Tube"]
        self.assertEqual(set(domain.classes), {"Device", "Line", "Junction", "Assembly", "SubnetLine"})
        self.assertEqual(domain.classes["Device"].asset_groups, [])

    def test_json_round_trip(self):
        cs = starter_classification(["Electric"])
        again = ClassificationSet.from_json(cs.to_json())
        self.assertEqual(again.to_dict(), cs.to_dict())

    def test_csv_round_trip(self):
        cs = starter_classification(["Water", "Gas"])
        again = ClassificationSet.from_csv(cs.to_csv())
        self.assertEqual(sorted(again.rows()), sorted(cs.rows()))

    def test_add_rename_remove_asset_group_and_type(self):
        cs = starter_classification(["Electric"])
        cs.add_asset_group("Electric", "Device", "Capacitor")
        cs.add_asset_type("Electric", "Device", "Capacitor", "Fixed Capacitor")
        group = cs.domains["Electric"].classes["Device"].group("Capacitor")
        self.assertEqual(group.asset_types[0].name, "Fixed Capacitor")

        cs.rename_asset_group("Electric", "Device", "Capacitor", "Capacitor Bank")
        self.assertIsNone(cs.domains["Electric"].classes["Device"].group("Capacitor"))
        self.assertIsNotNone(cs.domains["Electric"].classes["Device"].group("Capacitor Bank"))

        cs.rename_asset_type("Electric", "Device", "Capacitor Bank", "Fixed Capacitor", "Switched Capacitor")
        self.assertEqual(cs.domains["Electric"].classes["Device"].group("Capacitor Bank").asset_types[0].name,
                         "Switched Capacitor")

        cs.remove_asset_type("Electric", "Device", "Capacitor Bank", "Switched Capacitor")
        self.assertEqual(cs.domains["Electric"].classes["Device"].group("Capacitor Bank").asset_types, [])

        cs.remove_asset_group("Electric", "Device", "Capacitor Bank")
        self.assertIsNone(cs.domains["Electric"].classes["Device"].group("Capacitor Bank"))

    def test_duplicate_domain_or_group_name_is_rejected(self):
        cs = starter_classification(["Electric"])
        with self.assertRaises(ValueError):
            cs.add_domain("Electric")
        with self.assertRaises(ValueError):
            cs.add_asset_group("Electric", "Device", "Transformer")  # already a starter group

    def test_reorder_asset_groups_must_name_every_group_once(self):
        cs = starter_classification(["Electric"])
        names = [g.name for g in cs.domains["Electric"].classes["Device"].asset_groups]
        cs.reorder_asset_groups("Electric", "Device", list(reversed(names)))
        self.assertEqual([g.name for g in cs.domains["Electric"].classes["Device"].asset_groups],
                         list(reversed(names)))
        with self.assertRaises(ValueError):
            cs.reorder_asset_groups("Electric", "Device", names[:-1])  # missing one


class SchemaTests(unittest.TestCase):
    """Builds a real GeoPackage against a real QGIS, every time."""

    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], False)
        if QgsApplication.instance() is None:
            cls.app.initQgis()
        cls.crs = QgsCoordinateReferenceSystem("EPSG:2238")

    def _build(self, domains, include_structure=True):
        path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(path):
            os.remove(path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        classification = starter_classification(domains, include_structure=include_structure)
        target = GeoPackageTarget(path)
        return schema.create_utility_network(target, classification, self.crs), classification

    def test_every_expected_layer_is_created_and_valid(self):
        layers, _ = self._build(["Electric"])
        expected = {
            "AssetGroups", "AssetTypes", "Associations", "TerminalConfigurations",
            "NetworkRules", "AttributeRules", "Tiers", "Subnetworks", "FeatureTemplates",
            "Electric_Device", "Electric_Line", "Electric_Junction",
            "Electric_Assembly", "Electric_SubnetLine",
            "StructureLine", "StructureJunction", "StructureBoundary",
            "JunctionObject", "EdgeObject",
        }
        self.assertEqual(set(layers), expected)
        for name, layer in layers.items():
            self.assertTrue(layer.isValid(), name)

    def test_common_fields_and_subnetline_extra_field(self):
        layers, _ = self._build(["Water"])
        for name in ("Water_Device", "Water_Line", "Water_Junction", "Water_Assembly"):
            fields = {f.name() for f in layers[name].fields()}
            self.assertTrue({"assetgroup", "assettype", "lifecyclestatus", "enabled"} <= fields, name)
        self.assertIn("subnetworkname", {f.name() for f in layers["Water_SubnetLine"].fields()})

    def test_lookup_tables_are_filled_and_deduplicated_by_group(self):
        layers, classification = self._build(["Electric"])
        self.assertEqual(layers["AssetGroups"].featureCount(), len(list(classification.group_rows())))
        self.assertEqual(layers["AssetTypes"].featureCount(), len(list(classification.type_rows())))
        # Every (domain, class, asset group) appears exactly once in AssetGroups,
        # however many asset types it has in AssetTypes - that's the whole point
        # of a separate group table: a group isn't repeated once per type.
        group_keys = [(f["domain_network"], f["network_class"], f["asset_group"])
                     for f in layers["AssetGroups"].getFeatures()]
        self.assertEqual(len(group_keys), len(set(group_keys)))
        self.assertLess(layers["AssetGroups"].featureCount(), layers["AssetTypes"].featureCount())

    def test_asset_group_and_type_dropdowns_are_cascading_value_relations(self):
        layers, _ = self._build(["Electric"])
        device = layers["Electric_Device"]
        group_setup = device.editorWidgetSetup(device.fields().indexFromName("assetgroup"))
        type_setup = device.editorWidgetSetup(device.fields().indexFromName("assettype"))
        self.assertEqual(group_setup.type(), "ValueRelation")
        self.assertEqual(group_setup.config()["Layer"], layers["AssetGroups"].id())
        self.assertIn("'Electric'", group_setup.config()["FilterExpression"])
        self.assertIn("'Device'", group_setup.config()["FilterExpression"])
        self.assertEqual(type_setup.type(), "ValueRelation")
        self.assertEqual(type_setup.config()["Layer"], layers["AssetTypes"].id())
        self.assertIn("current_value('assetgroup')", type_setup.config()["FilterExpression"])

    def test_structure_network_tables_have_no_domain_prefix(self):
        layers, _ = self._build(["Electric"])
        self.assertIn("StructureLine", layers)
        self.assertNotIn("Structure_StructureLine", layers)

    def test_configure_all_widgets_rewires_freshly_loaded_layer_instances(self):
        """The real bug this guards: a ValueRelation widget setup points at
        its target layer by that *object's* own QGIS-assigned id, not by
        table name - reopening the same GeoPackage fresh (without the
        saved project) creates new layer objects with new ids, so the
        dropdown reverts to plain text entry until this runs again."""
        layers, _ = self._build(["Electric"])
        path = layers["Electric_Device"].dataProvider().dataSourceUri().split("|")[0]

        fresh_device = QgsVectorLayer(f"{path}|layername=Electric_Device", "Electric_Device", "ogr")
        fresh_groups = QgsVectorLayer(f"{path}|layername=AssetGroups", "AssetGroups", "ogr")
        fresh_types = QgsVectorLayer(f"{path}|layername=AssetTypes", "AssetTypes", "ogr")
        self.assertNotEqual(fresh_groups.id(), layers["AssetGroups"].id())

        before = fresh_device.editorWidgetSetup(fresh_device.fields().indexFromName("assetgroup"))
        self.assertNotEqual(before.type(), "ValueRelation")  # plain text entry, exactly the bug

        schema.configure_all_widgets({
            "Electric_Device": fresh_device, "AssetGroups": fresh_groups, "AssetTypes": fresh_types})

        after = fresh_device.editorWidgetSetup(fresh_device.fields().indexFromName("assetgroup"))
        self.assertEqual(after.type(), "ValueRelation")
        self.assertEqual(after.config()["Layer"], fresh_groups.id())  # the NEW instance, not the old one

    def test_configure_all_widgets_does_nothing_without_the_lookup_tables(self):
        schema.configure_all_widgets({"SomeLayer": None})  # does not raise

    def test_two_domain_networks_each_get_their_own_prefixed_layers(self):
        layers, _ = self._build(["Electric", "Gas"])
        self.assertIn("Electric_Device", layers)
        self.assertIn("Gas_Device", layers)
        self.assertIsNot(layers["Electric_Device"], layers["Gas_Device"])


if __name__ == "__main__":
    unittest.main()
