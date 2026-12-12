"""Synchronization workspace: align topics against a reference and show offsets."""

from __future__ import annotations

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bagintel.core.models import Severity
from bagintel.gui.models import SEVERITY_COLORS

TOPIC_ROLE = Qt.ItemDataRole.UserRole + 40


def _ms(ns: float | None, signed: bool = False) -> str:
    if ns is None:
        return "-"
    return f"{ns / 1e6:+.3f}" if signed else f"{ns / 1e6:.3f}"


class SyncPanel(QWidget):
    sync_requested = Signal(str, list, str, float, bool, bool)
    # reference, targets, source, tolerance ms, one-to-one, allow mixed

    def __init__(self) -> None:
        super().__init__()
        self.reference = QComboBox()
        self.reference.setMinimumContentsLength(24)
        self.targets = QListWidget()
        self.source = QComboBox()
        for label, v in (("Header time", "header"), ("Log time", "log"),
                         ("Auto (header if present)", "auto")):
            self.source.addItem(label, v)
        self.tolerance = QDoubleSpinBox(minimum=0.001, maximum=60000, value=20, decimals=3,
                                        suffix=" ms")
        self.one_to_one = QCheckBox("One-to-one matching")
        self.one_to_one.setToolTip("Each target message is matched at most once "
                                   "(default: nearest neighbour)")
        self.allow_mixed = QCheckBox("Allow mixing header and log time")
        self.run = QPushButton("Align")
        self.run.clicked.connect(self._request)
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Reference", self.reference)
        form.addRow("Time", self.source)
        form.addRow("Tolerance", self.tolerance)
        controls = QWidget()
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(form)
        cl.addWidget(QLabel("Targets"))
        cl.addWidget(self.targets, 1)
        cl.addWidget(self.one_to_one)
        cl.addWidget(self.allow_mixed)
        cl.addWidget(self.run)
        cl.addWidget(self.status)

        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setHeaderLabels(["Target", "Time", "Matched", "Ratio", "Median |off| ms",
                                    "P95 |off| ms", "Max |off| ms", "Mean signed ms"])
        self.table.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.currentItemChanged.connect(self._pair_changed)
        self.issues = QLabel()
        self.issues.setWordWrap(True)
        self.issues.setTextFormat(Qt.TextFormat.RichText)
        self.figure = Figure(figsize=(7, 3), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        right = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addWidget(self.table, 1)
        tl.addWidget(self.issues)
        right.addWidget(top)
        right.addWidget(self.canvas)
        right.setSizes([300, 320])
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(controls)
        split.addWidget(right)
        split.setSizes([300, 900])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._report = None
        self._draw_hist(None)

    def set_topics(self, topics: list[str]) -> None:
        keep = self.reference.currentData()
        self.reference.clear()
        self.targets.clear()
        for t in topics:
            self.reference.addItem(t, t)
            item = QListWidgetItem(t)
            item.setData(TOPIC_ROLE, t)
            item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.targets.addItem(item)
        i = self.reference.findData(keep) if keep else -1
        self.reference.setCurrentIndex(max(i, 0) if topics else -1)

    def clear(self) -> None:
        self.set_topics([])
        self.table.clear()
        self.issues.setText("")
        self.status.setText("")
        self._report = None
        self._draw_hist(None)

    def show_report(self, rep) -> None:
        self._report = rep
        self.table.clear()
        for p in rep.pairs:
            src = p.reference_source.split("_")[0]
            if p.target_source != p.reference_source:
                src += f"/{p.target_source.split('_')[0]}"
            o = p.offsets
            item = QTreeWidgetItem([
                p.target, src, f"{p.matched:,} / {p.reference_count:,}",
                "-" if p.match_ratio is None else f"{p.match_ratio:.1%}",
                _ms(o.abs_median_ns), _ms(o.abs_p95_ns), _ms(o.abs_max_ns),
                _ms(o.signed_mean_ns, signed=True)])
            item.setData(0, TOPIC_ROLE, p.target)
            if p.match_ratio is not None and p.match_ratio < 0.9:
                item.setForeground(3, QBrush(SEVERITY_COLORS[Severity.WARNING]))
            self.table.addTopLevelItem(item)
        if self.table.topLevelItemCount():
            self.table.setCurrentItem(self.table.topLevelItem(0))
        else:
            self._draw_hist(None)
        self.issues.setText("<br>".join(
            f"<span style='color:{SEVERITY_COLORS[i.severity].name()}'>{i.severity.value}"
            f"</span> <code>{i.code}</code> {i.topic or ''}: {i.message}" for i in rep.issues))
        self.status.setText(f"Reference {rep.config.get('reference')}: "
                            f"{rep.messages_scanned:,} messages scanned in "
                            f"{rep.elapsed_s:.1f} s.")

    def show_error(self, text: str) -> None:
        self.status.setText(f"<span style='color:#b3261e'>{text}</span>")

    def _pair_changed(self, current, _prev) -> None:
        if current is None or self._report is None:
            return
        topic = current.data(0, TOPIC_ROLE)
        self._draw_hist(next((p for p in self._report.pairs if p.target == topic), None))

    def _draw_hist(self, pair) -> None:
        self.figure.clear()
        ax = self.figure.subplots()
        if pair is None or not pair.histogram.counts or not sum(pair.histogram.counts):
            ax.text(0.5, 0.5, "Choose a reference and targets, then Align." if pair is None
                    else "No matched pairs.", ha="center", va="center", color="#5d6872")
            ax.set_axis_off()
        else:
            edges = np.asarray(pair.histogram.bin_edges_ns, dtype=float) / 1e6
            ax.bar(edges[:-1], pair.histogram.counts, width=np.diff(edges), align="edge",
                   color="#1f6fb2", edgecolor="white", linewidth=0.3)
            ax.axvline(0, color="#5d6872", lw=0.8)
            ax.set_xlabel(f"offset {pair.target} - {pair.reference} [ms]")
            ax.set_ylabel("matched pairs")
            ax.grid(alpha=0.3)
        self.canvas.draw_idle()

    def _request(self) -> None:
        ref = self.reference.currentData()
        targets = [self.targets.item(i).data(TOPIC_ROLE) for i in range(self.targets.count())
                   if self.targets.item(i).checkState() == Qt.CheckState.Checked]
        targets = [t for t in targets if t != ref]
        if not ref or not targets:
            self.show_error("Choose a reference and at least one other target.")
            return
        self.sync_requested.emit(ref, targets, self.source.currentData(),
                                 self.tolerance.value(), self.one_to_one.isChecked(),
                                 self.allow_mixed.isChecked())
