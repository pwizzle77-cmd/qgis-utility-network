"""QGIS Utility Network Manager plugin entry point."""

from pathlib import Path

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QAction, QIcon
from qgis.PyQt.QtWidgets import QMessageBox

from . import util

PLUGIN_DIR = Path(__file__).resolve().parent
MENU_NAME = "&Utility Network Manager"


def _icon(name: str) -> QIcon:
    return QIcon(str(PLUGIN_DIR / "resources" / "icons" / f"{name}.svg"))


class UtilityNetworkPlugin:
    """QGIS plugin entry point."""

    def __init__(self, iface):
        self.iface = iface
        self.actions = []
        self.toolbar = None
        self.associations_panel_widget = None
        self.dirty_tracker = None
        self.associations_overlay = None
        self.show_associations_action = None
        self.processing_provider = None
        self.trace_dialog = None

    def initGui(self):  # noqa: N802 (QGIS API name)
        # A toolbar of our own, not the generic shared one addToolBarIcon()
        # would use - a stable objectName is what lets a ribbon-customizer
        # (e.g. Keystone's "Customize Ribbon") list and assign it by name,
        # the same way it already does for every other plugin's own toolbar.
        self.toolbar = self.iface.addToolBar(util.tr("Utility Network Manager"))
        self.toolbar.setObjectName("UtilityNetworkManagerToolBar")
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.new_network_action = self._add_action(
            _icon("new_network"), util.tr("Create New Utility Network…"), self.create_new_network)
        self.open_network_action = self._add_action(
            _icon("open_network"), util.tr("Open Existing Utility Network…"), self.open_existing_network)
        self.associations_action = self._add_action(
            _icon("associations"), util.tr("Associations Panel"), self.show_associations_panel)
        self.validate_action = self._add_action(
            _icon("validate"), util.tr("Validate Topology…"), self.validate_topology)
        self.terminal_config_action = self._add_action(
            _icon("terminals"), util.tr("Terminal Configurations…"), self.edit_terminal_configurations)
        self.rules_action = self._add_action(
            _icon("rules"), util.tr("Rules Manager…"), self.edit_rules)
        self.subnetworks_action = self._add_action(
            _icon("subnetworks"), util.tr("Find Subnetworks…"), self.find_subnetworks)
        self.trace_action = self._add_action(
            _icon("trace"), util.tr("Run A Trace…"), self.run_trace)
        self.templates_action = self._add_action(
            _icon("templates"), util.tr("Feature Templates…"), self.edit_templates)
        self.classification_action = self._add_action(
            _icon("classification"), util.tr("Classification Manager…"), self.edit_classification)
        self.symbology_action = self._add_action(
            _icon("symbology"), util.tr("Apply Classification Symbology"), self.apply_symbology)
        self.show_associations_action = self._add_action(
            _icon("show_associations"), util.tr("Show Associations"), self.toggle_associations_overlay)
        self.show_associations_action.setCheckable(True)
        self.refresh_widgets_action = self._add_action(
            _icon("refresh"), util.tr("Reapply Classification Dropdowns"), self.refresh_classification_widgets)

        from qgis.core import QgsApplication, QgsProject
        from .processing.provider import UtilityNetworkProcessingProvider
        self.processing_provider = UtilityNetworkProcessingProvider()
        QgsApplication.processingRegistry().addProvider(self.processing_provider)
        project = QgsProject.instance()
        project.readProject.connect(self._on_project_read)
        project.cleared.connect(self._on_project_cleared)

    def unload(self):
        for action in self.actions:
            self.iface.removePluginMenu(MENU_NAME, action)
        if self.toolbar is not None:
            self.iface.mainWindow().removeToolBar(self.toolbar)
            self.toolbar = None
        self._release_session()
        if self.processing_provider is not None:
            from qgis.core import QgsApplication
            QgsApplication.processingRegistry().removeProvider(self.processing_provider)
            self.processing_provider = None
        from qgis.core import QgsProject
        project = QgsProject.instance()
        for signal, slot in (
                (project.readProject, self._on_project_read),
                (project.cleared, self._on_project_cleared)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _release_session(self):
        """Drop the dock, overlay, and dirty tracker held from the project
        that was open when they were created."""
        if self.dirty_tracker is not None:
            self.dirty_tracker.stop()
            self.dirty_tracker = None
        if self.associations_overlay is not None:
            self.associations_overlay.stop()
            self.associations_overlay = None
            if self.show_associations_action is not None:
                self.show_associations_action.setChecked(False)
        if self.associations_panel_widget is not None:
            self.associations_panel_widget.stop()
            self.iface.mainWindow().removeDockWidget(self.associations_panel_widget)
            self.associations_panel_widget.deleteLater()
            self.associations_panel_widget = None
        if self.trace_dialog is not None:
            self.trace_dialog.close()

    def _add_action(self, icon, text, slot):
        action = QAction(icon, text, self.iface.mainWindow())
        action.triggered.connect(slot)
        self.iface.addPluginToMenu(MENU_NAME, action)
        self.toolbar.addAction(action)
        self.actions.append(action)
        return action

    # -------------------------------------------------------------- network
    def _active_network_layers(self):
        """This project's utility network layers, by name; ``None`` (with a
        message to the user) if none are loaded."""
        from qgis.core import QgsProject
        from .core.session import discover_network_layers
        layers = discover_network_layers(QgsProject.instance())
        if not layers or "Associations" not in layers:
            QMessageBox.information(
                self.iface.mainWindow(), util.tr("Utility Network Manager"),
                util.tr("No utility network is loaded in this project. "
                       "Use Create New Utility Network or Open Existing Utility Network first."))
            return None
        from .core.schema import ensure_lookup_tables
        try:
            ensure_lookup_tables(layers)
        except RuntimeError as err:
            QMessageBox.critical(
                self.iface.mainWindow(), util.tr("Utility Network Manager"),
                util.tr("Could not add a missing system table:\n{}").format(err))
            return None
        return layers

    def _ensure_dirty_tracker(self, layers_by_table):
        from .core.session import spatial_layers
        from .core.topology import DirtyAreaTracker
        if self.dirty_tracker is None:
            self.dirty_tracker = DirtyAreaTracker(spatial_layers(layers_by_table))
        return self.dirty_tracker

    def _on_project_read(self, *_args):
        """Re-wires every loaded utility network's classification dropdowns
        against the layer objects this project just loaded - their widget
        setup isn't saved with the GeoPackage, only with a project, so a
        GeoPackage opened fresh in an unrelated project needs it redone
        against its own newly-loaded layers."""
        from qgis.core import QgsProject
        from .core.session import discover_network_layers, prepare_network
        layers = discover_network_layers(QgsProject.instance())
        if layers:
            prepare_network(layers)

    def _on_project_cleared(self):
        self._release_session()

    def _load_rule_set(self, layers_by_table):
        if "NetworkRules" not in layers_by_table or "AttributeRules" not in layers_by_table:
            return None
        from .core.rules import load_rule_set
        return load_rule_set(layers_by_table["NetworkRules"], layers_by_table["AttributeRules"])

    # --------------------------------------------------------------- actions
    def create_new_network(self):
        from .ui.new_network_dialog import NewNetworkDialog
        NewNetworkDialog(self.iface).exec()

    def open_existing_network(self):
        from .ui.open_network_dialog import OpenNetworkDialog
        OpenNetworkDialog(self.iface).exec()

    def show_associations_panel(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        if self.associations_panel_widget is not None:
            self.associations_panel_widget.show()
            self.associations_panel_widget.raise_()
            return
        from .ui.associations_panel import associations_panel
        self.associations_panel_widget = associations_panel(
            self.iface, layers, layers["Associations"],
            layers.get("AssetTypes"), layers.get("TerminalConfigurations"),
            layers.get("AssetGroups"), self._load_rule_set(layers))

    def validate_topology(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        tracker = self._ensure_dirty_tracker(layers)
        from .ui.topology_dialog import TopologyDialog
        TopologyDialog(self.iface, layers, layers["Associations"], tracker,
                       self._load_rule_set(layers)).exec()

    def edit_terminal_configurations(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .ui.terminal_config_dialog import TerminalConfigDialog
        TerminalConfigDialog(self.iface, layers["TerminalConfigurations"]).exec()

    def edit_rules(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .ui.rules_dialog import RulesDialog
        RulesDialog(self.iface, layers).exec()

    def find_subnetworks(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .ui.subnetworks_dialog import SubnetworksDialog
        dialog = SubnetworksDialog(self.iface, layers, layers["Associations"])
        dialog.exec()
        dialog.stop()

    def run_trace(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        if self.trace_dialog is not None:
            self.trace_dialog.show()
            self.trace_dialog.raise_()
            self.trace_dialog.activateWindow()
            return
        from .ui.trace_dialog import TraceDialog
        dialog = TraceDialog(self.iface, layers, layers["Associations"],
                             layers.get("AssetTypes"), layers.get("TerminalConfigurations"))
        # Modeless so Add (click map) can reach the canvas. exec() would block it.
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.finished.connect(self._on_trace_dialog_finished)
        self.trace_dialog = dialog
        dialog.show()

    def _on_trace_dialog_finished(self, *_args):
        dialog = self.trace_dialog
        self.trace_dialog = None
        if dialog is not None:
            dialog.stop()

    def edit_templates(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .ui.templates_dialog import TemplatesDialog
        dialog = TemplatesDialog(self.iface, layers)
        dialog.exec()
        dialog.stop()

    def refresh_classification_widgets(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .core.schema import configure_all_widgets
        configure_all_widgets(layers)
        QMessageBox.information(
            self.iface.mainWindow(), util.tr("Utility Network Manager"),
            util.tr("Reapplied the classification dropdowns on every network layer in this project."))

    def edit_classification(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        from .ui.classification_dialog import ClassificationDialog
        ClassificationDialog(self.iface, layers).exec()

    def apply_symbology(self):
        layers = self._active_network_layers()
        if layers is None:
            return
        group_table, type_table = layers.get("AssetGroups"), layers.get("AssetTypes")
        if group_table is None or type_table is None:
            return
        from .core.session import spatial_layers
        from .core.symbology import apply_classification_symbology
        from .core.terminals import domain_and_class_of_table
        count = 0
        for table_name, layer in spatial_layers(layers).items():
            parsed = domain_and_class_of_table(table_name)
            if parsed is None:
                continue
            domain_network, network_class = parsed
            apply_classification_symbology(layer, group_table, type_table, domain_network, network_class)
            layer.triggerRepaint()
            count += 1
        QMessageBox.information(
            self.iface.mainWindow(), util.tr("Utility Network Manager"),
            util.tr("Applied classification symbology to {} layer(s).").format(count))

    def toggle_associations_overlay(self):
        if self.associations_overlay is not None:
            self.associations_overlay.stop()
            self.associations_overlay = None
            self.show_associations_action.setChecked(False)
            return
        layers = self._active_network_layers()
        if layers is None:
            self.show_associations_action.setChecked(False)
            return
        from .core.session import spatial_layers
        from .ui.associations_overlay import AssociationsOverlay
        self.associations_overlay = AssociationsOverlay(
            self.iface.mapCanvas(), spatial_layers(layers), layers["Associations"])
        self.associations_overlay.show()
        self.show_associations_action.setChecked(True)
