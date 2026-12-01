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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry,
    QgsPointXY, QgsProject, QgsRectangle,
)
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtWidgets import QMainWindow
from qun_under_test.config.classification import starter_classification
from qun_under_test.core import associations as A
from qun_under_test.core import session
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.plugin import UtilityNetworkPlugin
from qun_under_test.ui.associations_panel import AssociationsPanel, _PickFeatureTool
from qun_under_test.ui.topology_dialog import TopologyDialog

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class FakeIface:
    def __init__(self, win, canvas):
        self._win, self._canvas = win, canvas

    def mainWindow(self):
        return self._win

    def mapCanvas(self):
        return self._canvas

    def addPluginToMenu(self, *_a, **_k):
        pass

    def removePluginMenu(self, *_a, **_k):
        pass

    def removeToolBarIcon(self, *_a, **_k):
        pass


class UiTests(unittest.TestCase):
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
        # "win" too: any QDockWidget built with iface.mainWindow() as its Qt
        # parent (every panel/dialog here) stays alive as the window's C++
        # child, keeping its own layer references (and so the GeoPackage's
        # file handle) open until the window itself is released.
        cleanup_gpkg(self, path, "layers", "device", "assembly", "iface", "win", "canvas")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.assembly = self.layers["Electric_Assembly"]
        self.win = QMainWindow()
        self.canvas = QgsMapCanvas()
        self.canvas.setDestinationCrs(self.crs)
        self.canvas.setExtent(QgsRectangle(0, 0, 1000, 1000))
        self.canvas.resize(400, 400)
        self.iface = FakeIface(self.win, self.canvas)

    def test_pick_tool_finds_the_nearest_feature_and_nothing_far_away(self):
        _add_point(self.device, 100, 100)
        tool = _PickFeatureTool(self.canvas, {"Electric_Device": self.device}, lambda *_: None)
        self.assertEqual(tool._nearest(QgsPointXY(100, 100)), ("Electric_Device", 1))
        self.assertIsNone(tool._nearest(QgsPointXY(900, 900)))

    def test_associations_panel_shows_and_refreshes_the_selected_features_tree(self):
        panel = AssociationsPanel(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(panel.stop)
        pole = _add_point(self.assembly, 0, 0)
        transformer = _add_point(self.device, 0, 0)
        panel.show_feature("Electric_Assembly", pole)
        contains_node = panel.tree.topLevelItem(1)
        self.assertEqual(contains_node.text(0), "Contains (0)")

        A.add_association(self.layers["Associations"], A.CONTAINMENT,
                          self.assembly, pole, self.device, transformer)
        panel.show_feature("Electric_Assembly", pole)
        contains_node = panel.tree.topLevelItem(1)
        self.assertEqual(contains_node.text(0), "Contains (1)")
        self.assertEqual(contains_node.child(0).text(0), "Electric_Device #1")

    def test_two_click_pick_flow_creates_the_chosen_association_type(self):
        panel = AssociationsPanel(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(panel.stop)
        pole = _add_point(self.assembly, 0, 0)
        transformer = _add_point(self.device, 0, 0)
        panel.type_combo.setCurrentText(A.CONTAINMENT)
        panel._start_picking()
        self.assertIs(self.canvas.mapTool(), panel._tool)

        panel._on_picked("Electric_Assembly", pole)
        self.assertEqual(panel._pending_from, ("Electric_Assembly", pole))
        panel._on_picked("Electric_Device", transformer)
        self.assertIsNone(panel._pending_from)
        self.assertIsNone(panel._tool)
        self.assertEqual(A.contents_of(self.layers["Associations"], "Electric_Assembly", pole),
                         [("Electric_Device", transformer)])

    def test_topology_dialog_lists_issues_and_clears_dirty_areas_on_validate(self):
        from qun_under_test.core.topology import DirtyAreaTracker
        _add_point(self.device, 0, 0)  # isolated
        spatial = session.spatial_layers(self.layers)
        tracker = DirtyAreaTracker(spatial)
        self.addCleanup(tracker.stop)

        self.device.startEditing()
        feature = QgsFeature(self.device.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(5, 5)))
        self.device.addFeature(feature)
        self.device.commitChanges()
        self.assertGreater(len(tracker.dirty_extents()), 0)

        dialog = TopologyDialog(self.iface, self.layers, self.layers["Associations"], tracker)
        self.assertGreater(dialog.list.count(), 0)
        self.assertEqual(tracker.dirty_extents(), [])  # validate() clears it

    def test_plugin_discovers_layers_already_in_the_project_and_tears_down_cleanly(self):
        project = QgsProject.instance()
        for layer in self.layers.values():
            project.addMapLayer(layer, False)
        self.addCleanup(lambda: [project.removeMapLayer(lyr.id()) for lyr in self.layers.values()])

        plugin = UtilityNetworkPlugin(self.iface)
        plugin.initGui()
        plugin.show_associations_panel()
        self.assertIsNotNone(plugin.associations_panel_widget)
        # Exercise the lookup + tracker creation that validate_topology() uses,
        # without its TopologyDialog.exec() - that's a modal dialog, which
        # would hang a headless test waiting for someone to close it.
        discovered = plugin._active_network_layers()
        self.assertEqual(set(discovered), set(self.layers))
        self.assertIsNotNone(plugin._ensure_dirty_tracker(discovered))
        self.assertIsNotNone(plugin.dirty_tracker)
        plugin.unload()
        self.assertIsNone(plugin.associations_panel_widget)
        self.assertIsNone(plugin.dirty_tracker)


if __name__ == "__main__":
    unittest.main()
