"""Validate Topology dialog: runs the topology engine's structural checks
(section 4) and, when the network has any enabled Network Rules, its rule
checks too (section 5) - and lists what it found. A structural issue is a
warning (a feature may simply not be finished yet); a rule violation is an
error (unlike an unfinished edit, it's already wrong).
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QVBoxLayout,
)

from ..core import session, topology
from .. import util

REF_ROLE = Qt.ItemDataRole.UserRole


class TopologyDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, associations_layer,
                dirty_tracker=None, rule_set=None, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers_by_table = layers_by_table
        self.associations_layer = associations_layer
        self.dirty_tracker = dirty_tracker
        self.rule_set = rule_set
        self.setWindowTitle(util.tr("Validate Topology"))
        self.setMinimumSize(480, 360)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.tolerance_spin = QDoubleSpinBox()
        self.tolerance_spin.setDecimals(6)
        self.tolerance_spin.setRange(0, 1_000_000)
        self.tolerance_spin.setValue(0.0)
        self.tolerance_spin.setToolTip(
            util.tr("Treat vertices this far apart (map units) as the same point. "
                   "0 means exact coincidence only."))
        form.addRow(util.tr("Coincidence tolerance"), self.tolerance_spin)
        layout.addLayout(form)

        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self._zoom_to_item)
        layout.addWidget(self.list, 1)

        buttons_row = QHBoxLayout()
        self.dirty_label = QLabel("")
        buttons_row.addWidget(self.dirty_label)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        validate_button = buttons.addButton(
            util.tr("Validate Now"), QDialogButtonBox.ButtonRole.ActionRole)
        validate_button.clicked.connect(self.validate)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self.validate()

    def _show_dirty_count(self, count):
        if self.dirty_tracker is None:
            self.dirty_label.setText("")
            return
        self.dirty_label.setText(
            util.tr("{} area(s) edited since the last validation.").format(count) if count
            else util.tr("No edits since the last validation."))

    def validate(self):
        spatial = session.spatial_layers(self.layers_by_table)
        issues = topology.validate_topology(
            spatial, self.associations_layer, tolerance=self.tolerance_spin.value(),
            rule_set=self.rule_set, asset_group_table=self.layers_by_table.get("AssetGroups"),
            asset_type_table=self.layers_by_table.get("AssetTypes"))
        self.list.clear()
        for issue in issues:
            mark = "⚠" if issue["severity"] == "warning" else "⛔"
            item = QListWidgetItem(f"{mark} {issue['message']}")
            item.setData(REF_ROLE, (issue["table"], issue["fid"]))
            self.list.addItem(item)
        errors = sum(1 for i in issues if i["severity"] == "error")
        warnings = len(issues) - errors
        self.summary_label.setText(
            util.tr("No issues found.") if not issues
            else util.tr("{} error(s), {} warning(s) - see below. A warning may simply not be "
                       "finished yet; an error is a connection no network rule permits."
                       ).format(errors, warnings))
        pending = 0
        if self.dirty_tracker is not None:
            pending = len(self.dirty_tracker.dirty_extents())
            self.dirty_tracker.clear()
        self._show_dirty_count(pending)

    def _zoom_to_item(self, item):
        ref = item.data(REF_ROLE)
        if ref is None:
            return
        table_name, fid = ref
        layer = self.layers_by_table.get(table_name)
        if layer is not None:
            self.canvas.zoomToFeatureIds(layer, [fid])
