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
from qun_under_test.config.templates import FeatureTemplate, TemplateSet
from qun_under_test.core import session
from qun_under_test.core import templates as T
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class TemplateSetModelTests(unittest.TestCase):
    """Pure Python: config/templates.py, independent of QGIS."""

    def test_add_and_lookup(self):
        ts = TemplateSet()
        template = ts.add("Standard Transformer", "Electric_Device", 1, 1,
                          defaults={"lifecyclestatus": "In Service"})
        self.assertEqual(ts.templates_for_table("Electric_Device"), [template])
        self.assertEqual(ts.templates_for_table("Electric_Line"), [])

    def test_duplicate_name_for_the_same_table_is_rejected(self):
        ts = TemplateSet()
        ts.add("Standard Transformer", "Electric_Device", 1, 1)
        with self.assertRaises(ValueError):
            ts.add("Standard Transformer", "Electric_Device", 2, 1)

    def test_same_name_is_fine_on_a_different_table(self):
        ts = TemplateSet()
        ts.add("Standard", "Electric_Device", 1, 1)
        ts.add("Standard", "Electric_Line", 1, 1)  # no error

    def test_json_round_trip(self):
        ts = TemplateSet()
        ts.add("Standard Transformer", "Electric_Device", 1, 1, defaults={"lifecyclestatus": "In Service"})
        again = TemplateSet.from_json(ts.to_json())
        self.assertEqual(again.to_dict(), ts.to_dict())


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class ApplyTemplateTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "template_table")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.template_table = self.layers["FeatureTemplates"]
        device_type = next(f for f in self.layers["AssetTypes"].getFeatures()
                           if f["network_class"] == "Device")
        self.group = int(device_type["asset_group_code"])
        self.kind = int(device_type["asset_type_code"])

    def test_feature_templates_table_exists_and_is_not_a_spatial_layer(self):
        self.assertIn("FeatureTemplates", self.layers)
        self.assertNotIn("FeatureTemplates", session.spatial_layers(self.layers))

    def test_apply_to_a_new_feature_sets_classification_and_defaults(self):
        template = FeatureTemplate(1, "Standard Transformer", "Electric_Device",
                                   self.group, self.kind, {"lifecyclestatus": "In Service", "enabled": "true"})
        geometry = QgsGeometry.fromPointXY(QgsPointXY(5, 5))
        fid = T.apply_template(self.device, template, geometry=geometry)
        feature = self.device.getFeature(fid)
        self.assertEqual(feature["assetgroup"], self.group)
        self.assertEqual(feature["assettype"], self.kind)
        self.assertEqual(feature["lifecyclestatus"], "In Service")
        self.assertTrue(feature["enabled"])

    def test_apply_to_an_existing_feature_restamps_it(self):
        fid = _add_point(self.device, 0, 0)
        template = FeatureTemplate(1, "Spare", "Electric_Device", self.group, self.kind,
                                   {"lifecyclestatus": "Spare"})
        T.apply_template(self.device, template, fid=fid)
        feature = self.device.getFeature(fid)
        self.assertEqual(feature["assetgroup"], self.group)
        self.assertEqual(feature["lifecyclestatus"], "Spare")

    def test_apply_needs_exactly_one_of_geometry_or_fid(self):
        template = FeatureTemplate(1, "Standard", "Electric_Device", self.group, self.kind)
        with self.assertRaises(ValueError):
            T.apply_template(self.device, template)
        with self.assertRaises(ValueError):
            T.apply_template(self.device, template,
                             geometry=QgsGeometry.fromPointXY(QgsPointXY(0, 0)), fid=1)

    def test_an_unknown_default_field_is_quietly_ignored(self):
        template = FeatureTemplate(1, "Standard", "Electric_Device", self.group, self.kind,
                                   {"no_such_field": "whatever"})
        geometry = QgsGeometry.fromPointXY(QgsPointXY(0, 0))
        fid = T.apply_template(self.device, template, geometry=geometry)  # does not raise
        self.assertTrue(self.device.getFeature(fid).isValid())

    def test_persistence_round_trip(self):
        template = FeatureTemplate(1, "Standard Transformer", "Electric_Device",
                                   self.group, self.kind, {"lifecyclestatus": "In Service"})
        T.save_template(self.template_table, template)
        reloaded = T.load_template_set(self.template_table)
        self.assertEqual(reloaded.templates[1].to_dict(), template.to_dict())

        template.defaults["lifecyclestatus"] = "Spare"
        T.save_template(self.template_table, template)  # same id: update, not insert
        self.assertEqual(self.template_table.featureCount(), 1)
        reloaded = T.load_template_set(self.template_table)
        self.assertEqual(reloaded.templates[1].defaults["lifecyclestatus"], "Spare")

    def test_delete_template(self):
        template = FeatureTemplate(1, "Standard", "Electric_Device", self.group, self.kind)
        T.save_template(self.template_table, template)
        T.delete_template(self.template_table, template.id)
        self.assertEqual(self.template_table.featureCount(), 0)


if __name__ == "__main__":
    unittest.main()
