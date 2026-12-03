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
    QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem,
    QgsFeature, QgsGeometry, QgsPointXY, QgsRectangle,
)
from qgis.gui import QgsMapCanvas
from qun_under_test.config.classification import starter_classification
from qun_under_test.core import session
from qun_under_test.core import symbology as Sym
from qun_under_test.core.associations import add_association
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.ui.associations_overlay import AssociationsOverlay

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class CategoryValueTests(unittest.TestCase):
    """Pure Python: core/symbology.py's own key math, independent of QGIS."""

    def test_category_value_distinguishes_same_type_code_in_different_groups(self):
        self.assertNotEqual(Sym.category_value(1, 3), Sym.category_value(2, 3))

    def test_unclassified_value_does_not_collide_with_a_real_category(self):
        self.assertNotEqual(Sym.UNCLASSIFIED_VALUE, Sym.category_value(1, 1))


class VisualizationTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "assoc", "canvas")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.assoc = self.layers["Associations"]
        self.canvas = QgsMapCanvas()
        self.canvas.setDestinationCrs(self.crs)
        self.canvas.setExtent(QgsRectangle(-10, -10, 1000, 1000))
        self.canvas.resize(400, 400)

    # ----------------------------------------------------------- symbology
    def test_applies_a_categorized_renderer_with_one_category_per_asset_type(self):
        renderer = Sym.apply_classification_symbology(
            self.device, self.layers["AssetGroups"], self.layers["AssetTypes"], "Electric", "Device")
        self.assertIsInstance(self.device.renderer(), QgsCategorizedSymbolRenderer)
        device_type_count = sum(1 for f in self.layers["AssetTypes"].getFeatures()
                                if f["network_class"] == "Device")
        self.assertEqual(len(renderer.categories()), device_type_count + 1)  # + Unclassified

    def test_asset_types_sharing_a_code_across_groups_get_distinct_categories(self):
        renderer = Sym.apply_classification_symbology(
            self.device, self.layers["AssetGroups"], self.layers["AssetTypes"], "Electric", "Device")
        values = [cat.value() for cat in renderer.categories()]
        self.assertEqual(len(values), len(set(values)))  # no two categories collide

    def test_unclassified_category_is_present(self):
        renderer = Sym.apply_classification_symbology(
            self.device, self.layers["AssetGroups"], self.layers["AssetTypes"], "Electric", "Device")
        self.assertTrue(any(cat.value() == Sym.UNCLASSIFIED_VALUE for cat in renderer.categories()))

    # ----------------------------------------------------- associations overlay
    def test_overlay_draws_one_band_per_resolvable_association(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 100, 100)  # deliberately not coincident
        add_association(self.assoc, "connectivity", self.device, a, self.device, b)
        overlay = AssociationsOverlay(self.canvas, session.spatial_layers(self.layers), self.assoc)
        self.addCleanup(overlay.stop)
        overlay.show()
        self.assertEqual(len(overlay._bands), 1)

    def test_overlay_picks_up_an_association_added_after_it_is_shown(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 100, 100)
        overlay = AssociationsOverlay(self.canvas, session.spatial_layers(self.layers), self.assoc)
        self.addCleanup(overlay.stop)
        overlay.show()
        self.assertEqual(len(overlay._bands), 0)
        add_association(self.assoc, "connectivity", self.device, a, self.device, b)
        self.assertEqual(len(overlay._bands), 1)

    def test_overlay_skips_an_association_whose_feature_no_longer_exists(self):
        a = _add_point(self.device, 0, 0)
        add_association(self.assoc, "connectivity", self.device, a, self.device,
                        _add_point(self.device, 5, 5))
        self.device.dataProvider().deleteFeatures([a])
        overlay = AssociationsOverlay(self.canvas, session.spatial_layers(self.layers), self.assoc)
        self.addCleanup(overlay.stop)
        overlay.show()  # does not raise
        self.assertEqual(len(overlay._bands), 0)

    def test_stop_removes_every_band(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 100, 100)
        add_association(self.assoc, "connectivity", self.device, a, self.device, b)
        overlay = AssociationsOverlay(self.canvas, session.spatial_layers(self.layers), self.assoc)
        overlay.show()
        self.assertEqual(len(overlay._bands), 1)
        overlay.stop()
        self.assertEqual(len(overlay._bands), 0)

    def test_show_again_replaces_rather_than_accumulates(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 100, 100)
        add_association(self.assoc, "connectivity", self.device, a, self.device, b)
        overlay = AssociationsOverlay(self.canvas, session.spatial_layers(self.layers), self.assoc)
        self.addCleanup(overlay.stop)
        overlay.show()
        overlay.show()
        self.assertEqual(len(overlay._bands), 1)


if __name__ == "__main__":
    unittest.main()
