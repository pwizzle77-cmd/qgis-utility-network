"""Associations dockable panel: shows the containers, content, attached
structures/attachments and logical connections of the selected feature, and
lets the user create or remove associations by clicking two features on the
map - section 2 of the plugin's spec.
"""

from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsMessageLog,
    QgsProject, QgsWkbTypes,
)
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox, QDockWidget, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core import associations as A
from ..core import terminals as T
from .. import util

OBJECT_NAME = "UtilityNetworkAssociations"
REF_ROLE = Qt.ItemDataRole.UserRole


class _PickCancelled(Exception):
    """The user backed out of a terminal picker mid-way through adding an
    association; caught where raised, never meant to escape it."""


def _label(table_name, fid):
    return f"{table_name} #{fid}"


class _PickFeatureTool(QgsMapTool):
    """Click a feature in any of ``layers_by_table``; calls ``on_pick(table_name,
    fid)`` for the closest one within a small screen-pixel tolerance, or does
    nothing if nothing is close enough."""

    def __init__(self, canvas, layers_by_table: dict, on_pick):
        super().__init__(canvas)
        self.canvas = canvas
        self.layers_by_table = layers_by_table
        self.on_pick = on_pick

    def canvasReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self._nearest(self.toMapCoordinates(event.pos()))
        if hit:
            self.on_pick(*hit)

    def _nearest(self, map_point):
        tolerance = self.canvas.mapUnitsPerPixel() * 8
        search_area = QgsGeometry.fromPointXY(map_point).buffer(tolerance, 8).boundingBox()
        project = QgsProject.instance()
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        best, best_distance = None, None
        for table_name, layer in self.layers_by_table.items():
            if layer.geometryType() == QgsWkbTypes.GeometryType.NullGeometry:
                continue
            transform = QgsCoordinateTransform(canvas_crs, layer.crs(), project)
            try:
                rect = transform.transformBoundingBox(search_area)
                probe = QgsGeometry.fromPointXY(map_point)
                probe.transform(transform)
            except Exception as err:  # noqa: BLE001 - an odd/unavailable CRS transform
                QgsMessageLog.logMessage(
                    f"associations skipped a layer with a bad transform: {err!r}",
                    "Utility Network", Qgis.MessageLevel.Info)
                continue
            layer_tolerance = tolerance * max(transform.scaleFactor(search_area), 1e-9)
            for feature in layer.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
                geometry = feature.geometry()
                if geometry is None or geometry.isEmpty():
                    continue
                distance = geometry.distance(probe)
                if distance <= layer_tolerance and (best_distance is None or distance < best_distance):
                    best_distance, best = distance, (table_name, feature.id())
        return best


class AssociationsPanel(QDockWidget):
    """Shows and edits the associations of the selected feature."""

    def __init__(self, iface, layers_by_table: dict, associations_layer,
                asset_type_table=None, terminal_config_table=None,
                asset_group_table=None, rule_set=None):
        super().__init__(util.tr("Associations"), iface.mainWindow())
        self.setObjectName(OBJECT_NAME)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers_by_table = layers_by_table
        self.associations_layer = associations_layer
        self.asset_type_table = asset_type_table
        self.terminal_config_table = terminal_config_table
        self.asset_group_table = asset_group_table
        self.rule_set = rule_set
        self.current = None  # (table_name, fid) of the feature shown
        self._pending_from = None
        self._tool = None
        self._watched_layers = []

        body = QWidget()
        box = QVBoxLayout(body)
        self.current_label = QLabel(util.tr("Select a feature to see its associations."))
        self.current_label.setWordWrap(True)
        box.addWidget(self.current_label)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemDoubleClicked.connect(self._zoom_to_item)
        box.addWidget(self.tree, 1)

        bar = QHBoxLayout()
        self.type_combo = QComboBox()
        self.type_combo.addItems(list(A.ASSOCIATION_TYPES))
        bar.addWidget(self.type_combo)
        self.add_button = QPushButton(util.tr("Add…"))
        self.add_button.setToolTip(util.tr("Click the first feature, then the second, on the map"))
        self.add_button.clicked.connect(self._start_picking)
        bar.addWidget(self.add_button)
        self.remove_button = QPushButton(util.tr("Remove"))
        self.remove_button.clicked.connect(self._remove_selected)
        bar.addWidget(self.remove_button)
        box.addLayout(bar)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        box.addWidget(self.status_label)

        self.setWidget(body)
        self._watch(layers_by_table.values())

    # ------------------------------------------------------------- watching
    def _watch(self, layers):
        for layer in layers:
            layer.selectionChanged.connect(self._selection_changed)
            self._watched_layers.append(layer)

    def stop(self):
        for layer in self._watched_layers:
            try:
                layer.selectionChanged.disconnect(self._selection_changed)
            except (TypeError, RuntimeError):
                pass
        self._watched_layers = []
        self._deactivate_tool()

    def _selection_changed(self, selected, _deselected, _clear_and_select):
        if not selected:
            return
        layer = self.canvas.currentLayer()
        for table_name, candidate in self.layers_by_table.items():
            if candidate.selectedFeatureIds() == selected or candidate is layer:
                if candidate.selectedFeatureIds():
                    self.show_feature(table_name, candidate.selectedFeatureIds()[0])
                return

    # ----------------------------------------------------------- showing it
    def show_feature(self, table_name: str, fid: int):
        self.current = (table_name, fid)
        self.current_label.setText(util.tr("Associations of {}").format(_label(table_name, fid)))
        self._refresh()

    def _refresh(self):
        self.tree.clear()
        if self.current is None:
            return
        table_name, fid = self.current
        sections = (
            (util.tr("Contained in"), A.containers_of(self.associations_layer, table_name, fid)),
            (util.tr("Contains"), A.contents_of(self.associations_layer, table_name, fid)),
            (util.tr("Attached to"), A.attached_structures_of(self.associations_layer, table_name, fid)),
            (util.tr("Attachments"), A.attachments_of(self.associations_layer, table_name, fid)),
            (util.tr("Connected to"), A.logical_connections_of(self.associations_layer, table_name, fid)),
        )
        for title, refs in sections:
            node = QTreeWidgetItem([f"{title} ({len(refs)})"])
            for other_table, other_fid in refs:
                child = QTreeWidgetItem(node, [_label(other_table, other_fid)])
                child.setData(0, REF_ROLE, (other_table, other_fid))
            self.tree.addTopLevelItem(node)
            node.setExpanded(bool(refs))

    def _zoom_to_item(self, item, _column):
        ref = item.data(0, REF_ROLE)
        if ref is None:
            return
        table_name, fid = ref
        layer = self.layers_by_table.get(table_name)
        if layer is not None:
            self.canvas.zoomToFeatureIds(layer, [fid])

    # ------------------------------------------------------------- editing
    def _start_picking(self):
        self._pending_from = None
        self.status_label.setText(util.tr("Click the first feature on the map…"))
        self._tool = _PickFeatureTool(self.canvas, self.layers_by_table, self._on_picked)
        self._previous_tool = self.canvas.mapTool()
        self.canvas.setMapTool(self._tool)

    def _deactivate_tool(self):
        if self._tool is not None and self.canvas.mapTool() is self._tool:
            self.canvas.unsetMapTool(self._tool)
        self._tool = None

    def _pick_terminal(self, table_name, fid):
        """``None`` if this feature's asset type has no terminal
        configuration (nothing to ask); otherwise the terminal id the user
        chose. Raises :class:`_PickCancelled` if they backed out instead."""
        if self.asset_type_table is None or self.terminal_config_table is None:
            return None
        layer = self.layers_by_table.get(table_name)
        if layer is None:
            return None
        config = T.terminal_configuration_for_feature(
            layer, self.asset_type_table, self.terminal_config_table, table_name, fid)
        if config is None or not config.terminals:
            return None
        names = [t.name for t in config.terminals]
        name, ok = QInputDialog.getItem(
            self, util.tr("Choose Terminal"),
            util.tr("Terminal on {}:").format(_label(table_name, fid)), names, 0, False)
        if not ok:
            raise _PickCancelled()
        return next(t.id for t in config.terminals if t.name == name)

    def _on_picked(self, table_name, fid):
        if self._pending_from is None:
            self._pending_from = (table_name, fid)
            self.status_label.setText(
                util.tr("First: {}. Now click the second feature…").format(_label(table_name, fid)))
            return
        from_table, from_fid = self._pending_from
        self._pending_from = None
        self._deactivate_tool()
        association_type = self.type_combo.currentText()
        from_terminal = to_terminal = None
        if association_type == A.CONNECTIVITY:
            try:
                from_terminal = self._pick_terminal(from_table, from_fid)
                to_terminal = self._pick_terminal(table_name, fid)
            except _PickCancelled:
                self.status_label.setText(util.tr("Cancelled."))
                return
        try:
            A.add_association(self.associations_layer, association_type,
                             self.layers_by_table[from_table], from_fid,
                             self.layers_by_table[table_name], fid,
                             from_terminal=from_terminal, to_terminal=to_terminal,
                             asset_type_table=self.asset_type_table,
                             terminal_config_table=self.terminal_config_table,
                             asset_group_table=self.asset_group_table, rule_set=self.rule_set)
        except A.AssociationError as err:
            self.status_label.setText(util.tr("Could not add it: {}").format(err))
            QMessageBox.warning(self, util.tr("Associations"), str(err))
            return
        self.status_label.setText(util.tr("Added: {} {} -> {}").format(
            association_type, _label(from_table, from_fid), _label(table_name, fid)))
        if self.current == (from_table, from_fid) or self.current == (table_name, fid):
            self._refresh()

    def _remove_selected(self):
        if self.current is None:
            return
        item = self.tree.currentItem()
        if item is None or item.data(0, REF_ROLE) is None:
            QMessageBox.information(self, util.tr("Associations"),
                                   util.tr("Select an associated feature in the list first."))
            return
        other_table, other_fid = item.data(0, REF_ROLE)
        table_name, fid = self.current
        section = item.parent().text(0)
        type_and_direction = {
            util.tr("Contained in"): (A.CONTAINMENT, other_table, other_fid, table_name, fid),
            util.tr("Contains"): (A.CONTAINMENT, table_name, fid, other_table, other_fid),
            util.tr("Attached to"): (A.ATTACHMENT, other_table, other_fid, table_name, fid),
            util.tr("Attachments"): (A.ATTACHMENT, table_name, fid, other_table, other_fid),
            util.tr("Connected to"): (A.CONNECTIVITY, table_name, fid, other_table, other_fid),
        }
        key = next((k for k in type_and_direction if section.startswith(k)), None)
        if key is None:
            return
        association_type, from_table, from_fid, to_table, to_fid = type_and_direction[key]
        try:
            A.remove_association(self.associations_layer, association_type,
                                from_table, from_fid, to_table, to_fid)
        except A.AssociationError as err:
            QMessageBox.warning(self, util.tr("Associations"), str(err))
            return
        self._refresh()


def associations_panel(iface, layers_by_table: dict, associations_layer,
                       asset_type_table=None, terminal_config_table=None,
                       asset_group_table=None, rule_set=None):
    """Create and dock the Associations panel. Call ``.stop()`` on the
    result before removing it (see ``UtilityNetworkPlugin.unload``)."""
    panel = AssociationsPanel(iface, layers_by_table, associations_layer,
                             asset_type_table, terminal_config_table,
                             asset_group_table, rule_set)
    iface.mainWindow().addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, panel)
    return panel
