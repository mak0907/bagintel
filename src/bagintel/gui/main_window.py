"""Main window: library, overview, topics, plot and sync workspaces, background tasks."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolBar,
)

from bagintel import __version__
from bagintel.core.models import BagSummary, DecodeStatus, SchemaSource
from bagintel.gui.dialogs import ExportDialog, ReportDialog, SettingsDialog
from bagintel.gui.html import summary_html, topic_html
from bagintel.gui.models import sorted_issues
from bagintel.gui.panels import LibraryPanel, OverviewPanel, TopicsPanel
from bagintel.gui.plot_panel import PlotPanel
from bagintel.gui.sync_panel import SyncPanel
from bagintel.gui.tasks import Reporter, TaskRunner
from bagintel.reporting.report_models import merge_issues
from bagintel.services.explore import FieldInfo


@dataclasses.dataclass
class BagState:
    """What is known about the open bag. Results are replaced, never mixed between bags."""

    path: Path
    summary: BagSummary
    rates: Any = None
    analysis: Any = None
    fields: dict[str, list[FieldInfo]] = dataclasses.field(default_factory=dict)

    @property
    def issues(self) -> list:
        groups = [self.summary.issues]
        if self.rates is not None:
            groups.append(self.rates.issues)
        if self.analysis is not None:
            groups.append(self.analysis.issues)
        return sorted_issues(merge_issues(*groups))

    def topic_list(self) -> list[tuple[str, str, bool]]:
        """(name, type, decodable) for every topic."""
        out = []
        for t in self.summary.topics:
            ok = t.schema_source not in (SchemaSource.MISSING, SchemaSource.SCHEMALESS)
            if t.decode_check is not None:
                ok = ok and t.decode_check.status is DecodeStatus.DECODED
            out.append((t.name, t.message_type, ok and bool(t.message_count)))
        return out


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.settings = settings or QSettings("bagintel", "bagintel")
        self.setWindowTitle("Bag Intelligence")
        self.resize(1440, 880)
        self.ros_profile: str | None = self.settings.value("ros_profile", None) or None
        self.msg_defs: str | None = self.settings.value("msg_defs", None) or None
        self.state: BagState | None = None
        self._pending_open: Path | None = None
        self._generation = 0  # bumps on every open; late results of older bags are dropped

        self.runner = TaskRunner(self)
        self.library = LibraryPanel(self.settings)
        self.overview = OverviewPanel()
        self.topics = TopicsPanel()
        self.plot = PlotPanel(self._fields_for)
        self.sync = SyncPanel()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.overview, "Overview")
        self.tabs.addTab(self.topics, "Topics")
        self.tabs.addTab(self.plot, "Plot")
        self.tabs.addTab(self.sync, "Sync")
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.library)
        split.addWidget(self.tabs)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 1180])
        self.setCentralWidget(split)

        self._build_actions()
        self._build_status_bar()
        self.library.bag_selected.connect(self.open_bag)
        self.topics.topic_selected.connect(self._topic_selected)
        self.topics.preview_requested.connect(self._preview)
        self.plot.plot_requested.connect(self._plot)
        self.sync.sync_requested.connect(self._sync)
        self.runner.busy_changed.connect(self._busy_changed)
        self.runner.progress.connect(self._progress)
        self.runner.stage.connect(self.stage_label.setText)
        self._update_actions()
        self.overview.text.setHtml(
            "<h2>Bag Intelligence</h2><p>Open a ROS 2 bag (a folder with "
            "<code>metadata.yaml</code>, or a single <code>.mcap</code> / <code>.db3</code> "
            "file) with <b>Open bag</b>, or add a folder of bags to the library.</p>"
            "<p>Bags are only read, never changed.</p>")
        geom = self.settings.value("geometry")
        if geom is not None:
            self.restoreGeometry(geom)

    # -- construction ----------------------------------------------------------------------
    def _action(self, text: str, slot, shortcut=None, tip: str = "") -> QAction:
        a = QAction(text, self)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.setStatusTip(tip)
        a.setToolTip(tip or text)
        return a

    def _build_actions(self) -> None:
        self.act_open_dir = self._action("Open bag…", self.library.add_bag_dialog,
                                         QKeySequence.StandardKey.Open,
                                         "Open a bag directory (with metadata.yaml)")
        self.act_open_file = self._action("Open bag file…", self.library.add_file_dialog,
                                          "Ctrl+Shift+O", "Open a single .mcap or .db3 file")
        self.act_add_folder = self._action("Add folder to library…",
                                           self.library.add_folder_dialog, None,
                                           "Find every bag below a folder")
        self.act_reload = self._action("Reload", self.reload, QKeySequence.StandardKey.Refresh,
                                       "Read the bag again")
        self.act_rates = self._action("Compute rates", self.compute_rates, "Ctrl+R",
                                      "Message rates, gaps and timestamp checks")
        self.act_analyze = self._action("Analyze content", self.analyze, "Ctrl+Shift+A",
                                        "Decode all messages: sensor, TF and quality checks")
        self.act_export = self._action("Export…", self.export, "Ctrl+E",
                                       "Export topics to Parquet or CSV")
        self.act_report = self._action("Report…", self.report, "Ctrl+Shift+R",
                                       "Create an HTML/Markdown/JSON report")
        self.act_settings = self._action("Settings…", self.edit_settings, None,
                                         "Type profile and custom message definitions")
        self.act_cancel = self._action("Cancel", self.runner.cancel, "Esc",
                                       "Stop the running task")
        self.act_quit = self._action("Quit", self.close, QKeySequence.StandardKey.Quit)
        self.act_about = self._action("About", self._about)

        m = self.menuBar()
        f = m.addMenu("&File")
        for a in (self.act_open_dir, self.act_open_file, self.act_add_folder, self.act_reload):
            f.addAction(a)
        f.addSeparator()
        f.addAction(self.act_settings)
        f.addSeparator()
        f.addAction(self.act_quit)
        an = m.addMenu("&Analysis")
        for a in (self.act_rates, self.act_analyze):
            an.addAction(a)
        an.addSeparator()
        an.addAction(self.act_export)
        an.addAction(self.act_report)
        an.addSeparator()
        an.addAction(self.act_cancel)
        m.addMenu("&Help").addAction(self.act_about)

        tb = QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        for a in (self.act_open_dir, self.act_open_file, None, self.act_rates,
                  self.act_analyze, None, self.act_export, self.act_report, None,
                  self.act_settings):
            if a is None:
                tb.addSeparator()
            else:
                tb.addAction(a)
        self.addToolBar(tb)

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.stage_label = QLabel()
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setTextVisible(True)
        self.progress.hide()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.runner.cancel)
        self.cancel_button.hide()
        sb.addPermanentWidget(self.stage_label)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.cancel_button)

    # -- common ----------------------------------------------------------------------------
    @property
    def _common(self) -> dict[str, Any]:
        return {"ros_profile": self.ros_profile, "msg_defs": self.msg_defs}

    def _run(self, name: str, fn, on_success, *, on_error=None) -> bool:
        if self.runner.busy:
            self.statusBar().showMessage(f"Busy with {self.runner.name}; cancel it first.", 4000)
            return False
        gen = self._generation

        def ok(result):
            if gen == self._generation:
                on_success(result)

        def err(message: str, hint: str):
            if gen != self._generation:
                return
            if on_error is not None:
                on_error(message, hint)
            else:
                self._error(name, message, hint)

        def cancelled():
            self.statusBar().showMessage(f"{name.capitalize()} cancelled.", 5000)

        self.stage_label.setText(name.capitalize() + "…")
        return self.runner.start(name, fn, ok, err, cancelled)

    def _error(self, title: str, message: str, hint: str = "") -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, title.capitalize(), message, parent=self)
        if hint:
            box.setInformativeText(hint)
        box.exec()

    def _busy_changed(self, busy: bool) -> None:
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.progress.setRange(0, 0)
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()
            self.stage_label.setText("")
            if self._pending_open is not None:
                path, self._pending_open = self._pending_open, None
                self.open_bag(path)
        self._update_actions()

    def _progress(self, done: int, total: Any) -> None:
        if total:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(1000 * min(done, total) / total))
            self.progress.setFormat(f"{done:,} / {total:,} messages")
        else:
            self.progress.setRange(0, 0)

    def _update_actions(self) -> None:
        has_bag = self.state is not None
        busy = self.runner.busy
        for a in (self.act_rates, self.act_analyze, self.act_export, self.act_report,
                  self.act_reload):
            a.setEnabled(has_bag and not busy)
        self.act_cancel.setEnabled(busy)
        self.topics.preview_button.setEnabled(has_bag and not busy)
        self.plot.plot_button.setEnabled(has_bag and not busy)
        self.sync.run.setEnabled(has_bag and not busy)

    def _refresh(self) -> None:
        s = self.state
        if s is None:
            return
        issues = s.issues
        counts: dict[str, int] = {}
        for i in issues:
            counts[i.severity.value] = counts.get(i.severity.value, 0) + 1
        self.overview.show_summary(summary_html(s.summary, counts), issues)
        self.topics.set_topics(s.summary, s.rates, issues)
        self._topic_selected(self.topics.current_topic())
        steps = []
        steps.append("rates ✓" if s.rates is not None else "rates –")
        steps.append("content ✓" if s.analysis is not None else "content – (Analyze)")
        self.statusBar().showMessage(f"{s.summary.display_name}: " + ", ".join(steps))

    # -- bag lifecycle ---------------------------------------------------------------------
    def open_bag(self, path: Path) -> None:
        if self.runner.busy:
            self._pending_open = Path(path)
            self.runner.cancel()
            return
        self._generation += 1
        common = self._common

        def work(r: Reporter):
            from bagintel.inventory.scanner import inspect_bag

            r.stage(f"Reading {Path(path).name}…")
            return inspect_bag(path, check_decode=True, **common)

        def done(summary: BagSummary) -> None:
            self.state = BagState(Path(path), summary)
            self.library.mark_current(Path(path))
            self.setWindowTitle(f"{summary.display_name} - Bag Intelligence")
            self.plot.clear()
            self.plot.set_topics(self.state.topic_list())
            self.sync.clear()
            self.sync.set_topics([t.name for t in summary.topics if t.message_count])
            self.topics.clear()
            self._refresh()
            self._update_actions()
            if summary.message_count:
                self.compute_rates()

        def failed(message: str, hint: str) -> None:
            self.state = None
            self.library.mark_current(None)
            self.overview.clear()
            self.topics.clear()
            self.plot.clear()
            self.sync.clear()
            self.overview.text.setHtml(f"<h2>Cannot open {Path(path).name}</h2>"
                                       f"<p>{message}</p><p class='muted'>{hint}</p>")
            self.tabs.setCurrentWidget(self.overview)
            self._update_actions()

        self._run("open", work, done, on_error=failed)

    def reload(self) -> None:
        if self.state is not None:
            self.open_bag(self.state.path)

    def compute_rates(self) -> None:
        s = self.state
        if s is None:
            return
        path, common = s.path, self._common

        def work(r: Reporter):
            from bagintel.services.rates import analyze_rates

            r.stage("Computing rates…")
            return analyze_rates(path, progress=r.progress, **common)

        def done(rates) -> None:
            s.rates = rates
            self._refresh()

        self._run("rates", work, done)

    def analyze(self) -> None:
        s = self.state
        if s is None:
            return
        path, common = s.path, self._common

        def work(r: Reporter):
            from bagintel.services.analyze import analyze_bag

            r.stage("Analyzing content…")
            return analyze_bag(path, progress=r.progress, **common)

        def done(analysis) -> None:
            s.analysis = analysis
            self._refresh()

        self._run("analyze", work, done)

    # -- topics ----------------------------------------------------------------------------
    def _topic_selected(self, topic: str | None) -> None:
        s = self.state
        if s is None or not topic:
            return
        self.topics.show_details(topic_html(s.summary, topic, s.rates, s.analysis, s.issues))
        self.plot.select_topic(topic)

    def _preview(self, topic: str, count: int, start: str) -> None:
        s = self.state
        if s is None:
            return
        path, common = s.path, self._common

        def work(r: Reporter):
            from bagintel.services.explore import preview_messages

            r.stage(f"Decoding {topic}…")
            return preview_messages(path, topic, limit=count, start_s=start or None, **common)

        self._run("preview", work, self.topics.show_preview)

    def _fields_for(self, topic: str) -> list[FieldInfo]:
        """Field list for the plot panel (cached; reads one message)."""
        s = self.state
        if s is None:
            return []
        if topic not in s.fields:
            from bagintel.services.explore import list_fields

            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                s.fields[topic] = list_fields(s.path, topic, **self._common)[1]
            finally:
                QApplication.restoreOverrideCursor()
        return s.fields[topic]

    # -- plot and sync ---------------------------------------------------------------------
    def _plot(self, topic: str, fields: list[str], source: str, start: str, end: str) -> None:
        s = self.state
        if s is None:
            return
        path, common = s.path, self._common

        def work(r: Reporter):
            from bagintel.services.explore import extract_series

            r.stage(f"Reading {topic}…")
            return extract_series(path, topic, fields, time_source=source,
                                  start_s=start or None, end_s=end or None,
                                  progress=r.progress, **common)

        self._run("plot", work, self.plot.show_series,
                  on_error=lambda m, h: self.plot.show_error(f"{m} {h}".strip()))

    def _sync(self, ref: str, targets: list[str], source: str, tol: float, one: bool,
              mixed: bool) -> None:
        s = self.state
        if s is None:
            return
        path, common = s.path, self._common

        def work(r: Reporter):
            from bagintel.services.sync import analyze_sync

            r.stage("Aligning timestamps…")
            return analyze_sync(path, reference=ref, targets=targets, timestamp_source=source,
                                tolerance_ms=tol, one_to_one=one, allow_mixed=mixed,
                                progress=r.progress, **common)

        self._run("sync", work, self.sync.show_report,
                  on_error=lambda m, h: self.sync.show_error(f"{m} {h}".strip()))

    # -- export and report -----------------------------------------------------------------
    def export(self) -> None:
        s = self.state
        if s is None:
            return
        dlg = ExportDialog(self, self.settings, s.summary.display_name, s.topic_list(),
                           self.topics.current_topic())
        if not dlg.exec() or dlg.options is None:
            return
        o, path, common = dlg.options, s.path, self._common

        def work(r: Reporter):
            from bagintel.core.optional import require
            from bagintel.services.export import export_topics

            if any(sp.format == "parquet" for sp in o.specs):
                require("pyarrow", "Parquet export", "choose CSV")
            r.stage(f"Exporting {len(o.specs)} topic(s)…")
            return export_topics(path, o.specs, start_s=o.start_s, end_s=o.end_s,
                                 overwrite=o.overwrite, skip_undecodable=o.skip_undecodable,
                                 progress=r.progress, **common)

        def done(results) -> None:
            lines = []
            for res in results:
                line = f"{res.spec.out.name}: {res.rows:,} rows, {len(res.columns)} columns"
                if res.skipped_fields:
                    line += f" ({len(res.skipped_fields)} field(s) not exportable)"
                if res.skipped_messages:
                    line += f", skipped {sum(res.skipped_messages.values()):,} message(s)"
                lines.append(line)
            self._done_dialog("Export finished", "\n".join(lines), o.specs[0].out.parent)

        self._run("export", work, done)

    def report(self) -> None:
        s = self.state
        if s is None:
            return
        dlg = ReportDialog(self, self.settings, s.summary.display_name, s.topic_list())
        if not dlg.exec() or dlg.options is None:
            return
        o, path, common = dlg.options, s.path, self._common

        def work(r: Reporter):
            from bagintel.core.optional import require
            from bagintel.reporting.report_output import write_report
            from bagintel.services.report import build_report

            if o.plots:
                require("matplotlib", "report plots", "untick Plots")
            if "html" in o.formats:
                require("jinja2", "the HTML report", "untick HTML")
            rep = build_report(path, start_s=o.start_s, end_s=o.end_s,
                               sync_reference=o.sync_reference, sync_topics=o.sync_topics,
                               sync_source=o.sync_source,
                               sync_tolerance_ms=o.sync_tolerance_ms,
                               stage=lambda st: r.stage(f"Report: {st}…"),
                               progress=r.progress, **common)
            r.stage("Writing report…")
            return write_report(rep, o.out_dir, formats=o.formats, plots=o.plots,
                                overwrite=o.overwrite)

        def done(written) -> None:
            html = next((p for p in written if p.suffix == ".html"), None)
            self._done_dialog("Report created", "\n".join(str(p) for p in written
                                                           if p.parent == o.out_dir),
                              o.out_dir, html)

        self._run("report", work, done)

    def _done_dialog(self, title: str, text: str, folder: Path, file: Path | None = None) -> None:
        box = QMessageBox(QMessageBox.Icon.Information, title, text, parent=self)
        open_folder = box.addButton("Open folder", QMessageBox.ButtonRole.ActionRole)
        open_file = box.addButton("Open report", QMessageBox.ButtonRole.ActionRole) \
            if file else None
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        elif open_file is not None and box.clickedButton() is open_file:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(file)))

    # -- settings and misc -----------------------------------------------------------------
    def edit_settings(self) -> None:
        dlg = SettingsDialog(self, self.ros_profile, self.msg_defs)
        if not dlg.exec():
            return
        profile, defs = dlg.values()
        if (profile, defs) == (self.ros_profile, self.msg_defs):
            return
        self.ros_profile, self.msg_defs = profile, defs
        self.settings.setValue("ros_profile", profile or "")
        self.settings.setValue("msg_defs", defs or "")
        self.reload()

    def _about(self) -> None:
        QMessageBox.about(self, "About Bag Intelligence",
                          f"<b>Bag Intelligence</b> {__version__}<br>Local analysis of ROS 2 "
                          "bags (MCAP and SQLite) without a ROS installation.<br>Bags are "
                          "only read, never changed.")

    def closeEvent(self, event) -> None:
        self.settings.setValue("geometry", self.saveGeometry())
        self.runner.cancel()
        self.runner.wait(5000)
        super().closeEvent(event)
