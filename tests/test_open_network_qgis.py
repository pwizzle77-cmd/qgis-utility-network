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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsField, QgsGeometry,
    QgsPointXY, QgsProject, QgsVectorLayer, QgsVectorLayerExporter, Qgis,
)
from qgis.PyQt.QtCore import QMetaType
from qgis.PyQt.QtWidgets import QMainWindow
from qun_under_test.config.classification import starter_classification
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.open_network import connection_names, open_network
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, _added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()


class OpenNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], False)
        if QgsApplication.instance() is None:
            cls.app.initQgis()
        cls.crs = QgsCoordinateReferenceSystem("EPSG:2238")

    def setUp(self):
        self.path = os.path.join(os.path.dirname(__file__), f"_tmp_{self.id().split('.')[-1]}.gpkg")
        if os.path.exists(self.path):
            os.remove(self.path)
        cleanup_gpkg(self, self.path, "layers", "opened", "dialog", "win")
        self.layers = create_utility_network(
            GeoPackageTarget(self.path), starter_classification(["Electric"]), self.crs)
        _add_point(self.layers["Electric_Device"], 1, 2)

    def test_open_network_reads_network_tables_and_skips_others(self):
        extra = QgsVectorLayer("None", "NotANetwork", "memory")
        extra.dataProvider().addAttributes([QgsField("name", QMetaType.Type.QString)])
        extra.updateFields()
        result, message = QgsVectorLayerExporter.exportLayer(
            extra, self.path, "ogr", self.crs,
            options={"update": True, "layerName": "NotANetwork", "driverName": "GPKG"})
        self.assertEqual(result, Qgis.VectorExportResult.NoError, message)

        self.opened = open_network("ogr", self.path)
        self.assertIn("Associations", self.opened)
        self.assertIn("Electric_Device", self.opened)
        self.assertIn("AssetGroups", self.opened)
        self.assertNotIn("NotANetwork", self.opened)
        self.assertEqual(self.opened["Electric_Device"].featureCount(), 1)
        with self.assertRaises(RuntimeError):
            connection_names("not-a-qgis-provider")

    def test_a_missing_feature_templates_table_is_created(self):
        import gc
        from qgis.core import QgsProviderRegistry
        from qun_under_test.core.schema import ensure_lookup_tables
        self.addCleanup(self._remove_opened_from_project)
        self.layers.pop("FeatureTemplates")
        gc.collect()
        connection = QgsProviderRegistry.instance().providerMetadata("ogr").createConnection(self.path, {})
        connection.dropVectorTable("", "FeatureTemplates")
        ensure_lookup_tables(self.layers)
        table = self.layers["FeatureTemplates"]
        self.assertTrue(table.isValid())
        self.assertGreaterEqual(table.fields().indexFromName("template_id"), 0)
        self.assertEqual(table.featureCount(), 0)
        same_id = table.id()
        ensure_lookup_tables(self.layers)
        self.assertEqual(self.layers["FeatureTemplates"].id(), same_id)

    def test_missing_file_is_an_error(self):
        with self.assertRaises(RuntimeError):
            open_network("ogr", self.path + ".missing")

    def test_dialog_loads_the_geopackage_into_the_project(self):
        from unittest.mock import patch
        from qun_under_test.ui.open_network_dialog import OpenNetworkDialog
        self.win = QMainWindow()
        self.dialog = OpenNetworkDialog(type("Iface", (), {"mainWindow": lambda _s: self.win})())
        self.dialog.path_edit.setText(self.path)
        project = QgsProject.instance()
        with patch("qun_under_test.ui.open_network_dialog.QMessageBox.information"):
            self.dialog._open()
        layer = project.mapLayersByName("Electric_Device")[-1]
        self.assertEqual(layer.featureCount(), 1)
        self.assertIsNotNone(project.layerTreeRoot().findGroup("Utility Network"))
        self.addCleanup(self._remove_opened_from_project)

    def _remove_opened_from_project(self):
        project = QgsProject.instance()
        ids = [layer.id() for layer in project.mapLayers().values() if self.path in layer.source()]
        project.removeMapLayers(ids)
        group = project.layerTreeRoot().findGroup("Utility Network")
        if group is not None and not group.findLayers():
            project.layerTreeRoot().removeChildNode(group)
