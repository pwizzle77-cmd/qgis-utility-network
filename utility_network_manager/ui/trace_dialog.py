"""Run A Trace: the Advanced Tracing Framework's UI - section 7 of the
plugin's spec. Pick a trace type and one or more starting points (and,
for any type, optional barriers and a filter expression), run it, see
the result selected on the map, and optionally compute a function
summary over it. The walk stays in the first starting point's domain.
"""

from qgis.gui import QgsFieldExpressionWidget
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QVBoxLayout,
)

from .. import util
from ..core import session
from ..core import tracing as T
from .associations_panel import _PickFeatureTool

FEATURE_ROLE = Qt.ItemDataRole.UserRole

TRACE_TYPE_LABELS = (
    (T.CONNECTED, "Connected"),
    (T.UPSTREAM, "Upstream"),
    (T.DOWNSTREAM, "Downstream"),
    (T.SHORTEST_PATH, "Shortest Path"),
)

FUNCTION_LABELS = (
    ("count", "Count"), ("sum", "Sum"), ("min", "Min"), ("max", "Max"), ("avg", "Average"),
)


def _label(table_name, fid):
    return f"{table_name} #{fid}"


class TraceDialog(QDialog):
    def __init__(self, iface, layers_by_table: dict, associations_layer,
                asset_type_table=None, terminal_config_table=None, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers_by_table = layers_by_table
        self.associations_layer = associations_layer
        self.asset_type_table = asset_type_table
        self.terminal_config_table = terminal_config_table
        self.traceable_layers = session.traceable_layers(layers_by_table)
        self._tool = None
        self._last_result = None
        self.setWindowTitle(util.tr("Run A Trace"))
        self.setMinimumSize(480, 560)
        self.setModal(False)

        layout = QVBoxLayout(self)

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel(util.tr("Trace type:")))
        self.trace_type_combo = QComboBox()
        for value, label in TRACE_TYPE_LABELS:
            self.trace_type_combo.addItem(util.tr(label), value)
        type_row.addWidget(self.trace_type_combo)
        layout.addLayout(type_row)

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

        start_box = QGroupBox(util.tr("Starting Points"))
        start_layout = QVBoxLayout(start_box)
        self.start_list = QListWidget()
        start_layout.addWidget(self.start_list)
        start_buttons = QHBoxLayout()
        self.add_start_button = QPushButton(util.tr("Add (click map)"))
        self.add_start_button.clicked.connect(self._start_picking_start)
        remove_start = QPushButton(util.tr("Remove"))
        remove_start.clicked.connect(lambda: self._remove_selected(self.start_list))
        start_buttons.addWidget(self.add_start_button)
        start_buttons.addWidget(remove_start)
        start_layout.addLayout(start_buttons)
        layout.addWidget(start_box)

        barrier_box = QGroupBox(util.tr("Barriers (optional)"))
        barrier_layout = QVBoxLayout(barrier_box)
        self.barrier_list = QListWidget()
        barrier_layout.addWidget(self.barrier_list)
        barrier_buttons = QHBoxLayout()
        self.add_barrier_button = QPushButton(util.tr("Add (click map)"))
        self.add_barrier_button.clicked.connect(self._start_picking_barrier)
        remove_barrier = QPushButton(util.tr("Remove"))
        remove_barrier.clicked.connect(lambda: self._remove_selected(self.barrier_list))
        barrier_buttons.addWidget(self.add_barrier_button)
        barrier_buttons.addWidget(remove_barrier)
        barrier_layout.addLayout(barrier_buttons)
        layout.addWidget(barrier_box)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(util.tr("Filter expression (optional):")))
        self.filter_edit = QgsFieldExpressionWidget(self)
        sample = next(iter(self.traceable_layers.values()), None)
        if sample is not None:
            self.filter_edit.setLayer(sample)
        filter_row.addWidget(self.filter_edit)
        layout.addLayout(filter_row)

        run_button = QPushButton(util.tr("Run Trace"))
        run_button.clicked.connect(self._run_trace)
        layout.addWidget(run_button)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        summary_box = QGroupBox(util.tr("Function Summary"))
        summary_layout = QVBoxLayout(summary_box)
        summary_row = QHBoxLayout()
        self.summary_table_combo = QComboBox()
        self.summary_table_combo.addItems(sorted(self.traceable_layers))
        self.summary_table_combo.currentTextChanged.connect(self._refresh_summary_fields)
        self.summary_field_combo = QComboBox()
        self.summary_function_combo = QComboBox()
        for value, label in FUNCTION_LABELS:
            self.summary_function_combo.addItem(util.tr(label), value)
        summary_row.addWidget(self.summary_table_combo)
        summary_row.addWidget(self.summary_field_combo)
        summary_row.addWidget(self.summary_function_combo)
        summary_layout.addLayout(summary_row)
        calculate_button = QPushButton(util.tr("Calculate"))
        calculate_button.clicked.connect(self._calculate_summary)
        summary_layout.addWidget(calculate_button)
        self.summary_label = QLabel("")
        summary_layout.addWidget(self.summary_label)
        layout.addWidget(summary_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh_summary_fields(self.summary_table_combo.currentText())

    def stop(self):
        self._deactivate_tool()

    def _deactivate_tool(self):
        if self._tool is not None and self.canvas.mapTool() is self._tool:
            self.canvas.unsetMapTool(self._tool)
        self._tool = None

    # ----------------------------------------------------------- picking
    def _start_picking_start(self):
        self.status_label.setText(util.tr("Click a feature on the map to add it as a starting point…"))
        self._tool = _PickFeatureTool(self.canvas, self.traceable_layers, self._on_start_picked)
        self.canvas.setMapTool(self._tool)

    def _on_start_picked(self, table_name, fid):
        self._deactivate_tool()
        item = QListWidgetItem(_label(table_name, fid))
        item.setData(FEATURE_ROLE, (table_name, fid))
        self.start_list.addItem(item)
        self.status_label.setText(util.tr("Added starting point {}.").format(_label(table_name, fid)))

    def _start_picking_barrier(self):
        self.status_label.setText(util.tr("Click a feature on the map to add it as a barrier…"))
        self._tool = _PickFeatureTool(self.canvas, self.traceable_layers, self._on_barrier_picked)
        self.canvas.setMapTool(self._tool)

    def _on_barrier_picked(self, table_name, fid):
        self._deactivate_tool()
        item = QListWidgetItem(_label(table_name, fid))
        item.setData(FEATURE_ROLE, (table_name, fid))
        self.barrier_list.addItem(item)
        self.status_label.setText(util.tr("Added barrier {}.").format(_label(table_name, fid)))

    def _remove_selected(self, list_widget):
        item = list_widget.currentItem()
        if item is not None:
            list_widget.takeItem(list_widget.row(item))

    # -------------------------------------------------------------- trace
    def _items(self, list_widget):
        return [list_widget.item(i).data(FEATURE_ROLE) for i in range(list_widget.count())]

    def _run_trace(self):
        starting_points = self._items(self.start_list)
        if not starting_points:
            QMessageBox.information(self, util.tr("Run A Trace"),
                                   util.tr("Add at least one starting point first."))
            return
        trace_type = self.trace_type_combo.currentData()
        if trace_type == T.SHORTEST_PATH and len(starting_points) != 2:
            QMessageBox.information(self, util.tr("Run A Trace"),
                                   util.tr("Shortest Path needs exactly two starting points."))
            return
        expression = self.filter_edit.expression().strip()
        if expression and not self.filter_edit.isValidExpression():
            QMessageBox.warning(self, util.tr("Run A Trace"),
                               util.tr("The filter expression is not valid."))
            return
        from ..core.terminals import domain_and_class_of_table
        parsed = domain_and_class_of_table(starting_points[0][0])
        layers = (session.conducting_layers(self.layers_by_table, parsed[0])
                 if parsed is not None else self.traceable_layers)
        config = T.TraceConfig(trace_type, barriers=self._items(self.barrier_list),
                               filter_expression=expression or None)
        try:
            result = T.run_trace(layers, self.associations_layer, starting_points, config,
                                 tolerance=self.tolerance_spin.value(),
                                 asset_type_table=self.asset_type_table,
                                 terminal_config_table=self.terminal_config_table)
        except T.TraceError as err:
            QMessageBox.warning(self, util.tr("Run A Trace"), str(err))
            return
        self._last_result = result
        self._select_result(result)
        if config.trace_type == T.SHORTEST_PATH and result.path is None:
            self.status_label.setText(util.tr("No path found between the two starting points."))
        else:
            message = util.tr("{} feature(s) found.").format(len(result.features))
            if result.barriers_hit:
                message += " " + util.tr("{} barrier(s) reached.").format(len(result.barriers_hit))
            self.status_label.setText(message)

    def _select_result(self, result):
        from qgis.core import QgsRectangle
        by_table: dict = {}
        for table_name, fid in result.features:
            by_table.setdefault(table_name, []).append(fid)
        extent = None
        for name, layer in self.traceable_layers.items():
            ids = by_table.get(name, [])
            layer.selectByIds(ids)
            for feature in layer.getSelectedFeatures():
                if not feature.hasGeometry():
                    continue
                box = feature.geometry().boundingBox()
                if extent is None:
                    extent = QgsRectangle(box)
                else:
                    extent.combineExtentWith(box)
        if extent is None or extent.isNull():
            return
        if extent.isEmpty():
            pad = self.canvas.extent().width() * 0.05 or 1
            extent.grow(pad)
        else:
            extent.scale(1.2)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    # ---------------------------------------------------------------- summary
    def _refresh_summary_fields(self, table_name):
        self.summary_field_combo.clear()
        layer = self.traceable_layers.get(table_name)
        if layer is not None:
            self.summary_field_combo.addItems(layer.fields().names())

    def _calculate_summary(self):
        if self._last_result is None:
            QMessageBox.information(self, util.tr("Function Summary"),
                                   util.tr("Run a trace first."))
            return
        table_name = self.summary_table_combo.currentText()
        field_name = self.summary_field_combo.currentText()
        function = self.summary_function_combo.currentData()
        if not table_name or not field_name:
            return
        try:
            value = T.summarize(self.traceable_layers, self._last_result.features,
                                table_name, field_name, function)
        except T.TraceError as err:
            QMessageBox.warning(self, util.tr("Function Summary"), str(err))
            return
        self.summary_label.setText(
            util.tr("No value") if value is None else util.tr("Result: {}").format(value))
