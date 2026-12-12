"""Main window flows, driven off-screen against the generated fixture bags."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from bagintel.core.cancel import check_cancelled


@pytest.fixture
def open_bag(idle):
    def run(w, path: Path) -> None:
        w.library.add(path, select=True)
        w.open_bag(path.resolve())
        idle(w)
    return run


def test_open_bag_shows_summary_topics_and_rates(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "jazzy_mcap")
    s = window.state
    assert s is not None and s.rates is not None and s.analysis is None
    assert window.topics.model.rowCount() == 2
    assert "jazzy_mcap" in window.overview.text.toPlainText()
    assert window.act_analyze.isEnabled() and not window.act_cancel.isEnabled()
    window.analyze()
    idle(window)
    assert window.state.analysis is not None
    window.topics.select_topic("/odom")
    assert "Odometry" in window.topics.details.toPlainText()
    assert "Not analysed" not in window.topics.details.toPlainText()


def test_topic_search_matches_every_word(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "sensors_mcap")
    total = window.topics.proxy.rowCount()
    window.topics.search.setText("/scan")
    assert window.topics.proxy.rowCount() == 1
    window.topics.search.setText("sensor_msgs embedded")
    assert 1 <= window.topics.proxy.rowCount() < total
    window.topics.search.setText("no-such-topic")
    assert window.topics.proxy.rowCount() == 0
    assert window.topics.count_label.text() == f"0 of {total} topics"


def test_sorting_is_numeric(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "jazzy_mcap")
    window.topics.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    first = window.topics.proxy.index(0, 0).data()
    assert first == "/imu"  # 200 messages before 20


def test_preview_and_plot(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "sensors_mcap")
    window.topics.select_topic("/scan")
    window.topics.preview_count.setValue(3)
    window.topics.preview_button.click()
    idle(window)
    assert window.topics.preview_tree.topLevelItemCount() == 3
    assert "3 message(s)" in window.topics.preview_info.text()

    plot = window.plot
    assert plot.topic.currentData() == "/scan"  # follows the selected topic
    fields = [plot.fields.item(i).text() for i in range(plot.fields.count())]
    assert any(f.startswith("range_max") for f in fields)
    assert not any(f.startswith("ranges ") for f in fields)  # arrays need an index
    plot.element.setText("ranges[0]")
    plot._add_element()
    plot.plot_button.click()
    idle(window)
    assert "messages read" in plot.status.text()
    assert plot.figure.axes and plot.figure.axes[0].lines


def test_plot_error_is_shown_inline(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "sensors_mcap")
    window.plot.select_topic("/scan")
    window.plot.element.setText("ranges")
    window.plot._add_element()
    window.plot.plot_button.click()
    idle(window)
    assert "Not a single number" in window.plot.status.text()
    assert window.errors == []


def test_sync_panel(window, idle, open_bag, fx: Path) -> None:
    open_bag(window, fx / "sync_mcap")
    sp = window.sync
    ref = sp.reference.itemText(0)
    sp.reference.setCurrentIndex(0)
    for i in range(sp.targets.count()):
        if sp.targets.item(i).text() != ref:
            sp.targets.item(i).setCheckState(Qt.CheckState.Checked)
    sp.allow_mixed.setChecked(True)
    sp.source.setCurrentIndex(sp.source.findData("log"))
    sp.run.click()
    idle(window)
    assert sp.table.topLevelItemCount() == sp.targets.count() - 1
    assert "messages scanned" in sp.status.text()


def test_unreadable_input_shows_error_and_disables_actions(window, idle, open_bag, fx: Path,
                                                            tmp_path: Path) -> None:
    bad = tmp_path / "not_a_bag.mcap"
    bad.write_bytes(b"this is not an mcap file")
    open_bag(window, bad)
    assert window.state is None
    assert "Cannot open" in window.overview.text.toPlainText()
    assert not window.act_export.isEnabled() and not window.act_analyze.isEnabled()
    open_bag(window, fx / "jazzy_mcap")  # the window recovers
    assert window.state is not None


def test_switching_bags_while_busy_keeps_only_the_new_bag(window, idle, open_bag, fx: Path) -> None:
    window.open_bag((fx / "sensors_mcap").resolve())
    window.open_bag((fx / "jazzy_mcap").resolve())  # while the first still runs
    idle(window)
    assert window.state.path.name == "jazzy_mcap"
    assert {t.topic for t in window.state.rates.topics} == {"/imu", "/odom"}


def test_task_runner_cancel_and_errors(window, idle, open_bag) -> None:
    started = threading.Event()
    results: dict[str, object] = {}

    def long_task(r):
        started.set()
        while True:
            check_cancelled()
            threading.Event().wait(0.01)

    window.runner.start("long", long_task, lambda x: results.setdefault("ok", x),
                        lambda m, h: results.setdefault("err", m),
                        lambda: results.setdefault("cancelled", True))
    assert started.wait(5)
    assert window.act_cancel.isEnabled()
    window.cancel_button.click()
    idle(window)
    assert results == {"cancelled": True}

    def broken(r):
        raise ValueError("boom")

    window.runner.start("broken", broken, lambda x: None,
                        lambda m, h: results.setdefault("err", m))
    idle(window)
    assert "Internal error: ValueError: boom" in results["err"]


def test_export_and_report_dialogs(window, idle, open_bag, fx: Path, tmp_path: Path, monkeypatch) -> None:
    from bagintel.gui import dialogs

    open_bag(window, fx / "jazzy_mcap")
    out = tmp_path / "exp"

    def export_exec(self):
        self.out_dir.setText(str(out))
        self.format.setCurrentIndex(self.format.findData("csv"))
        self._check_all(True)
        self._accept()
        return True

    monkeypatch.setattr(dialogs.ExportDialog, "exec", export_exec)
    window.export()
    idle(window)
    assert window.errors == []
    assert sorted(p.name for p in out.iterdir()) == [
        "imu.csv", "imu.csv.meta.json", "odom.csv", "odom.csv.meta.json"]
    assert "odom.csv: 20 rows" in window.done[-1][1]

    rep = tmp_path / "rep"

    def report_exec(self):
        self.out_dir.setText(str(rep))
        self.sync_ref.setCurrentIndex(self.sync_ref.findData("/odom"))
        for i in range(self.sync_targets.count()):
            if self.sync_targets.item(i).data(dialogs.TOPIC_ROLE) == "/imu":
                self.sync_targets.item(i).setCheckState(Qt.CheckState.Checked)
        self._accept()
        return True

    monkeypatch.setattr(dialogs.ReportDialog, "exec", report_exec)
    window.report()
    idle(window)
    assert window.errors == []
    assert {"report.html", "report.md", "report.json"} <= {p.name for p in rep.iterdir()}
    assert "Synchronization" in (rep / "report.md").read_text()

    window.report()  # same folder again without overwrite: refused, nothing changed
    idle(window)
    assert window.errors and "exist" in window.errors[-1][1]


def test_report_dialog_requires_sync_targets(window, idle, open_bag, fx: Path, monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    from bagintel.gui.dialogs import ReportDialog

    open_bag(window, fx / "jazzy_mcap")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    dlg = ReportDialog(window, window.settings, "x", window.state.topic_list())
    dlg.sync_ref.setCurrentIndex(dlg.sync_ref.findData("/odom"))
    dlg._accept()
    assert dlg.options is None and "sync target" in warned[0]


def test_library_persists_and_finds_bags(window, idle, open_bag, fx: Path, qapp) -> None:
    from bagintel.gui.panels import LibraryPanel

    n = window.library.add_folder(fx)
    assert n >= 10
    again = LibraryPanel(window.settings)  # a new window sees the same library
    assert again.paths() == window.library.paths()
    window.library.filter.setText("jazzy")
    visible = [window.library.list.item(i).text() for i in range(window.library.list.count())
               if not window.library.list.item(i).isHidden()]
    assert visible and all("jazzy" in v for v in visible)


@pytest.mark.parametrize("bag", ["foxy_sqlite", "robot_zstd_file_sqlite", "split_sqlite",
                                 "mcap_unknown_encoding.mcap"])
def test_other_inputs_open(window, idle, open_bag, fx: Path, bag: str) -> None:
    open_bag(window, fx / bag)
    assert window.state is not None and window.errors == []
