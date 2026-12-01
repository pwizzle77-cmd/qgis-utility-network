"""Create New Utility Network wizard: pick a destination, which domain
networks to include, and build the schema there."""

from qgis.core import QgsCoordinateReferenceSystem, QgsProject
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QVBoxLayout,
)

from ..config.classification import STARTER_TEMPLATES, starter_classification
from ..core.backend import DatabaseTarget, GeoPackageTarget, POSTGIS, SQL_SERVER
from .. import util

GPKG, POSTGRES, MSSQL = "GeoPackage", "PostGIS", "SQL Server"


class NewNetworkDialog(QDialog):
    """Lets the user pick a backend, a destination and which domain networks
    to start with, then builds the schema and loads it into the project."""

    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.setWindowTitle(util.tr("Create New Utility Network"))
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)

        backend_box = QGroupBox(util.tr("Where to create it"))
        form = QFormLayout(backend_box)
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

        self.host_edit = QLineEdit()
        self.database_edit = QLineEdit()
        self.schema_edit = QLineEdit("public")
        self.user_edit = QLineEdit()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.db_fields = [
            (util.tr("Host"), self.host_edit), (util.tr("Database"), self.database_edit),
            (util.tr("Schema"), self.schema_edit), (util.tr("User"), self.user_edit),
            (util.tr("Password"), self.password_edit),
        ]
        for label, field in self.db_fields:
            form.addRow(label, field)
        self.db_field_labels = [form.labelForField(field) for _label, field in self.db_fields]
        layout.addWidget(backend_box)

        domains_box = QGroupBox(util.tr("Domain networks"))
        domains_layout = QVBoxLayout(domains_box)
        self.domain_checks = []
        for name in STARTER_TEMPLATES:
            check = QCheckBox(name)
            check.setChecked(name in ("Electric", "Water"))
            domains_layout.addWidget(check)
            self.domain_checks.append(check)
        other_row = QHBoxLayout()
        self.other_edit = QLineEdit()
        self.other_edit.setPlaceholderText(util.tr("Other domain network name (optional)"))
        other_row.addWidget(self.other_edit)
        domains_layout.addLayout(other_row)
        self.structure_check = QCheckBox(util.tr("Include shared Structure network"))
        self.structure_check.setChecked(True)
        domains_layout.addWidget(self.structure_check)
        layout.addWidget(domains_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._create)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._backend_changed(GPKG)

    def _backend_changed(self, backend):
        is_gpkg = backend == GPKG
        self.path_label.setVisible(is_gpkg)
        self.path_edit.setVisible(is_gpkg)
        for i in range(self.path_row.count()):
            self.path_row.itemAt(i).widget().setVisible(is_gpkg)
        for _label, field in self.db_fields:
            field.setVisible(not is_gpkg)
        for label_widget in self.db_field_labels:
            if label_widget is not None:
                label_widget.setVisible(not is_gpkg)

    def _browse(self):
        path, _filter = QFileDialog.getSaveFileName(
            self, util.tr("New Utility Network GeoPackage"), self.path_edit.text(),
            "GeoPackage (*.gpkg)")
        if path:
            if not path.lower().endswith(".gpkg"):
                path += ".gpkg"
            self.path_edit.setText(path)

    def _domain_names(self):
        names = [c.text() for c in self.domain_checks if c.isChecked()]
        if self.other_edit.text().strip():
            names.append(self.other_edit.text().strip())
        return names

    def _target(self):
        backend = self.backend_combo.currentText()
        if backend == GPKG:
            if not self.path_edit.text().strip():
                raise ValueError(util.tr("Choose a GeoPackage file."))
            return GeoPackageTarget(self.path_edit.text().strip())
        kind = POSTGIS if backend == POSTGRES else SQL_SERVER
        if not self.host_edit.text().strip() or not self.database_edit.text().strip():
            raise ValueError(util.tr("Host and database are required."))
        return DatabaseTarget(
            kind=kind, host=self.host_edit.text().strip(),
            database=self.database_edit.text().strip(),
            schema=self.schema_edit.text().strip() or "public",
            user=self.user_edit.text(), password=self.password_edit.text())

    def _create(self):
        from ..core.schema import create_utility_network
        domain_names = self._domain_names()
        if not domain_names:
            QMessageBox.warning(self, util.tr("Create New Utility Network"),
                               util.tr("Pick at least one domain network."))
            return
        try:
            target = self._target()
        except ValueError as err:
            QMessageBox.warning(self, util.tr("Create New Utility Network"), str(err))
            return
        classification = starter_classification(
            domain_names, include_structure=self.structure_check.isChecked())
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        if not crs.isValid():
            crs = QgsCoordinateReferenceSystem("EPSG:4326")
        try:
            layers = create_utility_network(target, classification, crs)
        except Exception as err:  # noqa: BLE001 - surfaced to the user, not swallowed
            QMessageBox.critical(self, util.tr("Create New Utility Network"),
                                util.tr("Could not create the network:\n{}").format(err))
            return
        group = QgsProject.instance().layerTreeRoot().insertGroup(0, util.tr("Utility Network"))
        for layer in layers.values():
            QgsProject.instance().addMapLayer(layer, False)
            group.addLayer(layer)
        QMessageBox.information(self, util.tr("Create New Utility Network"),
                               util.tr("Created {} layers.").format(len(layers)))
        self.accept()
