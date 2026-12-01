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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY,
)
from qun_under_test.config.classification import starter_classification
from qun_under_test.core import associations as A
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


def _add_point(layer, x, y):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class AssociationsTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "assoc", "device", "assembly", "structure")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.assoc = self.layers["Associations"]
        self.device = self.layers["Electric_Device"]
        self.assembly = self.layers["Electric_Assembly"]
        self.structure = self.layers["StructureJunction"]

    def test_containment_roundtrip(self):
        pole = _add_point(self.assembly, 0, 0)
        transformer = _add_point(self.device, 0, 0)
        A.add_association(self.assoc, A.CONTAINMENT, self.assembly, pole, self.device, transformer)
        self.assertEqual(A.contents_of(self.assoc, "Electric_Assembly", pole),
                         [("Electric_Device", transformer)])
        self.assertEqual(A.containers_of(self.assoc, "Electric_Device", transformer),
                         [("Electric_Assembly", pole)])

    def test_attachment_roundtrip(self):
        structure = _add_point(self.structure, 0, 0)
        transformer = _add_point(self.device, 0, 0)
        A.add_association(self.assoc, A.ATTACHMENT, self.structure, structure, self.device, transformer)
        self.assertEqual(A.attachments_of(self.assoc, "StructureJunction", structure),
                         [("Electric_Device", transformer)])
        self.assertEqual(A.attached_structures_of(self.assoc, "Electric_Device", transformer),
                         [("StructureJunction", structure)])

    def test_logical_connectivity_is_symmetric(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 50, 50)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", a), [("Electric_Device", b)])
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", b), [("Electric_Device", a)])

    def test_duplicate_self_and_missing_feature_are_rejected(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, a)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, 999999)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, "not_a_type", self.device, a, self.device, b)

    def test_remove_association(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)
        A.remove_association(self.assoc, A.CONNECTIVITY, "Electric_Device", a, "Electric_Device", b)
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", a), [])
        with self.assertRaises(A.AssociationError):
            A.remove_association(self.assoc, A.CONNECTIVITY, "Electric_Device", a, "Electric_Device", b)

    def test_containment_tree_is_recursive_and_cycle_safe(self):
        outer = _add_point(self.assembly, 0, 0)
        inner = _add_point(self.assembly, 0, 0)
        device = _add_point(self.device, 0, 0)
        A.add_association(self.assoc, A.CONTAINMENT, self.assembly, outer, self.assembly, inner)
        A.add_association(self.assoc, A.CONTAINMENT, self.assembly, inner, self.device, device)
        tree = A.containment_tree(self.assoc, "Electric_Assembly", outer)
        self.assertEqual(tree["content"][0]["fid"], inner)
        self.assertEqual(tree["content"][0]["content"][0]["fid"], device)

        # a two-node cycle must not recurse forever
        a = _add_point(self.assembly, 5, 5)
        b = _add_point(self.assembly, 6, 6)
        A.add_association(self.assoc, A.CONTAINMENT, self.assembly, a, self.assembly, b)
        A.add_association(self.assoc, A.CONTAINMENT, self.assembly, b, self.assembly, a)
        cyclic_tree = A.containment_tree(self.assoc, "Electric_Assembly", a)  # must return, not hang
        self.assertEqual(cyclic_tree["fid"], a)


if __name__ == "__main__":
    unittest.main()
