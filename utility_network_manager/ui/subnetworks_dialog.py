"""Find Subnetworks: Tiers, Subnetworks & Controllers - section 6 of the
plugin's spec. Define a Tier per domain network, a Subnetwork per tier
rooted at one or more controller features (pick one by clicking the map),
and update it to re-trace from its controllers and write its extent and
summary statistics to the domain's SubnetLine layer.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)

from .. import util
from ..core import session, subnetworks as S
from . import classification_picker as CP
from .associations_panel import _PickFeatureTool

TIER_ROLE = Qt.ItemDataRole.UserRole
SUBNETWORK_ROLE = Qt.ItemDataRole.UserRole


def _label(table_name, fid):
    return f"{table_name} #{fid}"


class SubnetworksDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, associations_layer, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers_by_table = layers_by_table
        self.associations_layer = associations_layer
        self.traceable_layers = session.traceable_layers(layers_by_table)
        self.tier_table = layers_by_table["Tiers"]
        self.subnetwork_table = layers_by_table["Subnetworks"]
        self.tier_set = S.load_tier_set(self.tier_table, self.subnetwork_table)
        self.current_tier_id = None
        self._tool = None
        self.setWindowTitle(util.tr("Find Subnetworks"))
        self.setMinimumSize(680, 420)

        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel(util.tr("Tiers")))
        self.tier_list = QListWidget()
        self.tier_list.currentItemChanged.connect(self._tier_selected)
        left_layout.addWidget(self.tier_list)
        tier_buttons = QHBoxLayout()
        add_tier = QPushButton(util.tr("Add"))
        add_tier.clicked.connect(self._add_tier)
        remove_tier = QPushButton(util.tr("Delete"))
        remove_tier.clicked.connect(self._remove_tier)
        tier_buttons.addWidget(add_tier)
        tier_buttons.addWidget(remove_tier)
        left_layout.addLayout(tier_buttons)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        subnet_box = QGroupBox(util.tr("Subnetworks"))
        subnet_layout = QVBoxLayout(subnet_box)
        self.subnetwork_list = QListWidget()
        self.subnetwork_list.currentItemChanged.connect(self._subnetwork_selected)
        subnet_layout.addWidget(self.subnetwork_list)
        subnet_buttons = QHBoxLayout()
        for label, slot in ((util.tr("New…"), self._add_subnetwork),
                           (util.tr("Update"), self._update_subnetwork),
                           (util.tr("Zoom To"), self._zoom_to_subnetwork),
                           (util.tr("Delete"), self._remove_subnetwork)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            subnet_buttons.addWidget(button)
        subnet_layout.addLayout(subnet_buttons)
        right_layout.addWidget(subnet_box)

        controllers_box = QGroupBox(util.tr("Controllers"))
        controllers_layout = QVBoxLayout(controllers_box)
        self.controller_list = QListWidget()
        controllers_layout.addWidget(self.controller_list)
        controller_buttons = QHBoxLayout()
        self.add_controller_button = QPushButton(util.tr("Add Controller (click map)"))
        self.add_controller_button.clicked.connect(self._start_picking_controller)
        remove_controller = QPushButton(util.tr("Remove Controller"))
        remove_controller.clicked.connect(self._remove_controller)
        controller_buttons.addWidget(self.add_controller_button)
        controller_buttons.addWidget(remove_controller)
        controllers_layout.addLayout(controller_buttons)
        right_layout.addWidget(controllers_box)

        barriers_box = QGroupBox(util.tr("Barriers (optional)"))
        barriers_layout = QVBoxLayout(barriers_box)
        self.barrier_list = QListWidget()
        barriers_layout.addWidget(self.barrier_list)
        barrier_buttons = QHBoxLayout()
        self.add_barrier_button = QPushButton(util.tr("Add Barrier (click map)"))
        self.add_barrier_button.clicked.connect(self._start_picking_barrier)
        remove_barrier = QPushButton(util.tr("Remove Barrier"))
        remove_barrier.clicked.connect(self._remove_barrier)
        barrier_buttons.addWidget(self.add_barrier_button)
        barrier_buttons.addWidget(remove_barrier)
        barriers_layout.addLayout(barrier_buttons)
        right_layout.addWidget(barriers_box)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        right_layout.addWidget(self.status_label)
        splitter.addWidget(right)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh_tier_list()

    def stop(self):
        self._deactivate_tool()

    def _deactivate_tool(self):
        if self._tool is not None and self.canvas.mapTool() is self._tool:
            self.canvas.unsetMapTool(self._tool)
        self._tool = None

    # --------------------------------------------------------------- tiers
    def _refresh_tier_list(self, select_id=None):
        if select_id is None:
            select_id = self.current_tier_id
        self.tier_list.clear()
        for tier in self.tier_set.tiers.values():
            item = QListWidgetItem(f"{tier.domain_network} / {tier.name} (rank {tier.rank})")
            item.setData(TIER_ROLE, tier.id)
            self.tier_list.addItem(item)
            if tier.id == select_id:
                self.tier_list.setCurrentItem(item)
        if self.tier_list.currentItem() is None:
            self._tier_selected(None, None)

    def _selected_tier(self):
        item = self.tier_list.currentItem()
        return None if item is None else self.tier_set.tiers.get(item.data(TIER_ROLE))

    def _tier_selected(self, item, _previous):
        self.current_tier_id = item.data(TIER_ROLE) if item is not None else None
        self._refresh_subnetwork_list()

    def _add_tier(self):
        domains = CP.domain_names(self.layers_by_table)
        domain, ok = QInputDialog.getItem(
            self, util.tr("Add Tier"), util.tr("Domain network:"), domains, editable=True)
        if not ok or not domain.strip():
            return
        name, ok = QInputDialog.getText(self, util.tr("Add Tier"), util.tr("Tier name:"))
        if not ok or not name.strip():
            return
        rank, ok = QInputDialog.getInt(self, util.tr("Add Tier"), util.tr("Rank (higher = upstream):"), 0)
        if not ok:
            return
        tier = self.tier_set.add_tier(domain.strip(), name.strip(), rank)
        S.save_tier(self.tier_table, tier)
        self._refresh_tier_list(select_id=tier.id)

    def _remove_tier(self):
        tier = self._selected_tier()
        if tier is None:
            return
        if QMessageBox.question(
                self, util.tr("Delete Tier"),
                util.tr('Delete "{}" and all its subnetworks?').format(tier.name),
        ) != QMessageBox.StandardButton.Yes:
            return
        S.delete_tier(self.tier_table, self.subnetwork_table, tier.id)
        self.tier_set.remove_tier(tier.id)
        self.current_tier_id = None
        self._refresh_tier_list()

    # --------------------------------------------------------- subnetworks
    def _refresh_subnetwork_list(self, select_id=None):
        self.subnetwork_list.clear()
        tier = self._selected_tier()
        if tier is None:
            self._subnetwork_selected(None, None)
            return
        for subnetwork in self.tier_set.subnetworks_for_tier(tier.id):
            item = QListWidgetItem(
                f"{subnetwork.name} ({subnetwork.status}, {subnetwork.feature_count} features, "
                f"{subnetwork.line_length:.1f})")
            item.setData(SUBNETWORK_ROLE, subnetwork.id)
            self.subnetwork_list.addItem(item)
            if subnetwork.id == select_id:
                self.subnetwork_list.setCurrentItem(item)
        if self.subnetwork_list.currentItem() is None:
            self._subnetwork_selected(None, None)

    def _selected_subnetwork(self):
        item = self.subnetwork_list.currentItem()
        return None if item is None else self.tier_set.subnetworks.get(item.data(SUBNETWORK_ROLE))

    def _subnetwork_selected(self, item, _previous):
        self._refresh_controller_list()
        self._refresh_barrier_list()

    def _add_subnetwork(self):
        tier = self._selected_tier()
        if tier is None:
            QMessageBox.information(self, util.tr("New Subnetwork"), util.tr("Add a tier first."))
            return
        name, ok = QInputDialog.getText(self, util.tr("New Subnetwork"), util.tr("Name:"))
        if not ok or not name.strip():
            return
        try:
            subnetwork = self.tier_set.add_subnetwork(tier.id, name.strip())
        except ValueError as err:
            QMessageBox.warning(self, util.tr("New Subnetwork"), str(err))
            return
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)

    def _remove_subnetwork(self):
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        tier = self.tier_set.tiers.get(subnetwork.tier_id)
        if tier is not None:
            S.delete_subnet_line(
                self.layers_by_table.get(f"{tier.domain_network}_SubnetLine"), subnetwork.name)
        S.delete_subnetwork(self.subnetwork_table, subnetwork.id)
        del self.tier_set.subnetworks[subnetwork.id]
        self._refresh_subnetwork_list()

    def _update_subnetwork(self):
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        if not subnetwork.controllers:
            QMessageBox.information(self, util.tr("Update Subnetwork"),
                                   util.tr("Add at least one controller first."))
            return
        tier = self.tier_set.tiers[subnetwork.tier_id]
        subnet_line_layer = self.layers_by_table.get(f"{tier.domain_network}_SubnetLine")
        S.update_subnetwork(subnetwork, self.traceable_layers, self.associations_layer,
                            subnet_line_layer=subnet_line_layer)
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)
        self.status_label.setText(util.tr("Updated {}: {} features, {:.1f} line length.").format(
            subnetwork.name, subnetwork.feature_count, subnetwork.line_length))

    def _zoom_to_subnetwork(self):
        subnetwork = self._selected_subnetwork()
        if subnetwork is None or not subnetwork.controllers:
            return
        controller = subnetwork.controllers[0]
        layer = self.layers_by_table.get(controller.table)
        if layer is not None:
            self.canvas.zoomToFeatureIds(layer, [controller.fid])

    # --------------------------------------------------------- controllers
    def _refresh_controller_list(self):
        self.controller_list.clear()
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        for controller in subnetwork.controllers:
            item = QListWidgetItem(_label(controller.table, controller.fid))
            item.setData(SUBNETWORK_ROLE, (controller.table, controller.fid))
            self.controller_list.addItem(item)

    def _start_picking_controller(self):
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            QMessageBox.information(self, util.tr("Add Controller"), util.tr("Select a subnetwork first."))
            return
        self.status_label.setText(util.tr("Click a feature on the map to make it a controller…"))
        self._tool = _PickFeatureTool(self.canvas, self.traceable_layers, self._on_controller_picked)
        self.canvas.setMapTool(self._tool)

    def _on_controller_picked(self, table_name, fid):
        self._deactivate_tool()
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        try:
            self.tier_set.add_controller(subnetwork.id, table_name, fid)
        except ValueError as err:
            self.status_label.setText(str(err))
            return
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)
        self.status_label.setText(util.tr("Added controller {}.").format(_label(table_name, fid)))

    def _remove_controller(self):
        subnetwork = self._selected_subnetwork()
        item = self.controller_list.currentItem()
        if subnetwork is None or item is None:
            return
        table_name, fid = item.data(SUBNETWORK_ROLE)
        self.tier_set.remove_controller(subnetwork.id, table_name, fid)
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)

    # ------------------------------------------------------------ barriers
    def _refresh_barrier_list(self):
        self.barrier_list.clear()
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        for barrier in subnetwork.barriers:
            item = QListWidgetItem(_label(barrier.table, barrier.fid))
            item.setData(SUBNETWORK_ROLE, (barrier.table, barrier.fid))
            self.barrier_list.addItem(item)

    def _start_picking_barrier(self):
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            QMessageBox.information(self, util.tr("Add Barrier"), util.tr("Select a subnetwork first."))
            return
        self.status_label.setText(util.tr(
            "Click a feature on the map to make it a barrier - the update traces up to it, but no further…"))
        self._tool = _PickFeatureTool(self.canvas, self.traceable_layers, self._on_barrier_picked)
        self.canvas.setMapTool(self._tool)

    def _on_barrier_picked(self, table_name, fid):
        self._deactivate_tool()
        subnetwork = self._selected_subnetwork()
        if subnetwork is None:
            return
        try:
            self.tier_set.add_barrier(subnetwork.id, table_name, fid)
        except ValueError as err:
            self.status_label.setText(str(err))
            return
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)
        self.status_label.setText(util.tr("Added barrier {}.").format(_label(table_name, fid)))

    def _remove_barrier(self):
        subnetwork = self._selected_subnetwork()
        item = self.barrier_list.currentItem()
        if subnetwork is None or item is None:
            return
        table_name, fid = item.data(SUBNETWORK_ROLE)
        self.tier_set.remove_barrier(subnetwork.id, table_name, fid)
        S.save_subnetwork(self.subnetwork_table, subnetwork)
        self._refresh_subnetwork_list(select_id=subnetwork.id)
