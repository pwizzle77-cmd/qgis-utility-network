"""Feature Templates: a named combination of a network class's asset
group/type plus default attribute values, applied to a brand-new feature
(click the map, point layers only - see the README) or restamped onto one
that already exists (click to pick it, any geometry type) - section 8 of
the plugin's spec (Editing Tools & Templates).
"""

from qgis.core import QgsGeometry, QgsWkbTypes
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import util
from ..config.templates import TemplateSet
from ..core import session
from ..core import templates as T
from ..core.terminals import domain_and_class_of_table
from . import classification_picker as CP
from .associations_panel import _PickFeatureTool

TEMPLATE_ROLE = Qt.ItemDataRole.UserRole

# A template's own asset group/type have their own pickers already; letting
# a default row also target them would be two sources of truth for the
# same field.
_EXCLUDED_DEFAULT_FIELDS = {"assetgroup", "assettype"}


class _DefaultsTable(QWidget):
    """A field/value row editor for a template's default attribute values -
    the field is picked from whichever table is currently chosen (see
    :meth:`set_available_fields`), not typed in by hand."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([util.tr("Field"), util.tr("Value")])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setMaximumHeight(140)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        add_button = QPushButton(util.tr("Add Row"))
        add_button.clicked.connect(lambda: self.add_row())
        remove_button = QPushButton(util.tr("Remove Row"))
        remove_button.clicked.connect(self._remove_selected_row)
        buttons.addWidget(add_button)
        buttons.addWidget(remove_button)
        layout.addLayout(buttons)
        self._field_names: list[str] = []

    def set_available_fields(self, field_names):
        """Changes what a row's Field combo offers - called whenever the
        chosen network class changes, since its fields are different.
        Clears every row: switching class makes the old ones meaningless."""
        self._field_names = list(field_names)
        self.table.setRowCount(0)

    def add_row(self, field_name: str | None = None, value: str = ""):
        row = self.table.rowCount()
        self.table.insertRow(row)
        combo = QComboBox()
        combo.addItems(self._field_names)
        if field_name is not None:
            index = combo.findText(field_name)
            if index < 0:
                # A stale field from before the class changed, or one the
                # Classification Manager/schema no longer has - keep it
                # rather than silently dropping the saved default.
                combo.addItem(field_name)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
        self.table.setCellWidget(row, 0, combo)
        self.table.setItem(row, 1, QTableWidgetItem(str(value)))

    def _remove_selected_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def defaults(self) -> dict:
        result = {}
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 0)
            field_name = combo.currentText() if combo is not None else ""
            if not field_name:
                continue
            value_item = self.table.item(row, 1)
            result[field_name] = value_item.text() if value_item is not None else ""
        return result

    def set_defaults(self, defaults: dict):
        self.table.setRowCount(0)
        for field_name, value in defaults.items():
            self.add_row(field_name, value)


class _ClickPointTool(QgsMapTool):
    """Calls ``on_click(QgsPointXY)`` for a left click anywhere on the
    map - used to place a brand-new feature's geometry, unlike
    :class:`~.associations_panel._PickFeatureTool`, which picks an
    *existing* one."""

    def __init__(self, canvas, on_click):
        super().__init__(canvas)
        self.on_click = on_click

    def canvasReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_click(self.toMapCoordinates(event.pos()))


class _TemplateForm(QDialog):
    """Asset group/type are picked from the live classification (``ui/
    classification_picker.py``), cascading from whichever table is chosen,
    rather than typed in as bare codes."""

    def __init__(self, parent, layers_by_table, group_table, type_table, template=None):
        super().__init__(parent)
        self.layers_by_table = layers_by_table
        self.group_table = group_table
        self.type_table = type_table
        self.setWindowTitle(util.tr("Feature Template"))
        form = QFormLayout(self)
        self.name = QLineEdit()
        form.addRow(util.tr("Name"), self.name)
        self.table_name = QComboBox()
        self.table_name.addItems(sorted(layers_by_table))
        form.addRow(util.tr("Network class (table)"), self.table_name)
        self.asset_group = QComboBox()
        form.addRow(util.tr("Asset group"), self.asset_group)
        self.asset_type = QComboBox()
        form.addRow(util.tr("Asset type"), self.asset_type)
        self.defaults_table = _DefaultsTable()
        form.addRow(util.tr("Default attributes"), self.defaults_table)

        self.table_name.currentTextChanged.connect(self._refresh_group)
        self.table_name.currentTextChanged.connect(self._refresh_defaults_fields)
        self.asset_group.currentTextChanged.connect(self._refresh_type)
        self._refresh_group()
        self._refresh_defaults_fields()

        if template is not None:
            self.name.setText(template.name)
            self.table_name.setCurrentText(template.table_name)
            self._refresh_group(current_code=template.asset_group_code)
            self._refresh_type(current_code=template.asset_type_code)
            self.defaults_table.set_defaults(template.defaults)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _refresh_defaults_fields(self, _text=None):
        layer = self.layers_by_table.get(self.table_name.currentText())
        names = [] if layer is None else [
            name for name in layer.fields().names() if name not in _EXCLUDED_DEFAULT_FIELDS]
        self.defaults_table.set_available_fields(names)

    def _domain_class(self):
        return domain_and_class_of_table(self.table_name.currentText())

    def _refresh_group(self, _text=None, current_code=None):
        parsed = self._domain_class()
        if parsed is None:
            self.asset_group.clear()
            self._refresh_type()
            return
        domain, class_name = parsed
        current_name = next((name for name, code in CP.group_rows(self.group_table, domain, class_name)
                            if code == current_code), None)
        CP.populate_group_combo(self.asset_group, self.group_table, domain, class_name, current=current_name)
        if current_code is not None and current_name is None:
            # current_code isn't a name match for any real group (removed in
            # the Classification Manager since this template was saved, or
            # never valid) - keep the exact code rather than silently
            # falling back to the first real group when nothing was touched.
            self.asset_group.addItem(util.tr("(unknown group {})").format(current_code), current_code)
            self.asset_group.setCurrentIndex(self.asset_group.count() - 1)
        self._refresh_type()

    def _refresh_type(self, _text=None, current_code=None):
        parsed = self._domain_class()
        if parsed is None:
            self.asset_type.clear()
            return
        domain, class_name = parsed
        group_code = self.asset_group.currentData()
        current_name = next((name for name, code in CP.type_rows(self.type_table, domain, class_name, group_code)
                            if code == current_code), None)
        CP.populate_type_combo(self.asset_type, self.type_table, domain, class_name, group_code,
                               current=current_name)
        if current_code is not None and current_name is None:
            self.asset_type.addItem(util.tr("(unknown type {})").format(current_code), current_code)
            self.asset_type.setCurrentIndex(self.asset_type.count() - 1)

    def values(self):
        return dict(
            name=self.name.text().strip(), table_name=self.table_name.currentText(),
            asset_group_code=self.asset_group.currentData(), asset_type_code=self.asset_type.currentData(),
            defaults=self.defaults_table.defaults())


class TemplatesDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers_by_table = layers_by_table
        self.spatial_layers = session.spatial_layers(layers_by_table)
        self.template_table = layers_by_table["FeatureTemplates"]
        self.template_set = T.load_template_set(self.template_table)
        self._tool = None
        self.setWindowTitle(util.tr("Feature Templates"))
        self.setMinimumSize(560, 420)

        layout = QVBoxLayout(self)
        self.template_list = QListWidget()
        layout.addWidget(self.template_list, 1)
        self.template_list.itemDoubleClicked.connect(lambda _item: self._edit_template())

        crud_buttons = QHBoxLayout()
        for label, slot in ((util.tr("Add…"), self._add_template),
                           (util.tr("Edit…"), self._edit_template),
                           (util.tr("Remove"), self._remove_template)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            crud_buttons.addWidget(button)
        layout.addLayout(crud_buttons)

        use_buttons = QHBoxLayout()
        self.create_button = QPushButton(util.tr("New Feature (click map)"))
        self.create_button.clicked.connect(self._start_creating)
        self.apply_button = QPushButton(util.tr("Apply To Selected Feature (click map)"))
        self.apply_button.clicked.connect(self._start_applying)
        use_buttons.addWidget(self.create_button)
        use_buttons.addWidget(self.apply_button)
        layout.addLayout(use_buttons)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh_list()

    def stop(self):
        self._deactivate_tool()

    def _deactivate_tool(self):
        if self._tool is not None and self.canvas.mapTool() is self._tool:
            self.canvas.unsetMapTool(self._tool)
        self._tool = None

    # ------------------------------------------------------------------ list
    def _refresh_list(self, select_id=None):
        if select_id is None:
            current = self._selected_template()
            select_id = current.id if current is not None else None
        self.template_list.clear()
        for template in self.template_set.templates.values():
            text = (f"{template.table_name} / {template.name} "
                    f"({template.asset_group_code}, {template.asset_type_code})")
            item = QListWidgetItem(text)
            item.setData(TEMPLATE_ROLE, template.id)
            self.template_list.addItem(item)
            if template.id == select_id:
                self.template_list.setCurrentItem(item)

    def _selected_template(self):
        item = self.template_list.currentItem()
        return None if item is None else self.template_set.templates.get(item.data(TEMPLATE_ROLE))

    # -------------------------------------------------------------- CRUD
    def _add_template(self):
        form = _TemplateForm(self, self.spatial_layers,
                            self.layers_by_table["AssetGroups"], self.layers_by_table["AssetTypes"])
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            template = self.template_set.add(**form.values())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Feature Template"), str(err))
            return
        T.save_template(self.template_table, template)
        self._refresh_list(select_id=template.id)

    def _edit_template(self):
        template = self._selected_template()
        if template is None:
            return
        form = _TemplateForm(self, self.spatial_layers,
                            self.layers_by_table["AssetGroups"], self.layers_by_table["AssetTypes"], template)
        if form.exec() != QDialog.DialogCode.Accepted:
            return
        for key, value in form.values().items():
            setattr(template, key, value)
        T.save_template(self.template_table, template)
        self._refresh_list()

    def _remove_template(self):
        template = self._selected_template()
        if template is None:
            return
        T.delete_template(self.template_table, template.id)
        self.template_set.remove(template.id)
        self._refresh_list()

    # ---------------------------------------------------------------- use
    def _start_creating(self):
        template = self._selected_template()
        if template is None:
            QMessageBox.information(self, util.tr("Feature Templates"),
                                   util.tr("Select a template first."))
            return
        layer = self.spatial_layers.get(template.table_name)
        if layer is None or layer.geometryType() != QgsWkbTypes.GeometryType.PointGeometry:
            QMessageBox.information(self, util.tr("Feature Templates"), util.tr(
                "New Feature only places a point feature. Draw a line or polygon "
                "feature with QGIS's own tools first, then use Apply To Selected "
                "Feature to stamp this template onto it."))
            return
        self.status_label.setText(util.tr("Click the map to place the new feature…"))
        self._tool = _ClickPointTool(self.canvas, lambda point: self._on_point_picked(template, point))
        self.canvas.setMapTool(self._tool)

    def _on_point_picked(self, template, point):
        self._deactivate_tool()
        layer = self.spatial_layers[template.table_name]
        geometry = QgsGeometry.fromPointXY(point)
        try:
            fid = T.apply_template(layer, template, geometry=geometry)
        except RuntimeError as err:
            QMessageBox.warning(self, util.tr("Feature Templates"), str(err))
            return
        self.status_label.setText(
            util.tr("Created {} #{} from {!r}.").format(template.table_name, fid, template.name))

    def _start_applying(self):
        template = self._selected_template()
        if template is None:
            QMessageBox.information(self, util.tr("Feature Templates"),
                                   util.tr("Select a template first."))
            return
        layer = self.spatial_layers.get(template.table_name)
        if layer is None:
            return
        self.status_label.setText(util.tr("Click a {} feature on the map to apply this template to it…")
                                  .format(template.table_name))
        self._tool = _PickFeatureTool(self.canvas, {template.table_name: layer},
                                      lambda table_name, fid: self._on_apply_picked(template, fid))
        self.canvas.setMapTool(self._tool)

    def _on_apply_picked(self, template, fid):
        self._deactivate_tool()
        layer = self.spatial_layers[template.table_name]
        try:
            T.apply_template(layer, template, fid=fid)
        except RuntimeError as err:
            QMessageBox.warning(self, util.tr("Feature Templates"), str(err))
            return
        self.status_label.setText(
            util.tr("Applied {!r} to {} #{}.").format(template.name, template.table_name, fid))
