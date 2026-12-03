"""Open an existing utility network from a GeoPackage or a saved database connection."""

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
)

from .. import util
from ..core.backend import POSTGIS, PROVIDER_KEY, SQL_SERVER
from ..core.open_network import connection_names, open_network
from ..core.schema import ensure_lookup_tables
from ..core.session import discover_network_layers, prepare_network

GPKG, POSTGRES, MSSQL = "GeoPackage", "PostGIS", "SQL Server"


class OpenNetworkDialog(QDialog):
    """Load an existing network's tables into the current project."""

    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.setWindowTitle(util.tr("Open Existing Utility Network"))
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        box = QGroupBox(util.tr("Where the network is"))
        form = QFormLayout(box)
        self.backend_combo = QComboBox()
        self.backend_combo.addItems([GPKG, POSTGRES, MSSQL])
        self.backend_combo.currentTextChanged.connect(self._backend_changed)
        form.addRow(util.tr("Backend"), self.backend_combo)

        self.path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        browse = QPushButton(util.tr("Browse…"))
        browse.clicked.connect(self._browse)
        self.path_row.addWidget(self.path_edit)
        self.path_row.addWidget(browse)
        self.path_label = QLabel(util.tr("GeoPackage file"))
        form.addRow(self.path_label, self.path_row)

        self.connection_combo = QComboBox()
        self.connection_label = QLabel(util.tr("Connection"))
        form.addRow(self.connection_label, self.connection_combo)
        self.schema_edit = QLineEdit("public")
        self.schema_label = QLabel(util.tr("Schema"))
        form.addRow(self.schema_label, self.schema_edit)
        layout.addWidget(box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._open)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._backend_changed(GPKG)

    def _backend_changed(self, backend):
        is_gpkg = backend == GPKG
        self.path_label.setVisible(is_gpkg)
        for index in range(self.path_row.count()):
            widget = self.path_row.itemAt(index).widget()
            if widget is not None:
                widget.setVisible(is_gpkg)
        self.connection_label.setVisible(not is_gpkg)
        self.connection_combo.setVisible(not is_gpkg)
        self.schema_label.setVisible(not is_gpkg)
        self.schema_edit.setVisible(not is_gpkg)
        if is_gpkg:
            return
        provider = PROVIDER_KEY[POSTGIS if backend == POSTGRES else SQL_SERVER]
        self.connection_combo.clear()
        try:
            self.connection_combo.addItems(connection_names(provider))
        except RuntimeError:
            pass
        self.schema_edit.setText("public" if backend == POSTGRES else "dbo")

    def _browse(self):
        path, _selected = QFileDialog.getOpenFileName(
            self, util.tr("Open Utility Network GeoPackage"), self.path_edit.text(),
            "GeoPackage (*.gpkg)")
        if path:
            self.path_edit.setText(path)

    def _open(self):
        backend = self.backend_combo.currentText()
        try:
            if backend == GPKG:
                layers = open_network("ogr", self.path_edit.text())
            else:
                provider = PROVIDER_KEY[POSTGIS if backend == POSTGRES else SQL_SERVER]
                if self.connection_combo.count() == 0:
                    raise ValueError(util.tr(
                        "No saved connection for this database. Add one in the QGIS Browser first."))
                layers = open_network(provider, self.connection_combo.currentText(),
                                      self.schema_edit.text().strip())
        except (RuntimeError, ValueError) as err:
            QMessageBox.warning(self, util.tr("Open Existing Utility Network"), str(err))
            return
        if "Associations" not in layers:
            QMessageBox.warning(self, util.tr("Open Existing Utility Network"), util.tr(
                "No utility network was found there. The file or schema needs an Associations table."))
            return
        project = QgsProject.instance()
        if "Associations" in discover_network_layers(project):
            QMessageBox.warning(self, util.tr("Open Existing Utility Network"), util.tr(
                "This project already has a utility network loaded. Remove those layers first."))
            return
        group = project.layerTreeRoot().insertGroup(0, util.tr("Utility Network"))
        for layer in layers.values():
            project.addMapLayer(layer, False)
            group.addLayer(layer)
        ensure_lookup_tables(layers)
        prepare_network(layers)
        QMessageBox.information(self, util.tr("Open Existing Utility Network"),
                               util.tr("Opened {} layers.").format(len(layers)))
        self.accept()
