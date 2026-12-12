"""Export, report and sync dialogs. They only collect options; the main window runs them."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bagintel.services.export import ExportSpec, topic_file_stem

TOPIC_ROLE = Qt.ItemDataRole.UserRole + 30


def _dir_row(edit: QLineEdit, parent: QWidget, title: str) -> QHBoxLayout:
    browse = QPushButton("Browse…")

    def pick() -> None:
        d = QFileDialog.getExistingDirectory(parent, title, edit.text() or str(Path.home()))
        if d:
            edit.setText(d)

    browse.clicked.connect(pick)
    row = QHBoxLayout()
    row.addWidget(edit, 1)
    row.addWidget(browse)
    return row


def _topic_list(topics: list[tuple[str, str, bool]], checked: set[str]) -> QListWidget:
    lst = QListWidget()
    lst.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    for name, msgtype, ok in topics:
        item = QListWidgetItem(f"{name}   [{msgtype}]")
        item.setData(TOPIC_ROLE, name)
        flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
        if not ok:
            flags = Qt.ItemFlag.ItemIsUserCheckable  # disabled: no definition
            item.setToolTip("No message definition: supply --msg-defs (Settings)")
        item.setFlags(flags)
        item.setCheckState(Qt.CheckState.Checked if name in checked and ok
                           else Qt.CheckState.Unchecked)
        lst.addItem(item)
    return lst


def _checked(lst: QListWidget) -> list[str]:
    return [lst.item(i).data(TOPIC_ROLE) for i in range(lst.count())
            if lst.item(i).checkState() == Qt.CheckState.Checked]


# -- export ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ExportOptions:
    specs: list[ExportSpec]
    start_s: str | None
    end_s: str | None
    overwrite: bool
    skip_undecodable: bool


class ExportDialog(QDialog):
    def __init__(self, parent: QWidget, settings: QSettings, bag_name: str,
                 topics: list[tuple[str, str, bool]], selected: str | None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export topics")
        self.resize(640, 560)
        self.settings = settings
        default_dir = Path(str(settings.value("export_dir", str(Path.home())))) / (
            f"{bag_name}_export")
        self.out_dir = QLineEdit(str(default_dir))
        self.format = QComboBox()
        self.format.addItem("Parquet (all field types, lists, optional binary)", "parquet")
        self.format.addItem("CSV (scalar fields only)", "csv")
        self.fields = QLineEdit(placeholderText="all fields   (or e.g. pose.pose.position.x, "
                                                "twist.twist)")
        self.fields.setToolTip("Comma-separated field paths. Applies to every chosen topic.")
        self.include_binary = QCheckBox("Include binary payloads (images, point clouds)")
        self.start = QLineEdit(placeholderText="bag start")
        self.end = QLineEdit(placeholderText="bag end")
        self.overwrite = QCheckBox("Overwrite existing files")
        self.skip = QCheckBox("Skip messages that cannot be decoded (counted in the sidecar)")
        self.topics = _topic_list(topics, {selected} if selected else set())
        self.format.currentIndexChanged.connect(self._format_changed)

        form = QFormLayout()
        form.addRow("Output folder", _dir_row(self.out_dir, self, "Export folder"))
        form.addRow("Format", self.format)
        form.addRow("Fields", self.fields)
        form.addRow("", self.include_binary)
        w = QHBoxLayout()
        w.addWidget(self.start)
        w.addWidget(QLabel("to"))
        w.addWidget(self.end)
        w.addWidget(QLabel("s after bag start"))
        form.addRow("Window", w)
        form.addRow("", self.overwrite)
        form.addRow("", self.skip)
        sel = QHBoxLayout()
        sel.addWidget(QLabel("Topics (one file each, plus a .meta.json sidecar)"))
        sel.addStretch(1)
        for text, state in (("All", True), ("None", False)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, s=state: self._check_all(s))
            sel.addWidget(b)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Export")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(sel)
        lay.addWidget(self.topics, 1)
        lay.addWidget(buttons)
        self.options: ExportOptions | None = None

    def _format_changed(self) -> None:
        self.include_binary.setEnabled(self.format.currentData() == "parquet")

    def _check_all(self, state: bool) -> None:
        for i in range(self.topics.count()):
            item = self.topics.item(i)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                item.setCheckState(Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)

    def _accept(self) -> None:
        topics = _checked(self.topics)
        out = self.out_dir.text().strip()
        if not topics or not out:
            QMessageBox.warning(self, "Export", "Choose an output folder and at least one topic.")
            return
        fmt = self.format.currentData()
        fields = tuple(f.strip() for f in self.fields.text().split(",") if f.strip()) or None
        ext = ".parquet" if fmt == "parquet" else ".csv"
        out_dir = Path(out).expanduser()
        specs = [ExportSpec(t, out_dir / f"{topic_file_stem(t)}{ext}", fmt, fields,
                            self.include_binary.isChecked() and fmt == "parquet")
                 for t in topics]
        self.settings.setValue("export_dir", str(out_dir.parent))
        self.options = ExportOptions(specs, self.start.text().strip() or None,
                                     self.end.text().strip() or None,
                                     self.overwrite.isChecked(), self.skip.isChecked())
        self.accept()


# -- report ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ReportOptions:
    out_dir: Path
    formats: tuple[str, ...]
    plots: bool
    overwrite: bool
    start_s: str | None
    end_s: str | None
    sync_reference: str | None
    sync_topics: list[str]
    sync_source: str
    sync_tolerance_ms: float


class ReportDialog(QDialog):
    def __init__(self, parent: QWidget, settings: QSettings, bag_name: str,
                 topics: list[tuple[str, str, bool]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create report")
        self.resize(600, 560)
        self.settings = settings
        default = Path(str(settings.value("report_dir", str(Path.home())))) / (
            f"{bag_name}_report")
        self.out_dir = QLineEdit(str(default))
        self.html = QCheckBox("HTML (self-contained, plots embedded)", checked=True)
        self.md = QCheckBox("Markdown", checked=True)
        self.json = QCheckBox("JSON (machine-readable)", checked=True)
        self.plots = QCheckBox("Plots", checked=True)
        self.overwrite = QCheckBox("Overwrite an existing report")
        self.start = QLineEdit(placeholderText="bag start")
        self.end = QLineEdit(placeholderText="bag end")
        self.sync_ref = QComboBox()
        self.sync_ref.addItem("(no synchronization section)", None)
        for name, _t, _ok in topics:
            self.sync_ref.addItem(name, name)
        self.sync_targets = _topic_list(topics, set())
        self.sync_targets.setEnabled(False)
        self.sync_source = QComboBox()
        for label, v in (("Header time", "header"), ("Log time", "log"),
                         ("Auto (header if present)", "auto")):
            self.sync_source.addItem(label, v)
        self.tolerance = QDoubleSpinBox(minimum=0.001, maximum=60000, value=20, decimals=3,
                                        suffix=" ms")
        self.sync_ref.currentIndexChanged.connect(
            lambda: self.sync_targets.setEnabled(self.sync_ref.currentData() is not None))

        form = QFormLayout()
        form.addRow("Output folder", _dir_row(self.out_dir, self, "Report folder"))
        fmts = QVBoxLayout()
        for cb in (self.html, self.md, self.json, self.plots):
            fmts.addWidget(cb)
        form.addRow("Formats", fmts)
        form.addRow("", self.overwrite)
        w = QHBoxLayout()
        w.addWidget(self.start)
        w.addWidget(QLabel("to"))
        w.addWidget(self.end)
        w.addWidget(QLabel("s"))
        form.addRow("Window", w)
        form.addRow("Sync reference", self.sync_ref)
        form.addRow("Sync time", self.sync_source)
        form.addRow("Tolerance", self.tolerance)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Create report")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(QLabel("Sync targets (aligned against the reference)"))
        lay.addWidget(self.sync_targets, 1)
        lay.addWidget(buttons)
        self.options: ReportOptions | None = None

    def _accept(self) -> None:
        formats = tuple(f for f, cb in (("html", self.html), ("markdown", self.md),
                                        ("json", self.json)) if cb.isChecked())
        out = self.out_dir.text().strip()
        if not formats or not out:
            QMessageBox.warning(self, "Report", "Choose an output folder and a format.")
            return
        ref = self.sync_ref.currentData()
        targets = [t for t in _checked(self.sync_targets) if t != ref] if ref else []
        if ref and not targets:
            QMessageBox.warning(self, "Report", "Check at least one sync target, or choose "
                                "no synchronization section.")
            return
        out_dir = Path(out).expanduser()
        self.settings.setValue("report_dir", str(out_dir.parent))
        self.options = ReportOptions(
            out_dir, formats, self.plots.isChecked(), self.overwrite.isChecked(),
            self.start.text().strip() or None, self.end.text().strip() or None, ref, targets,
            self.sync_source.currentData(), self.tolerance.value())
        self.accept()


# -- settings --------------------------------------------------------------------------------
class SettingsDialog(QDialog):
    """Type profile and user message definitions, applied when a bag is (re)opened."""

    def __init__(self, parent: QWidget, ros_profile: str | None, msg_defs: str | None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(560, 200)
        from bagintel.schemas.builtin_profiles import available_profiles

        self.profile = QComboBox()
        self.profile.addItem("Automatic (from the bag)", None)
        for p in available_profiles():
            self.profile.addItem(p, p)
        self.profile.setCurrentIndex(max(0, self.profile.findData(ros_profile)))
        self.msg_defs = QLineEdit(msg_defs or "", placeholderText="none")
        self.msg_defs.setToolTip("Folder with .msg/.idl files (or a share/ folder of a ROS "
                                 "install) for custom or missing types")
        form = QFormLayout()
        form.addRow("Type profile", self.profile)
        form.addRow("Message definitions", _dir_row(self.msg_defs, self, "Definitions folder"))
        note = QLabel("Definitions embedded in the bag are always used first.")
        note.setStyleSheet("color: #5d6872")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addStretch(1)
        lay.addWidget(buttons)

    def values(self) -> tuple[str | None, str | None]:
        return self.profile.currentData(), self.msg_defs.text().strip() or None
