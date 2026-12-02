"""Rules Manager: Network Rules (which asset groups/types may connect,
contain or attach to which) and Attribute Rules (a field must satisfy an
expression, or gets recomputed from one) - section 5 of the plugin's spec.
Import/export the whole rule set as JSON; enable/disable without deleting.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

from ..config.rules import ATTRIBUTE_RULE_KINDS, RuleSet
from ..core.schema import ASSOCIATION_TYPES
from .. import util
from ..core import rules as R
from . import classification_picker as CP

RULE_ROLE = Qt.ItemDataRole.UserRole


def _name_or_none(combo) -> str | None:
    text = combo.currentText()
    return None if text == CP.ANY_LABEL else text


def _set_classification(domain_combo, class_combo, group_combo, type_combo,
                        layers_by_table, group_table, type_table,
                        domain, class_name, group, asset_type):
    """Pre-fills an existing rule's four combos directly through the
    picker's own populate functions (not ``setCurrentText``), so a
    domain/class/group/type that's since stopped existing is kept as a
    fallback entry instead of silently swapped for whatever the cascade
    would otherwise default to."""
    CP.populate_domain_combo(domain_combo, layers_by_table, current=domain)
    CP.populate_class_combo(class_combo, layers_by_table, domain, current=class_name)
    CP.populate_group_combo(group_combo, group_table, domain, class_name, current=group, allow_blank=True)
    group_code = group_combo.currentData()
    CP.populate_type_combo(type_combo, type_table, domain, class_name, group_code,
                           current=asset_type, allow_blank=True)


class _NetworkRuleForm(QDialog):
    """Collects one Network Rule's fields; domain/class/asset group/type
    picked from the live classification (``ui/classification_picker.py``),
    not typed by hand."""

    def __init__(self, parent, layers_by_table, group_table, type_table, rule=None):
        super().__init__(parent)
        self.setWindowTitle(util.tr("Network Rule"))
        form = QFormLayout(self)
        self.rule_type = QComboBox()
        self.rule_type.addItems(list(ASSOCIATION_TYPES))
        form.addRow(util.tr("Type"), self.rule_type)

        self.from_domain, self.from_class = QComboBox(), QComboBox()
        self.from_group, self.from_type = QComboBox(), QComboBox()
        self.to_domain, self.to_class = QComboBox(), QComboBox()
        self.to_group, self.to_type = QComboBox(), QComboBox()
        for label, combo in (
            (util.tr("From domain"), self.from_domain), (util.tr("From class"), self.from_class),
            (util.tr("From asset group (any if unset)"), self.from_group),
            (util.tr("From asset type (any if unset)"), self.from_type),
            (util.tr("To domain"), self.to_domain), (util.tr("To class"), self.to_class),
            (util.tr("To asset group (any if unset)"), self.to_group),
            (util.tr("To asset type (any if unset)"), self.to_type),
        ):
            form.addRow(label, combo)

        CP.wire_cascade(self.from_domain, self.from_class, self.from_group, self.from_type,
                       layers_by_table, group_table, type_table,
                       allow_blank_group=True, allow_blank_type=True)
        CP.wire_cascade(self.to_domain, self.to_class, self.to_group, self.to_type,
                       layers_by_table, group_table, type_table,
                       allow_blank_group=True, allow_blank_type=True)

        self.description = QLineEdit()
        form.addRow(util.tr("Description"), self.description)
        self.enabled = QCheckBox(util.tr("Enabled"))
        self.enabled.setChecked(True)
        form.addRow(self.enabled)
        if rule is not None:
            self.rule_type.setCurrentText(rule.rule_type)
            _set_classification(self.from_domain, self.from_class, self.from_group, self.from_type,
                               layers_by_table, group_table, type_table,
                               rule.from_domain, rule.from_class, rule.from_asset_group, rule.from_asset_type)
            _set_classification(self.to_domain, self.to_class, self.to_group, self.to_type,
                               layers_by_table, group_table, type_table,
                               rule.to_domain, rule.to_class, rule.to_asset_group, rule.to_asset_type)
            self.description.setText(rule.description)
            self.enabled.setChecked(rule.enabled)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return dict(
            rule_type=self.rule_type.currentText(),
            from_domain=self.from_domain.currentText(), from_class=self.from_class.currentText(),
            from_asset_group=_name_or_none(self.from_group), from_asset_type=_name_or_none(self.from_type),
            to_domain=self.to_domain.currentText(), to_class=self.to_class.currentText(),
            to_asset_group=_name_or_none(self.to_group), to_asset_type=_name_or_none(self.to_type),
            description=self.description.text().strip(), enabled=self.enabled.isChecked())


def _table_name_for(domain: str, network_class: str) -> str:
    from ..config.classification import STRUCTURE_NETWORK
    return network_class if domain == STRUCTURE_NETWORK else f"{domain}_{network_class}"


class _AttributeRuleForm(QDialog):
    def __init__(self, parent, layers_by_table, group_table, type_table, rule=None):
        super().__init__(parent)
        self.layers_by_table = layers_by_table
        self.setWindowTitle(util.tr("Attribute Rule"))
        form = QFormLayout(self)
        self.kind = QComboBox()
        self.kind.addItems(list(ATTRIBUTE_RULE_KINDS))
        form.addRow(util.tr("Kind"), self.kind)

        self.domain, self.network_class = QComboBox(), QComboBox()
        self.asset_group, self.asset_type = QComboBox(), QComboBox()
        self.field_name = QComboBox()
        for label, combo in (
            (util.tr("Domain"), self.domain), (util.tr("Network class"), self.network_class),
            (util.tr("Asset group (any if unset)"), self.asset_group),
            (util.tr("Asset type (any if unset)"), self.asset_type),
            (util.tr("Field"), self.field_name),
        ):
            form.addRow(label, combo)

        CP.wire_cascade(self.domain, self.network_class, self.asset_group, self.asset_type,
                       layers_by_table, group_table, type_table,
                       allow_blank_group=True, allow_blank_type=True)
        self.domain.currentTextChanged.connect(self._refresh_fields)
        self.network_class.currentTextChanged.connect(self._refresh_fields)
        self._refresh_fields()

        self.expression = QLineEdit()
        self.expression.setToolTip(util.tr(
            "A QGIS expression: a constraint must evaluate true to save; "
            "a calculation's value is written to the field on every edit."))
        form.addRow(util.tr("Expression"), self.expression)
        self.description = QLineEdit()
        form.addRow(util.tr("Description"), self.description)
        self.enabled = QCheckBox(util.tr("Enabled"))
        self.enabled.setChecked(True)
        form.addRow(self.enabled)
        if rule is not None:
            self.kind.setCurrentText(rule.kind)
            _set_classification(self.domain, self.network_class, self.asset_group, self.asset_type,
                               layers_by_table, group_table, type_table,
                               rule.domain, rule.network_class, rule.asset_group, rule.asset_type)
            self._refresh_fields(current=rule.field_name)
            self.expression.setText(rule.expression)
            self.description.setText(rule.description)
            self.enabled.setChecked(rule.enabled)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _refresh_fields(self, _text=None, current=None):
        table_name = _table_name_for(self.domain.currentText(), self.network_class.currentText())
        layer = self.layers_by_table.get(table_name)
        names = list(layer.fields().names()) if layer is not None else []
        if current and current not in names:
            names = names + [current]
        self.field_name.blockSignals(True)
        self.field_name.clear()
        self.field_name.addItems(names)
        if current:
            index = self.field_name.findText(current)
            if index >= 0:
                self.field_name.setCurrentIndex(index)
        self.field_name.blockSignals(False)

    def values(self):
        return dict(
            kind=self.kind.currentText(), domain=self.domain.currentText(),
            network_class=self.network_class.currentText(),
            asset_group=_name_or_none(self.asset_group), asset_type=_name_or_none(self.asset_type),
            field_name=self.field_name.currentText(),
            expression=self.expression.text().strip(),
            description=self.description.text().strip(), enabled=self.enabled.isChecked())


class RulesDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.layers_by_table = layers_by_table
        self.nr_table = layers_by_table["NetworkRules"]
        self.ar_table = layers_by_table["AttributeRules"]
        self.ag_table = layers_by_table["AssetGroups"]
        self.at_table = layers_by_table["AssetTypes"]
        self.rule_set = R.load_rule_set(self.nr_table, self.ar_table)
        self.setWindowTitle(util.tr("Rules Manager"))
        self.setMinimumSize(560, 420)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        self.network_list = QListWidget()
        tabs.addTab(self._rules_tab(
            self.network_list, self._add_network_rule, self._edit_network_rule,
            self._toggle_network_rule, self._remove_network_rule), util.tr("Network Rules"))

        self.attribute_list = QListWidget()
        tabs.addTab(self._rules_tab(
            self.attribute_list, self._add_attribute_rule, self._edit_attribute_rule,
            self._toggle_attribute_rule, self._remove_attribute_rule), util.tr("Attribute Rules"))

        io_row = QDialogButtonBox()
        export_button = io_row.addButton(util.tr("Export…"), QDialogButtonBox.ButtonRole.ActionRole)
        export_button.clicked.connect(self._export)
        import_button = io_row.addButton(util.tr("Import…"), QDialogButtonBox.ButtonRole.ActionRole)
        import_button.clicked.connect(self._import)
        layout.addWidget(io_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh_network_list()
        self._refresh_attribute_list()
        # Re-apply saved rules to the layers now loaded: field constraints
        # live with the project, not the GeoPackage, so a project reopened
        # without this dialog having run yet won't have them active until it does.
        self._apply_all_attribute_rules()

    def _rules_tab(self, list_widget, add_slot, edit_slot, toggle_slot, remove_slot):
        tab = QWidget()
        box = QVBoxLayout(tab)
        box.addWidget(list_widget, 1)
        list_widget.itemDoubleClicked.connect(lambda _item: edit_slot())
        buttons = QDialogButtonBox()
        for label, slot in ((util.tr("Add…"), add_slot), (util.tr("Edit…"), edit_slot),
                           (util.tr("Enable/Disable"), toggle_slot), (util.tr("Remove"), remove_slot)):
            button = buttons.addButton(label, QDialogButtonBox.ButtonRole.ActionRole)
            button.clicked.connect(slot)
        box.addWidget(buttons)
        return tab

    # -------------------------------------------------------------- network
    def _refresh_network_list(self, select_id=None):
        """Rebuild the list; re-selects whatever was selected before (by
        rule id, since rebuilding makes new QListWidgetItems), or
        ``select_id`` if given - so Toggle/Remove work right after Add
        without the user having to click the row again."""
        if select_id is None:
            current = self._selected_network_rule()
            select_id = current.id if current is not None else None
        self.network_list.clear()
        for rule in self.rule_set.network_rules.values():
            on = util.tr("on") if rule.enabled else util.tr("off")
            text = (f"[{rule.rule_type}] {rule.from_domain}/{rule.from_class}/"
                   f"{rule.from_asset_group or '*'}/{rule.from_asset_type or '*'} -> "
                   f"{rule.to_domain}/{rule.to_class}/{rule.to_asset_group or '*'}/"
                   f"{rule.to_asset_type or '*'} ({on})")
            item = QListWidgetItem(text)
            item.setData(RULE_ROLE, rule.id)
            self.network_list.addItem(item)
            if rule.id == select_id:
                self.network_list.setCurrentItem(item)

    def _selected_network_rule(self):
        item = self.network_list.currentItem()
        return None if item is None else self.rule_set.network_rules.get(item.data(RULE_ROLE))

    def _add_network_rule(self):
        form = _NetworkRuleForm(self, self.layers_by_table, self.ag_table, self.at_table)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        rule = self.rule_set.add_network_rule(**form.values())
        R.save_network_rule(self.nr_table, rule)
        self._refresh_network_list(select_id=rule.id)

    def _edit_network_rule(self):
        rule = self._selected_network_rule()
        if rule is None:
            return
        form = _NetworkRuleForm(self, self.layers_by_table, self.ag_table, self.at_table, rule)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        for key, value in form.values().items():
            setattr(rule, key, value)
        R.save_network_rule(self.nr_table, rule)
        self._refresh_network_list()

    def _toggle_network_rule(self):
        rule = self._selected_network_rule()
        if rule is None:
            return
        rule.enabled = not rule.enabled
        R.save_network_rule(self.nr_table, rule)
        self._refresh_network_list()

    def _remove_network_rule(self):
        rule = self._selected_network_rule()
        if rule is None:
            return
        R.delete_network_rule(self.nr_table, rule.id)
        del self.rule_set.network_rules[rule.id]
        self._refresh_network_list()

    # ------------------------------------------------------------ attribute
    def _refresh_attribute_list(self, select_id=None):
        """See :meth:`_refresh_network_list` - same reason, same fix."""
        if select_id is None:
            current = self._selected_attribute_rule()
            select_id = current.id if current is not None else None
        self.attribute_list.clear()
        for rule in self.rule_set.attribute_rules.values():
            on = util.tr("on") if rule.enabled else util.tr("off")
            text = (f"[{rule.kind}] {rule.domain}/{rule.network_class}/"
                   f"{rule.asset_group or '*'}/{rule.asset_type or '*'} "
                   f"{rule.field_name}: {rule.expression} ({on})")
            item = QListWidgetItem(text)
            item.setData(RULE_ROLE, rule.id)
            self.attribute_list.addItem(item)
            if rule.id == select_id:
                self.attribute_list.setCurrentItem(item)

    def _selected_attribute_rule(self):
        item = self.attribute_list.currentItem()
        return None if item is None else self.rule_set.attribute_rules.get(item.data(RULE_ROLE))

    def _clear_all_attribute_rules(self):
        for name, layer in self.layers_by_table.items():
            R.clear_attribute_rules(layer, name, self.rule_set)

    def _apply_all_attribute_rules(self):
        for name, layer in self.layers_by_table.items():
            R.apply_attribute_rules(layer, name, self.rule_set, self.ag_table, self.at_table)

    def _add_attribute_rule(self):
        form = _AttributeRuleForm(self, self.layers_by_table, self.ag_table, self.at_table)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        self._clear_all_attribute_rules()
        rule = self.rule_set.add_attribute_rule(**form.values())
        R.save_attribute_rule(self.ar_table, rule)
        self._apply_all_attribute_rules()
        self._refresh_attribute_list(select_id=rule.id)

    def _edit_attribute_rule(self):
        rule = self._selected_attribute_rule()
        if rule is None:
            return
        form = _AttributeRuleForm(self, self.layers_by_table, self.ag_table, self.at_table, rule)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        self._clear_all_attribute_rules()
        for key, value in form.values().items():
            setattr(rule, key, value)
        R.save_attribute_rule(self.ar_table, rule)
        self._apply_all_attribute_rules()
        self._refresh_attribute_list()

    def _toggle_attribute_rule(self):
        rule = self._selected_attribute_rule()
        if rule is None:
            return
        self._clear_all_attribute_rules()
        rule.enabled = not rule.enabled
        R.save_attribute_rule(self.ar_table, rule)
        self._apply_all_attribute_rules()
        self._refresh_attribute_list()

    def _remove_attribute_rule(self):
        rule = self._selected_attribute_rule()
        if rule is None:
            return
        self._clear_all_attribute_rules()
        R.delete_attribute_rule(self.ar_table, rule.id)
        del self.rule_set.attribute_rules[rule.id]
        self._apply_all_attribute_rules()
        self._refresh_attribute_list()

    # -------------------------------------------------------------- import/export
    def _export(self):
        path, _filter = QFileDialog.getSaveFileName(
            self, util.tr("Export Rules"), "", "JSON (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(self.rule_set.to_json())
        except OSError as err:
            QMessageBox.warning(self, util.tr("Export Rules"), str(err))

    def _import(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, util.tr("Import Rules"), "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                imported = RuleSet.from_json(handle.read())
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, util.tr("Import Rules"), str(err))
            return
        for rule in imported.network_rules.values():
            rule.id = self.rule_set.next_network_rule_id()
            self.rule_set.network_rules[rule.id] = rule
            R.save_network_rule(self.nr_table, rule)
        self._clear_all_attribute_rules()
        for rule in imported.attribute_rules.values():
            rule.id = self.rule_set.next_attribute_rule_id()
            self.rule_set.attribute_rules[rule.id] = rule
            R.save_attribute_rule(self.ar_table, rule)
        self._apply_all_attribute_rules()
        self._refresh_network_list()
        self._refresh_attribute_list()
