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
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
)

from .. import util
from ..config.templates import TemplateSet
from ..core import session
from ..core import templates as T
from .associations_panel import _PickFeatureTool

TEMPLATE_ROLE = Qt.ItemDataRole.UserRole


def _parse_defaults(text: str) -> dict:
    defaults = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"{part!r} is not field=value")
        key, value = part.split("=", 1)
        defaults[key.strip()] = value.strip()
    return defaults


def _format_defaults(defaults: dict) -> str:
    return ", ".join(f"{key}={value}" for key, value in defaults.items())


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
    def __init__(self, parent, table_names, template=None):
        super().__init__(parent)
        self.setWindowTitle(util.tr("Feature Template"))
        form = QFormLayout(self)
        self.name = QLineEdit()
        form.addRow(util.tr("Name"), self.name)
        self.table_name = QComboBox()
        self.table_name.addItems(sorted(table_names))
        form.addRow(util.tr("Network class (table)"), self.table_name)
        self.asset_group_code = QLineEdit()
        form.addRow(util.tr("Asset group code"), self.asset_group_code)
        self.asset_type_code = QLineEdit()
        form.addRow(util.tr("Asset type code"), self.asset_type_code)
        self.defaults = QLineEdit()
        self.defaults.setToolTip(util.tr("field=value, field2=value2, ..."))
        self.defaults.setPlaceholderText("lifecyclestatus=In Service, enabled=true")
        form.addRow(util.tr("Default attributes"), self.defaults)
        if template is not None:
            self.name.setText(template.name)
            self.table_name.setCurrentText(template.table_name)
            self.asset_group_code.setText(str(template.asset_group_code))
            self.asset_type_code.setText(str(template.asset_type_code))
            self.defaults.setText(_format_defaults(template.defaults))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        return dict(
            name=self.name.text().strip(), table_name=self.table_name.currentText(),
            asset_group_code=int(self.asset_group_code.text().strip()),
            asset_type_code=int(self.asset_type_code.text().strip()),
            defaults=_parse_defaults(self.defaults.text()))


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
        form = _TemplateForm(self, self.spatial_layers)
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
        form = _TemplateForm(self, self.spatial_layers, template)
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
