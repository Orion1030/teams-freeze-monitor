from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.utils.logging_config import configure_logging
from app.utils.windows import enable_per_monitor_dpi_v2


def main() -> int:
    # Logging first (creates no windows) so the awareness result is recorded;
    # the awareness switch itself must still happen before QApplication.
    configure_logging()
    enable_per_monitor_dpi_v2()
    app = QApplication(sys.argv)
    app.setApplicationName("Teams Freeze Monitor")
    app.setOrganizationName("TeamsFreezeMonitor")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

