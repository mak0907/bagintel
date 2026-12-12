"""Plot workspace: numeric fields of one topic over time."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from bagintel.core.errors import BagIntelError
from bagintel.services.explore import FieldInfo, Series

FieldsProvider = Callable[[str], list[FieldInfo]]
FIELD_ROLE = Qt.ItemDataRole.UserRole + 20


class PlotPanel(QWidget):
    """Choose a topic and fields; the main window runs the extraction and calls show_series."""

    plot_requested = Signal(str, list, str, str, str)  # topic, fields, time source, start, end

    def __init__(self, fields_provider: FieldsProvider) -> None:
        super().__init__()
        self.fields_provider = fields_provider
        self.topic = QComboBox()
        self.topic.setMinimumContentsLength(24)
        self.topic.currentIndexChanged.connect(self._topic_changed)
        self.fields = QListWidget()
        self.fields.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.fields.setToolTip("Numeric fields. Ctrl/Shift-click to plot several.")
        self.element = QLineEdit(placeholderText="e.g. ranges[0], position[2]")
        self.element.setToolTip("Any numeric field path, including array elements")
        add = QPushButton("Add")
        add.clicked.connect(self._add_element)
        self.element.returnPressed.connect(self._add_element)
        self.time_source = QComboBox()
        self.time_source.addItem("Log time (recorder)", "log")
        self.time_source.addItem("Header time (publisher)", "header")
        self.start = QLineEdit(placeholderText="start")
        self.end = QLineEdit(placeholderText="end")
        self.separate = QCheckBox("One axis per field")
        self.plot_button = QPushButton("Plot")
        self.plot_button.setDefault(True)
        self.plot_button.clicked.connect(self._request)
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Topic", self.topic)
        controls = QWidget()
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(form)
        cl.addWidget(QLabel("Fields"))
        cl.addWidget(self.fields, 1)
        er = QHBoxLayout()
        er.addWidget(self.element, 1)
        er.addWidget(add)
        cl.addLayout(er)
        f2 = QFormLayout()
        f2.addRow("Time", self.time_source)
        w = QHBoxLayout()
        w.addWidget(self.start)
        w.addWidget(QLabel("to"))
        w.addWidget(self.end)
        w.addWidget(QLabel("s"))
        f2.addRow("Window", w)
        cl.addLayout(f2)
        cl.addWidget(self.separate)
        cl.addWidget(self.plot_button)
        cl.addWidget(self.status)

        self.figure = Figure(figsize=(8, 5), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.toolbar)
        rl.addWidget(self.canvas, 1)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(controls)
        split.addWidget(right)
        split.setSizes([300, 900])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._draw_empty("Choose a topic and fields, then Plot.")

    # -- data -------------------------------------------------------------------------------
    def set_topics(self, topics: list[tuple[str, str, bool]]) -> None:
        """(topic, type, decodable) tuples. Undecodable topics are listed but disabled."""
        keep = self.topic.currentData()
        self.topic.blockSignals(True)
        self.topic.clear()
        for name, msgtype, ok in topics:
            self.topic.addItem(name, name)
            idx = self.topic.count() - 1
            self.topic.setItemData(idx, msgtype, Qt.ItemDataRole.ToolTipRole)
            if not ok:
                self.topic.model().item(idx).setEnabled(False)
        self.topic.blockSignals(False)
        i = self.topic.findData(keep) if keep else -1
        self.topic.setCurrentIndex(i if i >= 0 else -1)
        if i < 0:
            self.fields.clear()

    def select_topic(self, topic: str) -> None:
        i = self.topic.findData(topic)
        if i >= 0 and i != self.topic.currentIndex():
            self.topic.setCurrentIndex(i)

    def clear(self) -> None:
        self.set_topics([])
        self._draw_empty("Choose a topic and fields, then Plot.")
        self.status.setText("")

    def show_series(self, s: Series) -> None:
        self.figure.clear()
        t0 = s.bag_start_ns or (int(s.t_ns[0]) if s.t_ns.size else 0)
        t = (s.t_ns - t0) / 1e9
        names = list(s.values)
        if self.separate.isChecked() and len(names) > 1:
            axes = self.figure.subplots(len(names), 1, sharex=True)
        else:
            axes = [self.figure.subplots()] * len(names)
        for ax, name in zip(axes, names, strict=True):
            v = s.values[name]
            ax.plot(t, v, lw=0.9, marker="." if t.size < 300 else None, ms=3, label=name)
            ax.grid(alpha=0.3)
            if self.separate.isChecked():
                ax.set_ylabel(name, fontsize=8)
        axes[0].set_title(f"{s.topic}", fontsize=10)
        if not self.separate.isChecked() or len(names) == 1:
            axes[0].legend(fontsize=8, loc="best")
        axes[-1].set_xlabel(f"{s.time_source.replace('_', ' ')} since bag start [s]")
        self.canvas.draw_idle()
        shown = s.t_ns.size
        msg = f"{s.total_messages:,} messages read; {shown:,} points shown"
        if shown < s.total_messages and not s.skipped_messages:
            msg += " (evenly downsampled)"
        if s.skipped_messages:
            msg += "; skipped: " + ", ".join(f"{k} {v:,}" for k, v in s.skipped_messages.items())
        bad = {k: int((~np.isfinite(v)).sum()) for k, v in s.values.items()
               if not np.isfinite(v).all()}
        if bad:
            msg += ("; not drawn (NaN, inf or missing index): "
                    + ", ".join(f"{k} {n:,}" for k, n in bad.items()))
            if shown < s.total_messages:
                msg += " of the shown points"
        self.status.setText(msg)

    def show_error(self, text: str) -> None:
        self.status.setText(f"<span style='color:#b3261e'>{text}</span>")

    # -- internals --------------------------------------------------------------------------
    def _draw_empty(self, text: str) -> None:
        self.figure.clear()
        ax = self.figure.subplots()
        ax.text(0.5, 0.5, text, ha="center", va="center", color="#5d6872")
        ax.set_axis_off()
        self.canvas.draw_idle()

    def _topic_changed(self) -> None:
        self.fields.clear()
        topic = self.topic.currentData()
        if not topic:
            return
        try:
            infos = self.fields_provider(topic)
        except BagIntelError as exc:
            self.show_error(exc.message)
            return
        for f in infos:
            if f.numeric:
                item = QListWidgetItem(f"{f.path}   [{f.ros_type or f.kind}]")
                item.setData(FIELD_ROLE, f.path)
                self.fields.addItem(item)
        arrays = [f.path for f in infos if f.array]
        hint = f"Arrays (plot an element with Add): {', '.join(arrays[:6])}" if arrays else ""
        self.status.setText(hint if self.fields.count() else
                            "No numeric scalar fields. " + hint)

    def _add_element(self) -> None:
        text = self.element.text().strip()
        if not text:
            return
        item = QListWidgetItem(text)
        item.setData(FIELD_ROLE, text)
        self.fields.addItem(item)
        item.setSelected(True)
        self.element.clear()

    def _request(self) -> None:
        topic = self.topic.currentData()
        fields = [i.data(FIELD_ROLE) for i in self.fields.selectedItems()]
        if not topic or not fields:
            self.show_error("Choose a topic and at least one field.")
            return
        self.plot_requested.emit(topic, fields, self.time_source.currentData(),
                                 self.start.text().strip(), self.end.text().strip())
