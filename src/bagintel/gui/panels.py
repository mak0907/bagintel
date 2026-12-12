"""Library sidebar, overview and topic browser panels."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableView,
    QTabWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bagintel.core.models import Issue, Severity
from bagintel.core.timefmt import iso_utc
from bagintel.gui.models import (
    SEVERITY_COLORS,
    SORT_ROLE,
    TOPIC_ROLE,
    TopicTableModel,
)
from bagintel.inventory.discovery import find_bags

PATH_ROLE = Qt.ItemDataRole.UserRole + 10


class LibraryPanel(QWidget):
    """Remembered bags. Selecting one opens it."""

    bag_selected = Signal(Path)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.itemActivated.connect(self._activated)
        self.list.itemClicked.connect(self._activated)
        self.filter = QLineEdit(placeholderText="Filter bags…", clearButtonEnabled=True)
        self.filter.textChanged.connect(self._apply_filter)
        add = QPushButton("Add bag…")
        add.clicked.connect(self.add_bag_dialog)
        scan = QPushButton("Add folder…")
        scan.setToolTip("Find every bag below a folder")
        scan.clicked.connect(self.add_folder_dialog)
        remove = QPushButton("Remove")
        remove.setToolTip("Remove from the list (the bag itself is not touched)")
        remove.clicked.connect(self.remove_selected)
        buttons = QHBoxLayout()
        for b in (add, scan, remove):
            buttons.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.filter)
        lay.addWidget(self.list, 1)
        lay.addLayout(buttons)
        for p in settings.value("library", [], list) or []:
            self._add_item(Path(p), save=False)

    def paths(self) -> list[Path]:
        return [Path(self.list.item(i).data(PATH_ROLE)) for i in range(self.list.count())]

    def _save(self) -> None:
        self.settings.setValue("library", [str(p) for p in self.paths()])

    def _add_item(self, path: Path, save: bool = True) -> QListWidgetItem:
        for i in range(self.list.count()):
            if Path(self.list.item(i).data(PATH_ROLE)) == path:
                return self.list.item(i)
        item = QListWidgetItem(path.name or str(path))
        item.setData(PATH_ROLE, str(path))
        item.setToolTip(str(path))
        self.list.addItem(item)
        if save:
            self._save()
        return item

    def add(self, path: Path, select: bool = False) -> None:
        item = self._add_item(path.resolve())
        if select:
            self.list.setCurrentItem(item)

    def mark_current(self, path: Path | None) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            font = item.font()
            font.setBold(path is not None and Path(item.data(PATH_ROLE)) == path)
            item.setFont(font)

    def add_bag_dialog(self) -> None:
        start = str(self.settings.value("last_dir", str(Path.home())))
        path = QFileDialog.getExistingDirectory(self, "Open bag directory", start)
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.add(Path(path), select=True)
            self.bag_selected.emit(Path(path).resolve())

    def add_file_dialog(self) -> None:
        start = str(self.settings.value("last_dir", str(Path.home())))
        path, _ = QFileDialog.getOpenFileName(self, "Open bag file", start,
                                              "ROS 2 bag files (*.mcap *.db3);;All files (*)")
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.add(Path(path), select=True)
            self.bag_selected.emit(Path(path).resolve())

    def add_folder_dialog(self) -> None:
        start = str(self.settings.value("last_dir", str(Path.home())))
        path = QFileDialog.getExistingDirectory(self, "Find bags below folder", start)
        if path:
            self.settings.setValue("last_dir", path)
            n = self.add_folder(Path(path))
            if n == 0:
                QMessageBox.information(self, "No bags found",
                                        f"No ROS 2 bags were found below {path}.")

    def add_folder(self, folder: Path) -> int:
        bags = find_bags(folder)
        for b in bags:
            self._add_item(b.resolve(), save=False)
        self._save()
        return len(bags)

    def remove_selected(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self._save()

    def _activated(self, item: QListWidgetItem) -> None:
        self.bag_selected.emit(Path(item.data(PATH_ROLE)))

    def _apply_filter(self, text: str) -> None:
        t = text.lower()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(t) and t not in item.data(PATH_ROLE).lower())


class IssueTree(QTreeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setHeaderLabels(["Severity", "Code", "Topic", "Message"])
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

    def set_issues(self, issues: list[Issue]) -> None:
        self.clear()
        for i in issues:
            item = QTreeWidgetItem([i.severity.value, i.code, i.topic or "", i.message])
            item.setForeground(0, QBrush(SEVERITY_COLORS[i.severity]))
            item.setToolTip(3, i.message)
            self.addTopLevelItem(item)
        for c in range(3):
            self.resizeColumnToContents(c)


class OverviewPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(False)
        self.issues = IssueTree()
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.text)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        self.issue_label = QLabel("<b>Issues</b>")
        bl.addWidget(self.issue_label)
        bl.addWidget(self.issues)
        split.addWidget(box)
        split.setSizes([330, 400])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    def show_summary(self, html: str, issues: list[Issue]) -> None:
        self.text.setHtml(html)
        self.issue_label.setText(f"<b>Issues ({len(issues)})</b>")
        self.issues.set_issues(issues)

    def clear(self) -> None:
        self.text.setHtml("")
        self.issues.clear()


class _TopicFilter(QSortFilterProxyModel):
    """Every word of the search text must appear in the topic, type or schema."""

    def __init__(self) -> None:
        super().__init__()
        self.words: list[str] = []

    def set_text(self, text: str) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.9
            self.beginFilterChange()
            self.words = text.lower().split()
            self.endFilterChange()
        else:
            self.words = text.lower().split()
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:
        if not self.words:
            return True
        m = self.sourceModel()
        hay = " ".join(str(m.index(row, c, parent).data() or "") for c in (0, 1, 7)).lower()
        return all(w in hay for w in self.words)


class TopicsPanel(QWidget):
    """Searchable topic table, details of the selected topic and a message preview."""

    topic_selected = Signal(str)
    preview_requested = Signal(str, int, str)  # topic, count, start seconds ("" = start)

    def __init__(self) -> None:
        super().__init__()
        self.model = TopicTableModel()
        self.proxy = _TopicFilter()
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)
        self.search = QLineEdit(placeholderText="Search topics, types or schema (e.g. imu "
                                                "missing)", clearButtonEnabled=True)
        self.search.textChanged.connect(self._filter)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        self.count_label = QLabel()

        self.details = QTextBrowser()
        self.preview_tree = QTreeWidget()
        self.preview_tree.setHeaderLabels(["Field", "Value", "Type"])
        self.preview_tree.setAlternatingRowColors(True)
        self.preview_count = QSpinBox(minimum=1, maximum=1000, value=10)
        self.preview_start = QLineEdit(placeholderText="0")
        self.preview_start.setMaximumWidth(80)
        self.preview_start.setToolTip("Seconds after the bag start (log time)")
        self.preview_button = QPushButton("Load messages")
        self.preview_button.clicked.connect(self._request_preview)
        self.preview_info = QLabel()
        pv = QWidget()
        pl = QVBoxLayout(pv)
        pl.setContentsMargins(0, 4, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("First"))
        row.addWidget(self.preview_count)
        row.addWidget(QLabel("messages from"))
        row.addWidget(self.preview_start)
        row.addWidget(QLabel("s"))
        row.addWidget(self.preview_button)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addWidget(self.preview_info)
        pl.addWidget(self.preview_tree, 1)

        self.side = QTabWidget()
        self.side.addTab(self.details, "Details")
        self.side.addTab(pv, "Messages")

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.count_label)
        ll.addLayout(top)
        ll.addWidget(self.table, 1)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(self.side)
        split.setSizes([640, 560])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._current: str | None = None

    # -- data -------------------------------------------------------------------------------
    def set_topics(self, summary, rates=None, issues=None) -> None:
        keep = self._current
        self.model.set_data(summary, rates, issues)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(0, min(self.table.columnWidth(0), 340))
        self.table.setColumnWidth(1, min(self.table.columnWidth(1), 280))
        self._update_count()
        if keep:
            self.select_topic(keep)

    def select_topic(self, topic: str) -> None:
        for r in range(self.proxy.rowCount()):
            if self.proxy.index(r, 0).data(TOPIC_ROLE) == topic:
                self.table.selectRow(r)
                return

    def current_topic(self) -> str | None:
        return self._current

    def show_details(self, html: str) -> None:
        bar = self.details.verticalScrollBar().value()
        self.details.setHtml(html)
        self.details.verticalScrollBar().setValue(bar)

    def show_preview(self, preview) -> None:
        self.preview_tree.clear()
        start = preview.bag_start_ns or 0
        n_bad = 0
        for m in preview.messages:
            t = (m.log_time_ns - start) / 1e9
            label = f"#{m.index}  log {t:.6f} s"
            if m.header_time_ns is not None:
                label += f"  header {(m.header_time_ns - start) / 1e9:.6f} s"
            top = QTreeWidgetItem([label, "" if m.root is not None else m.status, m.status])
            top.setToolTip(0, f"log time {iso_utc(m.log_time_ns)}  ({m.log_time_ns} ns)")
            if m.root is None:
                n_bad += 1
                top.addChild(QTreeWidgetItem(["error", m.error or m.status, ""]))
                top.setForeground(2, QBrush(SEVERITY_COLORS[Severity.ERROR]))
            else:
                for child in m.root.children:
                    top.addChild(_tree_item(child))
            self.preview_tree.addTopLevelItem(top)
        if preview.messages:
            first = self.preview_tree.topLevelItem(0)
            first.setExpanded(True)
            for i in range(first.childCount()):  # one more level: header, pose, ...
                if first.child(i).childCount() <= 12:
                    first.child(i).setExpanded(True)
        self.preview_tree.resizeColumnToContents(0)
        self.preview_tree.setColumnWidth(0, min(self.preview_tree.columnWidth(0) + 40, 360))
        self.preview_tree.setColumnWidth(1, 300)
        info = f"{preview.topic} ({preview.message_type}): {len(preview.messages)} message(s)"
        if n_bad:
            info += f", {n_bad} could not be decoded"
        self.preview_info.setText(info)

    def clear(self) -> None:
        self._current = None
        self.model.set_data(None)
        self.details.setHtml("")
        self.preview_tree.clear()
        self.preview_info.setText("")
        self._update_count()

    # -- internals --------------------------------------------------------------------------
    def _filter(self, text: str) -> None:
        self.proxy.set_text(text)
        self._update_count()

    def _update_count(self) -> None:
        total, shown = self.model.rowCount(), self.proxy.rowCount()
        self.count_label.setText(f"{shown} of {total} topics" if shown != total
                                 else f"{total} topics")

    def _row_changed(self, current, _previous) -> None:
        if not current.isValid():
            return
        topic = current.data(TOPIC_ROLE)
        if topic != self._current:
            self._current = topic
            self.preview_tree.clear()
            self.preview_info.setText("")
            self.topic_selected.emit(topic)

    def _request_preview(self) -> None:
        if self._current:
            self.preview_requested.emit(self._current, self.preview_count.value(),
                                        self.preview_start.text().strip())


def _tree_item(node) -> QTreeWidgetItem:
    item = QTreeWidgetItem([node.name, node.value, node.type])
    item.setToolTip(1, node.value[:2000])
    for c in node.children:
        item.addChild(_tree_item(c))
    return item
