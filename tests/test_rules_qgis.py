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
    QgsApplication, QgsCoordinateReferenceSystem, QgsFeature, QgsFieldConstraints,
    QgsGeometry, QgsPointXY,
)
from qun_under_test.config.classification import starter_classification
from qun_under_test.config.rules import CALCULATION, CONSTRAINT, RuleSet, starter_rules
from qun_under_test.core import associations as A
from qun_under_test.core import rules as R
from qun_under_test.core import topology as T
from qun_under_test.core.backend import GeoPackageTarget
from qun_under_test.core.schema import create_utility_network

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _helpers import cleanup_gpkg


class RuleSetModelTests(unittest.TestCase):
    """Pure Python: config/rules.py, independent of QGIS."""

    def test_network_rule_matches_either_direction(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type="connectivity", from_domain="Electric", from_class="Device",
                            from_asset_group="Transformer", to_domain="Electric", to_class="Device",
                            to_asset_group="Switch")
        self.assertTrue(rs.connection_is_allowed(
            "connectivity", "Electric", "Device", "Transformer", "Pad Mounted",
            "Electric", "Device", "Switch", "Fuse"))
        self.assertTrue(rs.connection_is_allowed(  # reverse order
            "connectivity", "Electric", "Device", "Switch", "Fuse",
            "Electric", "Device", "Transformer", "Pad Mounted"))

    def test_unlisted_pair_is_rejected_once_any_rule_of_that_type_exists(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type="connectivity", from_domain="Electric", from_class="Device",
                            from_asset_group="Transformer", to_domain="Electric", to_class="Device",
                            to_asset_group="Switch")
        self.assertFalse(rs.connection_is_allowed(
            "connectivity", "Electric", "Device", "Transformer", "Pad Mounted",
            "Electric", "Device", "Transformer", "Pole Mounted"))

    def test_an_association_type_with_no_rules_at_all_is_unrestricted(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type="connectivity", from_domain="Electric", from_class="Device",
                            to_domain="Electric", to_class="Device")
        self.assertTrue(rs.connection_is_allowed(
            "containment", "Electric", "Assembly", "Pole", None,
            "Electric", "Device", "Transformer", "Pad Mounted"))

    def test_disabled_rule_does_not_count(self):
        rs = RuleSet()
        rule = rs.add_network_rule(rule_type="connectivity", from_domain="Electric", from_class="Device",
                                   to_domain="Electric", to_class="Device", enabled=False)
        self.assertTrue(rs.connection_is_allowed(  # no *enabled* rule -> unrestricted, not rejected
            "connectivity", "Electric", "Device", "A", "B", "Electric", "Device", "C", "D"))

    def test_attribute_rule_scope_matching(self):
        rs = RuleSet()
        rule = rs.add_attribute_rule(kind=CONSTRAINT, domain="Electric", network_class="Device",
                                     asset_group="Transformer", field_name="lifecyclestatus",
                                     expression="1=1")
        self.assertTrue(rule.applies_to("Electric", "Device", "Transformer", "Pad Mounted"))
        self.assertFalse(rule.applies_to("Electric", "Device", "Switch", "Fuse"))
        self.assertEqual(rs.attribute_rules_for(CONSTRAINT, "Electric", "Device", "Transformer", "x"),
                         [rule])
        self.assertEqual(rs.attribute_rules_for(CONSTRAINT, "Electric", "Device", "Switch", "x"), [])

    def test_starter_rules_are_disabled_and_cover_each_domain(self):
        rs = starter_rules(starter_classification(["Electric", "Water"]))
        self.assertTrue(rs.network_rules)
        self.assertTrue(rs.attribute_rules)
        self.assertTrue(all(not rule.enabled for rule in rs.network_rules.values()))
        self.assertTrue(all(not rule.enabled for rule in rs.attribute_rules.values()))
        self.assertTrue(all(rule.from_asset_group is None and rule.from_asset_type is None
                            for rule in rs.network_rules.values()))
        covered = {rule.from_domain for rule in rs.network_rules.values()}
        self.assertTrue({"Electric", "Water", "Structure"} <= covered)
        self.assertFalse(any(rule.from_class == "SubnetLine" or rule.to_class == "SubnetLine"
                             for rule in rs.network_rules.values()))
        self.assertFalse(any(rule.network_class == "SubnetLine" for rule in rs.attribute_rules.values()))
        self.assertTrue(rs.connection_is_allowed(
            "connectivity", "Electric", "Device", None, None, "Gas", "Device", None, None))

    def test_json_round_trip(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type="containment", from_domain="Electric", from_class="Assembly",
                            to_domain="Electric", to_class="Device", description="Pole holds Transformer")
        rs.add_attribute_rule(kind=CALCULATION, domain="Electric", network_class="Device",
                              field_name="enabled", expression="true")
        again = RuleSet.from_json(rs.to_json())
        self.assertEqual(again.to_dict(), rs.to_dict())


def _add_point(layer, x, y, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    ok, added = layer.dataProvider().addFeatures([feature])
    assert ok, layer.dataProvider().error().message()
    return added[0].id()


class FeatureRulesTests(unittest.TestCase):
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
        cleanup_gpkg(self, path, "layers", "device", "line", "ag", "at", "nr", "ar", "assoc")
        classification = starter_classification(["Electric"])
        self.layers = create_utility_network(GeoPackageTarget(path), classification, self.crs)
        self.device = self.layers["Electric_Device"]
        self.line = self.layers["Electric_Line"]
        self.ag = self.layers["AssetGroups"]
        self.at = self.layers["AssetTypes"]
        self.nr = self.layers["NetworkRules"]
        self.ar = self.layers["AttributeRules"]
        self.assoc = self.layers["Associations"]

        def group_and_type(group_name, type_name):
            group_code = next(f["asset_group_code"] for f in self.ag.getFeatures()
                             if f["network_class"] == "Device" and f["asset_group"] == group_name)
            row = next(f for f in self.at.getFeatures()
                      if f["network_class"] == "Device" and f["asset_group_code"] == group_code
                      and f["asset_type"] == type_name)
            return group_code, row["asset_type_code"]

        self.transformer_group, self.transformer_type = group_and_type("Transformer", "Pad Mounted")
        self.vault_group, self.vault_type = group_and_type("Transformer", "Vault")
        self.switch_group, self.fuse_type = group_and_type("Switch", "Fuse")

    def test_feature_scope_resolves_group_and_type_names(self):
        fid = _add_point(self.device, 0, 0, assetgroup=self.transformer_group,
                         assettype=self.transformer_type)
        self.assertEqual(R.feature_scope(self.device, "Electric_Device", fid, self.ag, self.at),
                         ("Electric", "Device", "Transformer", "Pad Mounted"))

    def test_feature_scope_does_not_cross_into_another_groups_same_numbered_type(self):
        # Transformer's own types (Pad Mounted=1, Pole Mounted=2, Vault=3) and
        # Switch's own types (Air Break=1, Recloser=2, Fuse=3) both start at 1
        # independently - Vault and Fuse share the number 3. A feature in the
        # Transformer group with type code 3 must resolve to "Vault", not "Fuse".
        self.assertEqual(self.vault_type, self.fuse_type)
        fid = _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.vault_type)
        self.assertEqual(R.feature_scope(self.device, "Electric_Device", fid, self.ag, self.at),
                         ("Electric", "Device", "Transformer", "Vault"))

    def test_feature_scope_is_none_for_an_unclassified_table(self):
        self.assertIsNone(R.feature_scope(self.at, "AssetTypes", 1, self.ag, self.at))

    def test_network_rule_persistence_round_trips(self):
        rs = R.load_rule_set(self.nr, self.ar)
        before = self.nr.featureCount()
        rule = rs.add_network_rule(rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
                                   from_asset_group="Transformer", to_domain="Electric", to_class="Device",
                                   to_asset_group="Switch", description="xfmr to switch")
        R.save_network_rule(self.nr, rule)
        self.assertEqual(self.nr.featureCount(), before + 1)
        loaded = R.load_rule_set(self.nr, self.ar)
        self.assertEqual(loaded.network_rules[rule.id].to_dict(), rule.to_dict())

        rule.description = "renamed"
        R.save_network_rule(self.nr, rule)
        self.assertEqual(self.nr.featureCount(), before + 1)  # update, not a second row
        self.assertEqual(R.load_rule_set(self.nr, self.ar).network_rules[rule.id].description, "renamed")

        R.delete_network_rule(self.nr, rule.id)
        self.assertEqual(self.nr.featureCount(), before)

    def test_attribute_rule_persistence_round_trips(self):
        rs = R.load_rule_set(self.nr, self.ar)
        before = self.ar.featureCount()
        rule = rs.add_attribute_rule(kind=CONSTRAINT, domain="Electric", network_class="Device",
                                     asset_group="Transformer", field_name="lifecyclestatus",
                                     expression="\"lifecyclestatus\" IS NOT NULL")
        R.save_attribute_rule(self.ar, rule)
        self.assertEqual(self.ar.featureCount(), before + 1)
        loaded = R.load_rule_set(self.nr, self.ar)
        self.assertEqual(loaded.attribute_rules[rule.id].to_dict(), rule.to_dict())
        R.delete_attribute_rule(self.ar, rule.id)
        self.assertEqual(self.ar.featureCount(), before)

    def test_add_association_is_allowed_by_a_matching_network_rule(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
                            from_asset_group="Transformer", to_domain="Electric", to_class="Device",
                            to_asset_group="Switch")
        a = _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.transformer_type)
        b = _add_point(self.device, 1, 1, assetgroup=self.switch_group, assettype=self.fuse_type)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b,
                          asset_group_table=self.ag, asset_type_table=self.at, rule_set=rs)
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", a), [("Electric_Device", b)])

    def test_add_association_is_rejected_when_no_rule_permits_it(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
                            from_asset_group="Transformer", to_domain="Electric", to_class="Device",
                            to_asset_group="Switch")
        a = _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.transformer_type)
        b = _add_point(self.device, 1, 1, assetgroup=self.transformer_group, assettype=self.vault_type)
        with self.assertRaises(A.AssociationError):
            A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b,
                              asset_group_table=self.ag, asset_type_table=self.at, rule_set=rs)

    def test_add_association_without_a_rule_set_is_unaffected(self):
        a = _add_point(self.device, 0, 0)
        b = _add_point(self.device, 1, 1)
        A.add_association(self.assoc, A.CONNECTIVITY, self.device, a, self.device, b)  # no rule_set at all
        self.assertEqual(A.logical_connections_of(self.assoc, "Electric_Device", a), [("Electric_Device", b)])

    def test_apply_attribute_rules_sets_a_scoped_constraint_and_a_calculation(self):
        rs = RuleSet()
        rs.add_attribute_rule(kind=CONSTRAINT, domain="Electric", network_class="Device",
                              asset_group="Transformer", field_name="lifecyclestatus",
                              expression="\"lifecyclestatus\" IS NOT NULL")
        rs.add_attribute_rule(kind=CALCULATION, domain="Electric", network_class="Device",
                              field_name="enabled", expression="true")
        R.apply_attribute_rules(self.device, "Electric_Device", rs, self.ag, self.at)

        status_idx = self.device.fields().indexFromName("lifecyclestatus")
        expr = self.device.constraintExpression(status_idx)
        self.assertIn("lifecyclestatus", expr)
        self.assertIn(f'"assetgroup" != {self.transformer_group}', expr)  # scoped to Transformer only
        self.assertTrue(self.device.fieldConstraints(status_idx)
                        & QgsFieldConstraints.Constraint.ConstraintExpression)

        enabled_idx = self.device.fields().indexFromName("enabled")
        self.assertEqual(self.device.defaultValueDefinition(enabled_idx).expression(), "true")

        R.clear_attribute_rules(self.device, "Electric_Device", rs)
        self.assertEqual(self.device.constraintExpression(status_idx), "")
        self.assertEqual(self.device.defaultValueDefinition(enabled_idx).expression(), "")

    def test_apply_attribute_rules_ignores_a_different_network_class(self):
        rs = RuleSet()
        rs.add_attribute_rule(kind=CONSTRAINT, domain="Electric", network_class="Line",
                              field_name="lifecyclestatus", expression="1=1")
        R.apply_attribute_rules(self.device, "Electric_Device", rs, self.ag, self.at)
        idx = self.device.fields().indexFromName("lifecyclestatus")
        self.assertEqual(self.device.constraintExpression(idx), "")

    def test_validate_topology_flags_a_coincident_connection_no_rule_permits(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
                            from_asset_group="Transformer", to_domain="Electric", to_class="Line")
        a = _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.transformer_type)
        b = _add_point(self.device, 10, 0, assetgroup=self.switch_group, assettype=self.fuse_type)
        feature = QgsFeature(self.line.fields())
        feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(10, 0)]))
        ok, _added = self.line.dataProvider().addFeatures([feature])
        self.assertTrue(ok)

        spatial = {"Electric_Device": self.device, "Electric_Line": self.line}
        issues = T.validate_topology(spatial, self.assoc, rule_set=rs,
                                    asset_group_table=self.ag, asset_type_table=self.at)
        errors = [i for i in issues if i["severity"] == "error"]
        self.assertEqual(len(errors), 1)  # the device<->device pair, reported once, not twice
        self.assertIn("Electric_Device", errors[0]["message"])

    def test_validate_topology_allows_a_connection_a_rule_permits(self):
        rs = RuleSet()
        rs.add_network_rule(rule_type=A.CONNECTIVITY, from_domain="Electric", from_class="Device",
                            to_domain="Electric", to_class="Device")
        a = _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.transformer_type)
        b = _add_point(self.device, 0, 0, assetgroup=self.switch_group, assettype=self.fuse_type)
        spatial = {"Electric_Device": self.device}
        issues = T.validate_topology(spatial, self.assoc, rule_set=rs,
                                    asset_group_table=self.ag, asset_type_table=self.at)
        self.assertEqual([i for i in issues if i["severity"] == "error"], [])

    def test_validate_topology_without_a_rule_set_is_unaffected(self):
        _add_point(self.device, 0, 0, assetgroup=self.transformer_group, assettype=self.transformer_type)
        spatial = {"Electric_Device": self.device}
        issues = T.validate_topology(spatial, self.assoc)  # no rule_set at all
        self.assertTrue(all(i["severity"] != "error" for i in issues))


if __name__ == "__main__":
    unittest.main()
