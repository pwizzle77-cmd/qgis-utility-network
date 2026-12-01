"""Terminal Configuration editor: name, terminals (with directionality) and
valid paths between them - section 3 of the plugin's spec. Saved straight
into the active network's TerminalConfigurations table on every change, so
there's no separate Save step to forget.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)

from ..config.terminals import DIRECTIONS
from .. import util
from ..core import terminals as T

CONFIG_ROLE = Qt.ItemDataRole.UserRole


class TerminalConfigDialog(QDialog):
    def __init__(self, iface, terminal_config_table, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.terminal_config_table = terminal_config_table
        self.configs = T.load_terminal_configurations(terminal_config_table)
        self.current_id = None
        self.setWindowTitle(util.tr("Terminal Configurations"))
        self.setMinimumSize(640, 420)

        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel(util.tr("Configurations")))
        self.config_list = QListWidget()
        self.config_list.currentItemChanged.connect(self._config_selected)
        left_layout.addWidget(self.config_list)
        config_buttons = QHBoxLayout()
        add_config = QPushButton(util.tr("Add"))
        add_config.clicked.connect(self._add_config)
        rename_config = QPushButton(util.tr("Rename"))
        rename_config.clicked.connect(self._rename_config)
        remove_config = QPushButton(util.tr("Delete"))
        remove_config.clicked.connect(self._remove_config)
        for button in (add_config, rename_config, remove_config):
            config_buttons.addWidget(button)
        left_layout.addLayout(config_buttons)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        terminals_box = QGroupBox(util.tr("Terminals"))
        terminals_layout = QVBoxLayout(terminals_box)
        self.terminal_list = QListWidget()
        terminals_layout.addWidget(self.terminal_list)
        terminal_buttons = QHBoxLayout()
        self.upstream_check = QCheckBox(util.tr("Upstream"))
        add_terminal = QPushButton(util.tr("Add Terminal"))
        add_terminal.clicked.connect(self._add_terminal)
        remove_terminal = QPushButton(util.tr("Remove Terminal"))
        remove_terminal.clicked.connect(self._remove_terminal)
        terminal_buttons.addWidget(add_terminal)
        terminal_buttons.addWidget(remove_terminal)
        terminals_layout.addLayout(terminal_buttons)
        right_layout.addWidget(terminals_box)

        paths_box = QGroupBox(util.tr("Valid Paths"))
        paths_layout = QVBoxLayout(paths_box)
        self.path_list = QListWidget()
        paths_layout.addWidget(self.path_list)
        path_row = QHBoxLayout()
        self.from_combo = QComboBox()
        self.to_combo = QComboBox()
        self.direction_combo = QComboBox()
        self.direction_combo.addItems(list(DIRECTIONS))
        path_row.addWidget(self.from_combo)
        path_row.addWidget(QLabel("→"))
        path_row.addWidget(self.to_combo)
        path_row.addWidget(self.direction_combo)
        paths_layout.addLayout(path_row)
        path_buttons = QHBoxLayout()
        add_path = QPushButton(util.tr("Add Path"))
        add_path.clicked.connect(self._add_path)
        remove_path = QPushButton(util.tr("Remove Path"))
        remove_path.clicked.connect(self._remove_path)
        path_buttons.addWidget(add_path)
        path_buttons.addWidget(remove_path)
        paths_layout.addLayout(path_buttons)
        right_layout.addWidget(paths_box)
        splitter.addWidget(right)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)

        self._reload_config_list()

    # ------------------------------------------------------------ helpers
    def _current(self):
        return self.configs.get(self.current_id)

    def _save(self):
        config = self._current()
        if config is not None:
            T.save_terminal_configuration(self.terminal_config_table, config)

    def _reload_config_list(self, select_id=None):
        self.config_list.blockSignals(True)
        self.config_list.clear()
        for config_id, config in sorted(self.configs.items()):
            item = QListWidgetItem(config.name)
            item.setData(CONFIG_ROLE, config_id)
            self.config_list.addItem(item)
            if config_id == select_id:
                self.config_list.setCurrentItem(item)
        self.config_list.blockSignals(False)
        if select_id is not None:
            self.current_id = select_id
            self._refresh_terminals_and_paths()
        elif self.config_list.count() == 0:
            self.current_id = None
            self._refresh_terminals_and_paths()

    def _config_selected(self, item, _previous):
        self.current_id = item.data(CONFIG_ROLE) if item is not None else None
        self._refresh_terminals_and_paths()

    def _refresh_terminals_and_paths(self):
        self.terminal_list.clear()
        self.from_combo.clear()
        self.to_combo.clear()
        self.path_list.clear()
        config = self._current()
        if config is None:
            return
        for terminal in config.terminals:
            label = f"{terminal.name}{' (upstream)' if terminal.is_upstream else ''}"
            item = QListWidgetItem(label)
            item.setData(CONFIG_ROLE, terminal.id)
            self.terminal_list.addItem(item)
            self.from_combo.addItem(terminal.name, terminal.id)
            self.to_combo.addItem(terminal.name, terminal.id)
        for path in config.paths:
            from_name = config.terminal(path.from_terminal).name
            to_name = config.terminal(path.to_terminal).name
            self.path_list.addItem(f"{from_name} → {to_name}  ({path.direction})")

    # --------------------------------------------------------- config CRUD
    def _add_config(self):
        name, ok = QInputDialog.getText(self, util.tr("Add Configuration"), util.tr("Name:"))
        if not ok or not name.strip():
            return
        config_id = max(self.configs, default=0) + 1
        from ..config.terminals import TerminalConfiguration
        config = TerminalConfiguration(config_id, name.strip())
        self.configs[config_id] = config
        T.save_terminal_configuration(self.terminal_config_table, config)
        self._reload_config_list(select_id=config_id)

    def _rename_config(self):
        config = self._current()
        if config is None:
            return
        name, ok = QInputDialog.getText(self, util.tr("Rename Configuration"),
                                       util.tr("Name:"), text=config.name)
        if not ok or not name.strip():
            return
        config.name = name.strip()
        self._save()
        self._reload_config_list(select_id=config.id)

    def _remove_config(self):
        config = self._current()
        if config is None:
            return
        if QMessageBox.question(
                self, util.tr("Delete Configuration"),
                util.tr('Delete "{}"? Asset types using it will lose it.').format(config.name),
        ) != QMessageBox.StandardButton.Yes:
            return
        T.delete_terminal_configuration(self.terminal_config_table, config.id)
        del self.configs[config.id]
        self.current_id = None
        self._reload_config_list()

    # ------------------------------------------------------------ terminals
    def _add_terminal(self):
        config = self._current()
        if config is None:
            return
        name, ok = QInputDialog.getText(self, util.tr("Add Terminal"), util.tr("Name:"))
        if not ok or not name.strip():
            return
        if any(t.name == name.strip() for t in config.terminals):
            QMessageBox.warning(self, util.tr("Add Terminal"),
                               util.tr('"{}" already exists.').format(name.strip()))
            return
        from ..config.terminals import Terminal
        config.terminals.append(
            Terminal(config.next_terminal_id(), name.strip(), self.upstream_check.isChecked()))
        self._save()
        self._refresh_terminals_and_paths()

    def _remove_terminal(self):
        config = self._current()
        item = self.terminal_list.currentItem()
        if config is None or item is None:
            return
        terminal_id = item.data(CONFIG_ROLE)
        config.terminals = [t for t in config.terminals if t.id != terminal_id]
        config.paths = [p for p in config.paths
                       if terminal_id not in (p.from_terminal, p.to_terminal)]
        self._save()
        self._refresh_terminals_and_paths()

    # ---------------------------------------------------------------- paths
    def _add_path(self):
        config = self._current()
        if config is None or self.from_combo.count() < 2:
            return
        from_id = self.from_combo.currentData()
        to_id = self.to_combo.currentData()
        direction = self.direction_combo.currentText()
        if from_id == to_id:
            QMessageBox.warning(self, util.tr("Add Path"),
                               util.tr("A terminal cannot have a path to itself."))
            return
        if config.path_between(from_id, to_id) is not None:
            QMessageBox.warning(self, util.tr("Add Path"),
                               util.tr("A path between these terminals already exists."))
            return
        from ..config.terminals import TerminalPath
        config.paths.append(TerminalPath(from_id, to_id, direction))
        self._save()
        self._refresh_terminals_and_paths()

    def _remove_path(self):
        config = self._current()
        item = self.path_list.currentItem()
        if config is None or item is None:
            return
        index = self.path_list.row(item)
        del config.paths[index]
        self._save()
        self._refresh_terminals_and_paths()
