"""GUI entry point: ``bagintel gui [BAG]`` or ``bagintel-gui [BAG]``."""

from __future__ import annotations

import sys
from pathlib import Path

from bagintel.core.errors import InvalidInputError
from bagintel.core.optional import require


def check_gui_dependencies() -> None:
    require("PySide6", "The GUI", "use the bagintel command line")
    require("matplotlib", "The GUI plots", "use the bagintel command line")


def run(bag: Path | None = None, argv: list[str] | None = None) -> int:
    """Start the application (blocks until the window is closed)."""
    check_gui_dependencies()
    if bag is not None and not bag.exists():
        raise InvalidInputError(f"Input path {bag} does not exist.")
    import matplotlib

    matplotlib.use("QtAgg")
    from PySide6.QtWidgets import QApplication

    from bagintel import __version__
    from bagintel.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv[:1])
    app.setApplicationName("bagintel")
    app.setOrganizationName("bagintel")
    app.setApplicationVersion(__version__)
    win = MainWindow()
    win.show()
    if bag is not None:
        win.library.add(bag, select=True)
        win.open_bag(bag.resolve())
    return app.exec()


def main() -> None:
    """Console-script entry point (``bagintel-gui``)."""
    import argparse

    parser = argparse.ArgumentParser(prog="bagintel-gui", description="ROS 2 bag GUI")
    parser.add_argument("bag", nargs="?", type=Path, help="bag directory or .mcap/.db3 file")
    args = parser.parse_args()
    try:
        sys.exit(run(args.bag))
    except InvalidInputError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.hint:
            print(f"hint: {exc.hint}", file=sys.stderr)
        sys.exit(exc.exit_code)
