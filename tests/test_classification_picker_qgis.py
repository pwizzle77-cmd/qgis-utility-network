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

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem
from qgis.PyQt.QtWidgets import QComboBox
from qun_under_test.config.classification import starter_classification
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network
from qun_under_test.ui import classification_picker as CP

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class ClassificationPickerTests(unittest.TestCase):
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

    def test_domain_and_class_names_come_from_real_layers(self):
        self.assertEqual(CP.domain_names(self.layers), ["Electric", "Structure"])
        self.assertEqual(CP.class_names(self.layers, "Electric"),
                         ["Assembly", "Device", "Junction", "Line", "SubnetLine"])

    def test_group_rows_are_name_code_pairs_for_one_domain_class(self):
        rows = CP.group_rows(self.group_table, "Electric", "Device")
        device = starter_classification(["Electric"]).domains["Electric"].classes["Device"]
        self.assertEqual(dict(rows), {g.name: g.code for g in device.asset_groups})
        self.assertEqual(dict(rows)["Transformer"], 1)
        self.assertEqual(dict(rows)["Switch"], 2)
        self.assertEqual(dict(rows)["Breaker"], 3)

    def test_type_rows_filtered_by_group_code(self):
        rows = CP.type_rows(self.type_table, "Electric", "Device", 1)
        transformer = starter_classification(["Electric"]).domains["Electric"].classes["Device"].group("Transformer")
        by_name = dict(rows)
        self.assertEqual(set(by_name), {t.name for t in transformer.asset_types})
        self.assertEqual(by_name["Pad Mounted"], 1)
        self.assertEqual(by_name["Pole Mounted"], 2)
        self.assertEqual(by_name["Vault"], 3)

    def test_type_rows_with_no_group_spans_every_group(self):
        rows = CP.type_rows(self.type_table, "Electric", "Device", None)
        names = {name for name, _code in rows}
        self.assertIn("Pad Mounted", names)  # Transformer
        self.assertIn("Fuse", names)  # Switch

    def test_populate_group_combo_keeps_a_stale_name_as_a_fallback(self):
        combo = QComboBox()
        CP.populate_group_combo(combo, self.group_table, "Electric", "Device",
                                current="GhostGroup", allow_blank=True)
        self.assertEqual(combo.currentText(), "GhostGroup")

    def test_populate_group_combo_with_no_current_defaults_to_any(self):
        combo = QComboBox()
        CP.populate_group_combo(combo, self.group_table, "Electric", "Device", allow_blank=True)
        self.assertEqual(combo.currentText(), CP.ANY_LABEL)
        self.assertIsNone(combo.currentData())

    def test_wire_cascade_populates_classes_when_domain_changes(self):
        domain, class_, group, type_ = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        CP.wire_cascade(domain, class_, group, type_, self.layers, self.group_table, self.type_table,
                        allow_blank_group=True, allow_blank_type=True)
        self.assertEqual(domain.currentText(), "Electric")
        domain.setCurrentText("Structure")
        self.assertIn(class_.currentText(), CP.class_names(self.layers, "Structure"))

    def test_wire_cascade_populates_types_when_group_changes(self):
        domain, class_, group, type_ = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        CP.wire_cascade(domain, class_, group, type_, self.layers, self.group_table, self.type_table,
                        allow_blank_group=True, allow_blank_type=True)
        class_.setCurrentText("Device")
        index = group.findText("Switch")
        self.assertGreaterEqual(index, 0)
        group.setCurrentIndex(index)
        switch = starter_classification(["Electric"]).domains["Electric"].classes["Device"].group("Switch")
        self.assertEqual({type_.itemText(i) for i in range(type_.count())},
                         {CP.ANY_LABEL} | {t.name for t in switch.asset_types})


if __name__ == "__main__":
    unittest.main()
