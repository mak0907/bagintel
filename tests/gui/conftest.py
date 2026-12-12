"""GUI test setup: off-screen Qt, caches and settings in the test temp dir."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="GUI tests need the gui extra")


@pytest.fixture(scope="session")
def qapp(tmp_path_factory: pytest.TempPathFactory):
    home = tmp_path_factory.mktemp("qt_home")
    for var, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
                     ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "runtime"),
                     ("MPLCONFIGDIR", "mpl")):
        (home / sub).mkdir(mode=0o700)
        os.environ[var] = str(home / sub)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window(qapp, tmp_path: Path, monkeypatch):
    from PySide6.QtCore import QSettings

    from bagintel.gui.main_window import MainWindow

    errors: list[tuple[str, str, str]] = []
    done: list[tuple[str, str]] = []
    monkeypatch.setattr(MainWindow, "_error",
                        lambda self, t, m, h="": errors.append((t, m, h)))
    monkeypatch.setattr(MainWindow, "_done_dialog",
                        lambda self, title, text, folder, file=None: done.append((title, text)))
    w = MainWindow(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    w.errors, w.done = errors, done
    w.show()
    yield w
    w.close()
    w.deleteLater()
    qapp.processEvents()


@pytest.fixture
def idle():
    """``idle(window)``: wait until the window has no running or pending task."""
    return _wait_idle


def _wait_idle(w, timeout: float = 60.0) -> None:
    """Process events until no task runs and no bag open is pending."""
    from PySide6.QtWidgets import QApplication

    end = time.monotonic() + timeout
    calm = 0
    while time.monotonic() < end:
        QApplication.processEvents()
        if not w.runner.busy and w._pending_open is None:
            calm += 1
            if calm > 5:
                return
        else:
            calm = 0
        time.sleep(0.005)
    raise AssertionError(f"GUI still busy with {w.runner.name!r} after {timeout} s")
