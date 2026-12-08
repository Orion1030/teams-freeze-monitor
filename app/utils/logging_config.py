from __future__ import annotations

import logging
import os
from pathlib import Path

from app.models.app_config import APP_NAME


def user_log_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME / "logs"
    return Path.home() / f".{APP_NAME}" / "logs"


def configure_logging(log_dir: Path | None = None) -> Path:
    target_dir = log_dir or user_log_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / "teams_freeze_monitor.log"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers.clear()

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    return log_path

