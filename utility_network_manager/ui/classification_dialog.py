"""Classification Manager: add, rename and remove asset groups and asset
types on a utility network that already exists, without hand-editing the
AssetGroups/AssetTypes tables - section 10 of the plugin's spec
(Administration & Configuration UI). The one dialog every earlier phase's
README kept noting was missing.

Adding or removing a whole domain network stays "Create New Utility
Network"'s job - see ``core/classification.py``'s own docstring for why.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from .. import util
from ..config.classification import ClassificationSet
from ..core import classification as C

GROUP_ROLE = Qt.ItemDataRole.UserRole
TYPE_ROLE = Qt.ItemDataRole.UserRole


class ClassificationDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.layers_by_table = layers_by_table
        self.group_table = layers_by_table["AssetGroups"]
        self.type_table = layers_by_table["AssetTypes"]
        self.classification = C.load_classification_set(
            layers_by_table, self.group_table, self.type_table)
        self.pairs = sorted(C.known_domain_classes(layers_by_table))
        self.setWindowTitle(util.tr("Classification Manager"))
        self.setMinimumSize(620, 420)

        layout = QVBoxLayout(self)
        pair_row = QHBoxLayout()
        pair_row.addWidget(QLabel(util.tr("Domain / Class:")))
        self.pair_combo = QComboBox()
        self.pair_combo.addItems([f"{domain}/{class_name}" for domain, class_name in self.pairs])
        self.pair_combo.currentIndexChanged.connect(self._refresh_groups)
        pair_row.addWidget(self.pair_combo)
        layout.addLayout(pair_row)

        lists_row = QHBoxLayout()
        lists_row.addWidget(self._list_box(
            util.tr("Asset Groups"), "group_list",
            (util.tr("Add…"), self._add_group), (util.tr("Rename…"), self._rename_group),
            (util.tr("Remove"), self._remove_group)))
        lists_row.addWidget(self._list_box(
            util.tr("Asset Types"), "type_list",
            (util.tr("Add…"), self._add_type), (util.tr("Rename…"), self._rename_type),
            (util.tr("Remove"), self._remove_type)))
        layout.addLayout(lists_row, 1)
        self.group_list.currentItemChanged.connect(lambda *_: self._refresh_types())

        io_row = QDialogButtonBox()
        export_button = io_row.addButton(util.tr("Export CSV…"), QDialogButtonBox.ButtonRole.ActionRole)
        export_button.clicked.connect(self._export_csv)
        import_button = io_row.addButton(util.tr("Import CSV…"), QDialogButtonBox.ButtonRole.ActionRole)
        import_button.clicked.connect(self._import_csv)
        layout.addWidget(io_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        if self.pairs:
            self._refresh_groups()

    def _list_box(self, title, attr_name, *buttons):
        box = QGroupBox(title)
        box_layout = QVBoxLayout(box)
        list_widget = QListWidget()
        setattr(self, attr_name, list_widget)
        box_layout.addWidget(list_widget)
        button_row = QHBoxLayout()
        for label, slot in buttons:
            button = QPushButton(label)
            button.clicked.connect(slot)
            button_row.addWidget(button)
        box_layout.addLayout(button_row)
        return box

    def _save(self):
        C.save_classification_set(self.group_table, self.type_table, self.classification)

    # ---------------------------------------------------------------- lookup
    def _current_pair(self):
        index = self.pair_combo.currentIndex()
        return self.pairs[index] if 0 <= index < len(self.pairs) else None

    def _current_class(self):
        pair = self._current_pair()
        if pair is None:
            return None
        domain, class_name = pair
        return self.classification.domains[domain].classes[class_name]

    def _selected_group(self):
        item = self.group_list.currentItem()
        net_class = self._current_class()
        if item is None or net_class is None:
            return None
        return next((g for g in net_class.asset_groups if g.name == item.text()), None)

    def _selected_type(self):
        item = self.type_list.currentItem()
        group = self._selected_group()
        if item is None or group is None:
            return None
        name = item.data(TYPE_ROLE)
        return next((t for t in group.asset_types if t.name == name), None)

    # ---------------------------------------------------------------- groups
    def _refresh_groups(self, select_name=None):
        self.group_list.clear()
        net_class = self._current_class()
        if net_class is None:
            self._refresh_types()
            return
        for group in net_class.asset_groups:
            item = QListWidgetItem(group.name)
            self.group_list.addItem(item)
            if group.name == select_name:
                self.group_list.setCurrentItem(item)
        if self.group_list.currentItem() is None:
            self._refresh_types()

    def _add_group(self):
        pair = self._current_pair()
        if pair is None:
            return
        name, ok = QInputDialog.getText(self, util.tr("Add Asset Group"), util.tr("Name:"))
        if not ok or not name.strip():
            return
        try:
            self.classification.add_asset_group(pair[0], pair[1], name.strip())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Add Asset Group"), str(err))
            return
        self._save()
        self._refresh_groups(select_name=name.strip())

    def _rename_group(self):
        pair = self._current_pair()
        group = self._selected_group()
        if pair is None or group is None:
            return
        name, ok = QInputDialog.getText(self, util.tr("Rename Asset Group"), util.tr("Name:"), text=group.name)
        if not ok or not name.strip():
            return
        try:
            self.classification.rename_asset_group(pair[0], pair[1], group.name, name.strip())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Rename Asset Group"), str(err))
            return
        self._save()
        self._refresh_groups(select_name=name.strip())

    def _remove_group(self):
        pair = self._current_pair()
        group = self._selected_group()
        if pair is None or group is None:
            return
        count = C.count_features_using_group(self.layers_by_table, pair[0], pair[1], group.code)
        if count:
            usage = util.tr("{} feature(s) currently use it and will be left with a "
                            "dangling classification.").format(count)
        else:
            usage = util.tr("No feature currently uses it.")
        if QMessageBox.question(
                self, util.tr("Remove Asset Group"),
                util.tr('Remove "{}" and every asset type under it? {}').format(group.name, usage),
        ) != QMessageBox.StandardButton.Yes:
            return
        self.classification.remove_asset_group(pair[0], pair[1], group.name)
        self._save()
        self._refresh_groups()

    # ----------------------------------------------------------------- types
    def _refresh_types(self, select_name=None):
        self.type_list.clear()
        group = self._selected_group()
        if group is None:
            return
        for asset_type in group.asset_types:
            item = QListWidgetItem(f"{asset_type.name} ({asset_type.code})")
            item.setData(TYPE_ROLE, asset_type.name)
            self.type_list.addItem(item)
            if asset_type.name == select_name:
                self.type_list.setCurrentItem(item)

    def _add_type(self):
        pair = self._current_pair()
        group = self._selected_group()
        if pair is None or group is None:
            QMessageBox.information(self, util.tr("Add Asset Type"), util.tr("Select an asset group first."))
            return
        name, ok = QInputDialog.getText(self, util.tr("Add Asset Type"), util.tr("Name:"))
        if not ok or not name.strip():
            return
        description, ok = QInputDialog.getText(
            self, util.tr("Add Asset Type"), util.tr("Description (optional):"))
        if not ok:
            return
        try:
            self.classification.add_asset_type(pair[0], pair[1], group.name, name.strip(), description.strip())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Add Asset Type"), str(err))
            return
        self._save()
        self._refresh_types(select_name=name.strip())

    def _rename_type(self):
        pair = self._current_pair()
        group = self._selected_group()
        asset_type = self._selected_type()
        if pair is None or group is None or asset_type is None:
            return
        name, ok = QInputDialog.getText(
            self, util.tr("Rename Asset Type"), util.tr("Name:"), text=asset_type.name)
        if not ok or not name.strip():
            return
        try:
            self.classification.rename_asset_type(pair[0], pair[1], group.name, asset_type.name, name.strip())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Rename Asset Type"), str(err))
            return
        self._save()
        self._refresh_types(select_name=name.strip())

    def _remove_type(self):
        pair = self._current_pair()
        group = self._selected_group()
        asset_type = self._selected_type()
        if pair is None or group is None or asset_type is None:
            return
        count = C.count_features_using_type(self.layers_by_table, pair[0], pair[1], group.code, asset_type.code)
        if count:
            usage = util.tr("{} feature(s) currently use it and will be left with a "
                            "dangling classification.").format(count)
        else:
            usage = util.tr("No feature currently uses it.")
        if QMessageBox.question(
                self, util.tr("Remove Asset Type"),
                util.tr('Remove "{}"? {}').format(asset_type.name, usage),
        ) != QMessageBox.StandardButton.Yes:
            return
        self.classification.remove_asset_type(pair[0], pair[1], group.name, asset_type.name)
        self._save()
        self._refresh_types()

    # -------------------------------------------------------------- CSV
    def _export_csv(self):
        path, _filter = QFileDialog.getSaveFileName(
            self, util.tr("Export Classification"), "", "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(self.classification.to_csv())
        except OSError as err:
            QMessageBox.warning(self, util.tr("Export Classification"), str(err))

    def _import_csv(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, util.tr("Import Classification"), "", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                imported = ClassificationSet.from_csv(handle.read())
        except (OSError, ValueError, KeyError) as err:
            QMessageBox.warning(self, util.tr("Import Classification"), str(err))
            return
        known = set(self.pairs)
        skipped = 0
        for domain_name, domain in imported.domains.items():
            for class_name, net_class in domain.classes.items():
                if (domain_name, class_name) not in known:
                    skipped += 1
                    continue
                self.classification.domains[domain_name].classes[class_name] = net_class
        self._save()
        self._refresh_groups()
        if skipped:
            QMessageBox.information(self, util.tr("Import Classification"), util.tr(
                "Skipped {} domain/class pair(s) not present in this project's layers.").format(skipped))
