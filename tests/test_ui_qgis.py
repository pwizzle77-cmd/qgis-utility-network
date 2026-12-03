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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsFeatureRequest, QgsGeometry,
    QgsPointXY, QgsProject, QgsRectangle, QgsVectorLayer,
)
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtWidgets import QDialog, QMainWindow
from qun_under_test.config.classification import starter_classification
from qun_under_test.config.rules import CONSTRAINT
from qun_under_test.core import associations as A
from qun_under_test.core import session
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.plugin import UtilityNetworkPlugin
from qun_under_test.ui.associations_panel import AssociationsPanel, _PickFeatureTool
from qun_under_test.ui.rules_dialog import RulesDialog
from qun_under_test.ui.subnetworks_dialog import SubnetworksDialog
from qun_under_test.ui.terminal_config_dialog import TerminalConfigDialog
from qun_under_test.ui.topology_dialog import TopologyDialog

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

    def addToolBar(self, name):
        return self._win.addToolBar(name)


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

    def test_connectivity_pick_flow_prompts_for_terminals_when_the_asset_type_has_them(self):
        from unittest.mock import patch
        from qun_under_test.config.terminals import TerminalConfigurationSet, UPSTREAM_TO_DOWNSTREAM
        from qun_under_test.core import terminals as Tm

        at, tc = self.layers["AssetTypes"], self.layers["TerminalConfigurations"]
        transformer_row = next(f for f in at.getFeatures()
                               if f["network_class"] == "Device" and f["asset_type"] == "Pad Mounted")
        transformer_group, transformer_type = (
            transformer_row["asset_group_code"], transformer_row["asset_type_code"])
        cs = TerminalConfigurationSet()
        config = cs.add("Transformer")
        high = cs.add_terminal(config.id, "High Side", is_upstream=True)
        low = cs.add_terminal(config.id, "Low Side")
        cs.add_path(config.id, high.id, low.id, UPSTREAM_TO_DOWNSTREAM)
        Tm.save_terminal_configuration(tc, config)
        Tm.assign_terminal_configuration(at, "Electric", "Device", transformer_group,
                                        transformer_type, config.id)

        panel = AssociationsPanel(self.iface, self.layers, self.layers["Associations"], at, tc)
        self.addCleanup(panel.stop)
        transformer = _add_point(self.device, 0, 0)
        group_idx = self.device.fields().indexFromName("assetgroup")
        type_idx = self.device.fields().indexFromName("assettype")
        self.device.dataProvider().changeAttributeValues(
            {transformer: {group_idx: transformer_group, type_idx: transformer_type}})
        fuse = _add_point(self.device, 1, 1)
        panel.type_combo.setCurrentText(A.CONNECTIVITY)
        panel._start_picking()

        with patch("qun_under_test.ui.associations_panel.QInputDialog.getItem",
                  return_value=("Low Side", True)):
            panel._on_picked("Electric_Device", transformer)
            panel._on_picked("Electric_Device", fuse)

        rows = A.associations_for(self.layers["Associations"], "Electric_Device", transformer, A.CONNECTIVITY)
        self.assertEqual(len(rows), 1)
        feature = next(self.layers["Associations"].getFeatures())
        self.assertEqual(feature["from_terminal"], low.id)

    def test_terminal_config_dialog_create_edit_and_delete_round_trips_to_the_table(self):
        from unittest.mock import patch
        tc = self.layers["TerminalConfigurations"]
        dialog = TerminalConfigDialog(self.iface, tc)
        self.assertEqual(len(dialog.configs), 0)

        with patch("qun_under_test.ui.terminal_config_dialog.QInputDialog.getText",
                  return_value=("Transformer", True)):
            dialog._add_config()
        self.assertEqual([c.name for c in dialog.configs.values()], ["Transformer"])
        config_id = dialog.current_id

        with patch("qun_under_test.ui.terminal_config_dialog.QInputDialog.getText",
                  side_effect=[("High Side", True), ("Low Side", True)]):
            dialog._add_terminal()
            dialog.upstream_check.setChecked(False)
            dialog._add_terminal()
        self.assertEqual({t.name for t in dialog._current().terminals}, {"High Side", "Low Side"})

        dialog.from_combo.setCurrentIndex(0)
        dialog.to_combo.setCurrentIndex(1)
        dialog._add_path()
        self.assertEqual(len(dialog._current().paths), 1)

        from qun_under_test.core import terminals as Tm
        saved = Tm.load_terminal_configurations(tc)
        self.assertEqual(len(saved), 1)
        self.assertEqual(len(saved[config_id].terminals), 2)
        self.assertEqual(len(saved[config_id].paths), 1)

        dialog.path_list.setCurrentRow(0)
        dialog._remove_path()
        self.assertEqual(dialog._current().paths, [])

        dialog.terminal_list.setCurrentRow(0)
        dialog._remove_terminal()
        self.assertEqual(len(dialog._current().terminals), 1)

        from qgis.PyQt.QtWidgets import QMessageBox
        with patch("qun_under_test.ui.terminal_config_dialog.QMessageBox.question",
                  return_value=QMessageBox.StandardButton.Yes):
            dialog._remove_config()
        self.assertEqual(tc.featureCount(), 0)
        self.assertEqual(dialog.configs, {})

    def test_rules_dialog_network_rule_add_toggle_and_remove_round_trip_to_the_table(self):
        from unittest.mock import MagicMock, patch
        from qgis.PyQt.QtWidgets import QDialog as _QDialog
        dialog = RulesDialog(self.iface, self.layers)
        before = self.layers["NetworkRules"].featureCount()

        fake_form = MagicMock()
        fake_form.exec.return_value = _QDialog.DialogCode.Accepted
        fake_form.values.return_value = dict(
            rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
            from_asset_group="Transformer", from_asset_type=None,
            to_domain="Electric", to_class="Device", to_asset_group="Switch", to_asset_type=None,
            description="xfmr to switch", enabled=True)
        with patch("qun_under_test.ui.rules_dialog._NetworkRuleForm", return_value=fake_form):
            dialog._add_network_rule()
        self.assertEqual(len(dialog.rule_set.network_rules), before + 1)
        self.assertEqual(self.layers["NetworkRules"].featureCount(), before + 1)

        rule = dialog._selected_network_rule()
        self.assertEqual(rule.description, "xfmr to switch")
        dialog._toggle_network_rule()
        rule = dialog._selected_network_rule()
        self.assertFalse(rule.enabled)
        reloaded = next(f for f in self.layers["NetworkRules"].getFeatures() if f["rule_id"] == rule.id)
        self.assertFalse(reloaded["enabled"])

        dialog._remove_network_rule()
        self.assertNotIn(rule.id, dialog.rule_set.network_rules)
        self.assertEqual(self.layers["NetworkRules"].featureCount(), before)

    def test_rules_dialog_attribute_rule_applies_and_clears_a_real_constraint(self):
        from unittest.mock import MagicMock, patch
        from qgis.core import QgsFieldConstraints
        from qgis.PyQt.QtWidgets import QDialog as _QDialog
        dialog = RulesDialog(self.iface, self.layers)
        before = self.layers["AttributeRules"].featureCount()

        fake_form = MagicMock()
        fake_form.exec.return_value = _QDialog.DialogCode.Accepted
        fake_form.values.return_value = dict(
            kind=CONSTRAINT, domain="Electric", network_class="Device", asset_group=None,
            asset_type=None, field_name="lifecyclestatus",
            expression="\"lifecyclestatus\" IS NOT NULL", description="", enabled=True)
        with patch("qun_under_test.ui.rules_dialog._AttributeRuleForm", return_value=fake_form):
            dialog._add_attribute_rule()
        self.assertEqual(self.layers["AttributeRules"].featureCount(), before + 1)

        idx = self.device.fields().indexFromName("lifecyclestatus")
        self.assertIn("lifecyclestatus", self.device.constraintExpression(idx))
        self.assertTrue(self.device.fieldConstraints(idx)
                        & QgsFieldConstraints.Constraint.ConstraintExpression)

        dialog._remove_attribute_rule()
        self.assertEqual(self.device.constraintExpression(idx), "")
        self.assertEqual(self.layers["AttributeRules"].featureCount(), before)

    def test_subnetworks_dialog_tier_subnetwork_controller_and_update_flow(self):
        from unittest.mock import patch
        from qgis.PyQt.QtWidgets import QMessageBox as _QMessageBox
        line = self.layers["Electric_Line"]
        controller_fid = _add_point(self.device, 0, 0)
        _add_line(line, [(0, 0), (10, 0)])
        _add_point(self.device, 10, 0)

        dialog = SubnetworksDialog(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(dialog.stop)

        with patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getItem",
                  return_value=("Electric", True)), \
             patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getText",
                  return_value=("Distribution", True)), \
             patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getInt", return_value=(1, True)):
            dialog._add_tier()
        self.assertEqual(self.layers["Tiers"].featureCount(), 1)

        with patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getText",
                  return_value=("Feeder 101", True)):
            dialog._add_subnetwork()
        subnetwork = dialog._selected_subnetwork()
        self.assertEqual(subnetwork.name, "Feeder 101")

        dialog._start_picking_controller()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_controller_picked("Electric_Device", controller_fid)
        self.assertEqual(subnetwork.controllers[0].fid, controller_fid)
        self.assertIsNone(dialog._tool)

        dialog._update_subnetwork()
        self.assertEqual(subnetwork.feature_count, 3)
        self.assertAlmostEqual(subnetwork.line_length, 10.0)
        self.assertEqual(self.layers["Electric_SubnetLine"].featureCount(), 1)

        dialog.controller_list.setCurrentRow(0)
        dialog._remove_controller()
        self.assertEqual(subnetwork.controllers, [])

        dialog._remove_subnetwork()
        self.assertEqual(dialog.tier_set.subnetworks, {})

        with patch("qun_under_test.ui.subnetworks_dialog.QMessageBox.question",
                  return_value=_QMessageBox.StandardButton.Yes):
            dialog._remove_tier()
        self.assertEqual(self.layers["Tiers"].featureCount(), 0)

    def test_subnetworks_dialog_barrier_bounds_the_update(self):
        from unittest.mock import patch
        line = self.layers["Electric_Line"]
        controller_fid = _add_point(self.device, 0, 0)
        _add_line(line, [(0, 0), (10, 0)])
        barrier_fid = _add_point(self.device, 10, 0)
        _add_line(line, [(10, 0), (20, 0)])
        _add_point(self.device, 20, 0)

        dialog = SubnetworksDialog(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(dialog.stop)
        with patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getItem",
                  return_value=("Electric", True)), \
             patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getText",
                  return_value=("Distribution", True)), \
             patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getInt", return_value=(1, True)):
            dialog._add_tier()
        with patch("qun_under_test.ui.subnetworks_dialog.QInputDialog.getText",
                  return_value=("Feeder 101", True)):
            dialog._add_subnetwork()
        subnetwork = dialog._selected_subnetwork()
        dialog._start_picking_controller()
        dialog._on_controller_picked("Electric_Device", controller_fid)

        dialog._update_subnetwork()
        self.assertEqual(subnetwork.feature_count, 5)  # reaches the far device with no barrier

        dialog._start_picking_barrier()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_barrier_picked("Electric_Device", barrier_fid)
        self.assertEqual(dialog.barrier_list.count(), 1)
        self.assertIsNone(dialog._tool)

        dialog._update_subnetwork()
        self.assertEqual(subnetwork.feature_count, 3)  # controller, first line, barrier - no further

        dialog.barrier_list.setCurrentRow(0)
        dialog._remove_barrier()
        self.assertEqual(subnetwork.barriers, [])

    def test_trace_dialog_connected_trace_selects_the_result_on_the_map(self):
        from qun_under_test.ui.trace_dialog import TraceDialog
        line = self.layers["Electric_Line"]
        a = _add_point(self.device, 0, 0)
        _add_line(line, [(0, 0), (10, 0)])
        b = _add_point(self.device, 10, 0)
        far = _add_point(self.device, 999, 999)

        dialog = TraceDialog(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(dialog.stop)

        dialog._start_picking_start()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_start_picked("Electric_Device", a)
        self.assertIsNone(dialog._tool)
        self.assertEqual(dialog.start_list.count(), 1)

        dialog._run_trace()
        self.assertIn(b, self.device.selectedFeatureIds())
        self.assertNotIn(far, self.device.selectedFeatureIds())
        self.assertIn(a, self.device.selectedFeatureIds())

        dialog.summary_table_combo.setCurrentText("Electric_Device")
        dialog.summary_function_combo.setCurrentIndex(
            dialog.summary_function_combo.findData("count"))
        dialog._calculate_summary()
        self.assertIn("2", dialog.summary_label.text())  # a and b are Device features, far is excluded

    def test_trace_dialog_barrier_blocks_the_trace(self):
        from qun_under_test.ui.trace_dialog import TraceDialog
        line = self.layers["Electric_Line"]
        a = _add_point(self.device, 0, 0)
        _add_line(line, [(0, 0), (10, 0)])
        b = _add_point(self.device, 10, 0)
        _add_line(line, [(10, 0), (20, 0)])
        c = _add_point(self.device, 20, 0)

        dialog = TraceDialog(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(dialog.stop)
        dialog._start_picking_start()
        dialog._on_start_picked("Electric_Device", a)
        dialog._start_picking_barrier()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_barrier_picked("Electric_Device", b)
        self.assertEqual(dialog.barrier_list.count(), 1)

        dialog._run_trace()
        self.assertNotIn(c, self.device.selectedFeatureIds())
        self.assertIn("1 barrier(s) reached", dialog.status_label.text())

    def test_trace_dialog_opens_modeless_so_the_map_can_be_clicked(self):
        from qgis.core import QgsProject
        project = QgsProject.instance()
        for layer in self.layers.values():
            project.addMapLayer(layer, False)
        self.addCleanup(lambda: [project.removeMapLayer(lyr.id()) for lyr in list(self.layers.values())
                                 if lyr and project.mapLayer(lyr.id()) is not None])

        plugin = UtilityNetworkPlugin(self.iface)
        plugin.initGui()
        self.addCleanup(plugin.unload)
        plugin.run_trace()
        dialog = plugin.trace_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.isModal())
        dialog._start_picking_start()
        self.assertIs(self.canvas.mapTool(), dialog._tool)

        plugin.run_trace()
        self.assertIs(plugin.trace_dialog, dialog)

        dialog.close()
        self.assertIsNone(plugin.trace_dialog)
        self.assertIsNone(self.canvas.mapTool())

    def test_trace_dialog_shortest_path_needs_exactly_two_points(self):
        from unittest.mock import patch
        from qun_under_test.ui.trace_dialog import TraceDialog
        a = _add_point(self.device, 0, 0)
        dialog = TraceDialog(self.iface, self.layers, self.layers["Associations"])
        self.addCleanup(dialog.stop)
        dialog.trace_type_combo.setCurrentIndex(
            dialog.trace_type_combo.findData("shortest_path"))
        dialog._on_start_picked("Electric_Device", a)
        with patch("qun_under_test.ui.trace_dialog.QMessageBox.information") as info:
            dialog._run_trace()  # only one starting point, too few for shortest path
            info.assert_called_once()
        self.assertIsNone(dialog._last_result)

    def test_templates_dialog_add_create_feature_and_apply_to_existing(self):
        from qun_under_test.ui.templates_dialog import TemplatesDialog
        at = self.layers["AssetTypes"]
        device_type = next(f for f in at.getFeatures() if f["network_class"] == "Device")
        group, kind = int(device_type["asset_group_code"]), int(device_type["asset_type_code"])

        dialog = TemplatesDialog(self.iface, self.layers)
        self.addCleanup(dialog.stop)

        form_values = dict(name="Standard Transformer", table_name="Electric_Device",
                           asset_group_code=group, asset_type_code=kind,
                           defaults={"lifecyclestatus": "In Service"})
        from unittest.mock import patch
        with patch("qun_under_test.ui.templates_dialog._TemplateForm") as FormClass:
            form_instance = FormClass.return_value
            form_instance.exec.return_value = QDialog.DialogCode.Accepted
            form_instance.values.return_value = form_values
            dialog._add_template()
        self.assertEqual(self.layers["FeatureTemplates"].featureCount(), 1)
        template = dialog._selected_template()
        self.assertEqual(template.name, "Standard Transformer")

        dialog._start_creating()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_point_picked(template, QgsPointXY(50, 50))
        self.assertIsNone(dialog._tool)
        created = next(f for f in self.device.getFeatures()
                      if f.geometry().asPoint() == QgsPointXY(50, 50))
        self.assertEqual(created["assetgroup"], group)
        self.assertEqual(created["lifecyclestatus"], "In Service")

        existing = _add_point(self.device, 0, 0)
        dialog._start_applying()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._on_apply_picked(template, existing)
        self.assertIsNone(dialog._tool)
        self.assertEqual(self.device.getFeature(existing)["assetgroup"], group)

        dialog._remove_template()
        self.assertEqual(self.layers["FeatureTemplates"].featureCount(), 0)

    def test_templates_dialog_new_feature_digitizes_a_line(self):
        from unittest.mock import patch
        from qun_under_test.ui.templates_dialog import TemplatesDialog
        dialog = TemplatesDialog(self.iface, self.layers)
        self.addCleanup(dialog.stop)
        line_type = next(f for f in self.layers["AssetTypes"].getFeatures()
                         if f["network_class"] == "Line")
        group = int(line_type["asset_group_code"])
        form_values = dict(name="Standard Line", table_name="Electric_Line",
                           asset_group_code=group,
                           asset_type_code=int(line_type["asset_type_code"]), defaults={})
        with patch("qun_under_test.ui.templates_dialog._TemplateForm") as FormClass:
            form_instance = FormClass.return_value
            form_instance.exec.return_value = QDialog.DialogCode.Accepted
            form_instance.values.return_value = form_values
            dialog._add_template()
        line = self.layers["Electric_Line"]
        dialog._start_creating()
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._tool.add_vertex(QgsPointXY(0, 0))
        dialog._tool.finish()
        self.assertIn("two vertices", dialog.status_label.text())
        self.assertEqual(line.featureCount(), 0)
        self.assertIs(self.canvas.mapTool(), dialog._tool)
        dialog._tool.cancel()
        self.assertIsNone(dialog._tool)
        self.assertEqual(line.featureCount(), 0)

        dialog._start_creating()
        dialog._tool.add_vertex(QgsPointXY(0, 0))
        dialog._tool.add_vertex(QgsPointXY(10, 0))
        dialog._tool.finish()
        self.assertIsNone(dialog._tool)
        created = next(line.getFeatures())
        self.assertEqual(created.geometry().asPolyline(), [QgsPointXY(0, 0), QgsPointXY(10, 0)])
        self.assertEqual(created["assetgroup"], group)

    def test_templates_dialog_new_feature_refuses_a_polygon_layer(self):
        from unittest.mock import patch
        from qun_under_test.ui.templates_dialog import TemplatesDialog
        dialog = TemplatesDialog(self.iface, self.layers)
        self.addCleanup(dialog.stop)
        form_values = dict(name="Boundary", table_name="StructureBoundary",
                           asset_group_code=1, asset_type_code=1, defaults={})
        with patch("qun_under_test.ui.templates_dialog._TemplateForm") as FormClass:
            form_instance = FormClass.return_value
            form_instance.exec.return_value = QDialog.DialogCode.Accepted
            form_instance.values.return_value = form_values
            dialog._add_template()
        with patch("qun_under_test.ui.templates_dialog.QMessageBox.information") as info:
            dialog._start_creating()
            info.assert_called_once()
        self.assertIsNone(dialog._tool)

    def test_classification_dialog_add_rename_remove_group_and_type(self):
        from unittest.mock import patch
        from qun_under_test.ui.classification_dialog import ClassificationDialog
        dialog = ClassificationDialog(self.iface, self.layers)
        dialog.pair_combo.setCurrentText("Electric/Device")
        starter_count = dialog.group_list.count()
        self.assertGreater(starter_count, 3)
        self.assertEqual(dialog.group_list.item(0).text(), "Transformer")

        with patch("qun_under_test.ui.classification_dialog.QInputDialog.getText",
                  return_value=("Capacitor Bank", True)):
            dialog._add_group()
        self.assertEqual(dialog.group_list.count(), starter_count + 1)

        dialog.group_list.setCurrentRow(dialog.group_list.count() - 1)
        with patch("qun_under_test.ui.classification_dialog.QInputDialog.getText",
                  side_effect=[("Fixed Bank", True), ("", True)]):
            dialog._add_type()
        self.assertEqual(dialog.type_list.count(), 1)
        self.assertEqual(dialog.type_list.item(0).text(), "Fixed Bank (1)")

        with patch("qun_under_test.ui.classification_dialog.QInputDialog.getText",
                  return_value=("Fixed Capacitor Bank", True)):
            dialog._rename_type()
        self.assertEqual(dialog.type_list.item(0).text(), "Fixed Capacitor Bank (1)")

        from qgis.PyQt.QtWidgets import QMessageBox as _QMessageBox
        with patch("qun_under_test.ui.classification_dialog.QMessageBox.question",
                  return_value=_QMessageBox.StandardButton.Yes):
            dialog._remove_group()
        self.assertEqual(dialog.group_list.count(), starter_count)

        # saved immediately, not just in memory
        from qun_under_test.core import classification as C
        reloaded = C.load_classification_set(
            self.layers, self.layers["AssetGroups"], self.layers["AssetTypes"])
        self.assertIsNone(reloaded.domains["Electric"].classes["Device"].group("Capacitor Bank"))

    def test_classification_dialog_remove_warning_counts_features_in_use(self):
        from unittest.mock import patch
        from qgis.PyQt.QtWidgets import QMessageBox as _QMessageBox
        from qun_under_test.ui.classification_dialog import ClassificationDialog
        _add_point(self.device, 0, 0)  # unclassified, doesn't count
        feature = QgsFeature(self.device.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(1, 1)))
        feature.setAttribute("assetgroup", 1)
        feature.setAttribute("assettype", 1)
        self.device.dataProvider().addFeatures([feature])

        dialog = ClassificationDialog(self.iface, self.layers)
        dialog.pair_combo.setCurrentText("Electric/Device")
        starter_count = dialog.group_list.count()
        dialog.group_list.setCurrentRow(0)  # Transformer (code 1)
        with patch("qun_under_test.ui.classification_dialog.QMessageBox.question",
                  return_value=_QMessageBox.StandardButton.No) as question:
            dialog._remove_group()
        message = question.call_args[0][2]
        self.assertIn("1 feature(s)", message)
        self.assertEqual(dialog.group_list.count(), starter_count)  # cancelled (No), nothing removed

        dialog.group_list.setCurrentRow(1)  # Switch (code 2): nothing uses it
        with patch("qun_under_test.ui.classification_dialog.QMessageBox.question",
                  return_value=_QMessageBox.StandardButton.No) as question:
            dialog._remove_group()
        self.assertIn("No feature currently uses it", question.call_args[0][2])

    def test_classification_dialog_terminal_config_id_survives_an_edit(self):
        from qun_under_test.core.terminals import assign_terminal_configuration, save_terminal_configuration
        from qun_under_test.config.terminals import TerminalConfiguration
        from qun_under_test.ui.classification_dialog import ClassificationDialog
        from qun_under_test.core import classification as C

        save_terminal_configuration(self.layers["TerminalConfigurations"], TerminalConfiguration(1, "Test"))
        assign_terminal_configuration(self.layers["AssetTypes"], "Electric", "Device", 1, 1, 1)

        dialog = ClassificationDialog(self.iface, self.layers)
        dialog.pair_combo.setCurrentText("Electric/Device")
        dialog._save()  # a save with no edits should still leave it alone

        row = next(self.layers["AssetTypes"].getFeatures(QgsFeatureRequest().setFilterExpression(
            '"network_class" = \'Device\' AND "asset_group_code" = 1 AND "asset_type_code" = 1')))
        self.assertEqual(row["terminal_config_id"], 1)

    def test_network_rule_form_group_type_combos_cascade_from_domain_class(self):
        from qun_under_test.ui.rules_dialog import _NetworkRuleForm
        form = _NetworkRuleForm(self.win, self.layers, self.layers["AssetGroups"], self.layers["AssetTypes"])
        self.addCleanup(form.deleteLater)
        form.from_domain.setCurrentText("Electric")
        form.from_class.setCurrentText("Device")
        groups = {g.name for g in starter_classification(["Electric"]).domains["Electric"].classes["Device"].asset_groups}
        self.assertEqual({form.from_group.itemText(i) for i in range(form.from_group.count())},
                         {"(any)"} | groups)
        form.from_group.setCurrentIndex(form.from_group.findText("Switch"))
        switch = starter_classification(["Electric"]).domains["Electric"].classes["Device"].group("Switch")
        self.assertEqual({form.from_type.itemText(i) for i in range(form.from_type.count())},
                         {"(any)"} | {t.name for t in switch.asset_types})

    def test_network_rule_form_preserves_a_stale_asset_group_on_edit(self):
        from qun_under_test.config.rules import NetworkRule
        from qun_under_test.ui.rules_dialog import _NetworkRuleForm
        rule = NetworkRule(1, "connectivity", "Electric", "Device", "Electric", "Device",
                           from_asset_group="GhostGroup", from_asset_type="GhostType")
        form = _NetworkRuleForm(self.win, self.layers, self.layers["AssetGroups"],
                               self.layers["AssetTypes"], rule)
        self.addCleanup(form.deleteLater)
        self.assertEqual(form.from_group.currentText(), "GhostGroup")
        self.assertEqual(form.from_type.currentText(), "GhostType")
        values = form.values()
        self.assertEqual(values["from_asset_group"], "GhostGroup")
        self.assertEqual(values["from_asset_type"], "GhostType")

    def test_attribute_rule_form_field_picker_lists_the_layers_real_fields(self):
        from qun_under_test.ui.rules_dialog import _AttributeRuleForm
        form = _AttributeRuleForm(self.win, self.layers, self.layers["AssetGroups"], self.layers["AssetTypes"])
        self.addCleanup(form.deleteLater)
        form.domain.setCurrentText("Electric")
        form.network_class.setCurrentText("Device")
        self.assertIn("lifecyclestatus", {form.field_name.itemText(i) for i in range(form.field_name.count())})

    def test_template_form_preserves_a_stale_asset_group_code_on_edit(self):
        from qun_under_test.config.templates import FeatureTemplate
        from qun_under_test.ui.templates_dialog import _TemplateForm
        template = FeatureTemplate(1, "Stale", "Electric_Device", 999, 999, {})
        form = _TemplateForm(self.win, session.spatial_layers(self.layers),
                            self.layers["AssetGroups"], self.layers["AssetTypes"], template)
        self.addCleanup(form.deleteLater)
        self.assertEqual(form.asset_group.currentData(), 999)
        self.assertEqual(form.asset_type.currentData(), 999)
        values = form.values()
        self.assertEqual(values["asset_group_code"], 999)
        self.assertEqual(values["asset_type_code"], 999)

    def test_template_form_group_combo_cascades_from_table_name(self):
        from qun_under_test.ui.templates_dialog import _TemplateForm
        form = _TemplateForm(self.win, session.spatial_layers(self.layers),
                            self.layers["AssetGroups"], self.layers["AssetTypes"])
        self.addCleanup(form.deleteLater)
        form.table_name.setCurrentText("Electric_Device")
        groups = {g.name for g in starter_classification(["Electric"]).domains["Electric"].classes["Device"].asset_groups}
        self.assertEqual({form.asset_group.itemText(i) for i in range(form.asset_group.count())}, groups)
        values = form.values()
        self.assertIsInstance(values["asset_group_code"], int)
        self.assertIsInstance(values["asset_type_code"], int)

    def test_template_form_defaults_table_field_picker_excludes_classification_fields(self):
        from qun_under_test.ui.templates_dialog import _TemplateForm
        form = _TemplateForm(self.win, session.spatial_layers(self.layers),
                            self.layers["AssetGroups"], self.layers["AssetTypes"])
        self.addCleanup(form.deleteLater)
        form.table_name.setCurrentText("Electric_Device")
        fields = form.defaults_table._field_names
        self.assertNotIn("assetgroup", fields)
        self.assertNotIn("assettype", fields)
        self.assertIn("lifecyclestatus", fields)

        form.defaults_table.add_row("lifecyclestatus", "In Service")
        form.defaults_table.add_row("enabled", "true")
        self.assertEqual(form.values()["defaults"], {"lifecyclestatus": "In Service", "enabled": "true"})

    def test_template_form_defaults_table_preserves_a_stale_field_on_edit(self):
        from qun_under_test.config.templates import FeatureTemplate
        from qun_under_test.ui.templates_dialog import _TemplateForm
        template = FeatureTemplate(1, "Stale Defaults", "Electric_Device", 1, 1,
                                   {"lifecyclestatus": "Spare", "no_such_field": "whatever"})
        form = _TemplateForm(self.win, session.spatial_layers(self.layers),
                            self.layers["AssetGroups"], self.layers["AssetTypes"], template)
        self.addCleanup(form.deleteLater)
        self.assertEqual(form.values()["defaults"],
                         {"lifecyclestatus": "Spare", "no_such_field": "whatever"})

    def test_template_form_switching_table_name_clears_default_rows(self):
        from qun_under_test.config.templates import FeatureTemplate
        from qun_under_test.ui.templates_dialog import _TemplateForm
        template = FeatureTemplate(1, "T", "Electric_Device", 1, 1, {"lifecyclestatus": "Spare"})
        form = _TemplateForm(self.win, session.spatial_layers(self.layers),
                            self.layers["AssetGroups"], self.layers["AssetTypes"], template)
        self.addCleanup(form.deleteLater)
        form.table_name.setCurrentText("Electric_Line")
        self.assertEqual(form.defaults_table.table.rowCount(), 0)
        self.assertIn("lifecyclestatus", form.defaults_table._field_names)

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

    def test_plugin_rewires_classification_widgets_on_project_read_and_manual_refresh(self):
        from unittest.mock import patch
        project = QgsProject.instance()
        for layer in self.layers.values():
            project.addMapLayer(layer, False)

        # Simulate reopening without the saved project: a fresh layer
        # object for the same GeoPackage table, with a new QGIS layer id.
        path = self.layers["Electric_Device"].dataProvider().dataSourceUri().split("|")[0]
        fresh_device = QgsVectorLayer(f"{path}|layername=Electric_Device", "Electric_Device", "ogr")
        old_device_id = self.layers["Electric_Device"].id()
        layer_ids = [lyr.id() for lyr in self.layers.values() if lyr.id() != old_device_id]
        layer_ids.append(fresh_device.id())
        self.addCleanup(lambda: [project.removeMapLayer(lid) for lid in layer_ids])

        project.removeMapLayer(old_device_id)
        project.addMapLayer(fresh_device, False)
        before = fresh_device.editorWidgetSetup(fresh_device.fields().indexFromName("assetgroup"))
        self.assertNotEqual(before.type(), "ValueRelation")

        plugin = UtilityNetworkPlugin(self.iface)
        plugin.initGui()
        self.addCleanup(plugin.unload)

        plugin._on_project_read()
        after = fresh_device.editorWidgetSetup(fresh_device.fields().indexFromName("assetgroup"))
        self.assertEqual(after.type(), "ValueRelation")

        with patch("qun_under_test.plugin.QMessageBox.information") as info:
            plugin.refresh_classification_widgets()
            info.assert_called_once()

    def _icon_signature(self, icon):
        image = icon.pixmap(32, 32).toImage()
        self.assertFalse(image.isNull())
        return tuple(image.pixel(x, y)
                     for y in range(0, image.height(), 4)
                     for x in range(0, image.width(), 4))

    def test_plugin_has_its_own_named_toolbar_with_every_action_on_it(self):
        """A dedicated toolbar, not the generic shared one addToolBarIcon()
        would use: a stable objectName is what lets a ribbon-customizer
        (e.g. Keystone's "Customize Ribbon") list and assign it by name,
        the same way it already does for every other plugin's own toolbar -
        the generic shared "Plugins Toolbar" only ever listed as itself,
        with no way to single out this plugin's actions from any other's."""
        plugin = UtilityNetworkPlugin(self.iface)
        plugin.initGui()
        self.assertEqual(plugin.toolbar.objectName(), "UtilityNetworkManagerToolBar")
        self.assertGreater(len(plugin.actions), 0)
        self.assertEqual(list(plugin.toolbar.actions()), plugin.actions)
        signatures = [self._icon_signature(action.icon()) for action in plugin.actions]
        self.assertEqual(len(set(signatures)), len(signatures))
        self.assertIn(plugin.toolbar, self.win.findChildren(type(plugin.toolbar)))
        plugin.unload()
        self.assertIsNone(plugin.toolbar)


if __name__ == "__main__":
    unittest.main()
