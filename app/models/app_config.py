from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


APP_NAME = "TeamsFreezeMonitor"


@dataclass
class AppConfig:
    # Window/monitor selection (monitor is fallback when no window selected)
    target_hwnd: int | None = None
    monitor_index: int = 1

    # Capture rate: how often CaptureManager grabs Teams frames.
    capture_fps: int = 30

    # Analysis rate: independent FreezeMonitor timer.
    # Expected detection latency at defaults: ~500-750 ms.
    analysis_interval_ms: int = 250

    # Dual MAD thresholds (hysteresis):
    #   score < freeze_threshold    -> stagnant (ACTIVE -> UNCERTAIN -> FROZEN)
    #   score >= recovery_threshold -> certain motion (FROZEN -> RECOVERING -> ACTIVE)
    #   between                     -> neutral, hold current status
    freeze_threshold: float = 1.0
    recovery_threshold: float = 5.0

    # Ring buffer of recent valid frames.
    buffer_limit: int = 20

    # Overlay
    click_through: bool = True

    # Status indicator (small top-left widget)
    status_indicator_size: int = 18
    status_indicator_margin: int = 18

    def clamp(self) -> None:
        self.monitor_index = max(1, int(self.monitor_index))
        self.capture_fps = min(30, max(1, int(self.capture_fps)))
        self.analysis_interval_ms = min(1000, max(50, int(self.analysis_interval_ms)))
        self.freeze_threshold = min(255.0, max(0.0, float(self.freeze_threshold)))
        self.recovery_threshold = min(255.0, max(0.0, float(self.recovery_threshold)))
        if self.recovery_threshold < self.freeze_threshold:
            self.recovery_threshold = self.freeze_threshold
        self.buffer_limit = min(60, max(4, int(self.buffer_limit)))
        self.status_indicator_size = max(8, int(self.status_indicator_size))
        self.status_indicator_margin = max(0, int(self.status_indicator_margin))

    _FIELDS = (
        "target_hwnd",
        "monitor_index",
        "capture_fps",
        "analysis_interval_ms",
        "freeze_threshold",
        "recovery_threshold",
        "buffer_limit",
        "click_through",
        "status_indicator_size",
        "status_indicator_margin",
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        cfg = cls()
        for field_name in cls._FIELDS:
            if field_name in data:
                setattr(cfg, field_name, data[field_name])
        cfg.clamp()
        return cfg

    def to_dict(self) -> dict[str, Any]:
        self.clamp()
        return asdict(self)


def user_config_dir() -> Path:
    override = os.environ.get("TFM_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / f".{APP_NAME}"


def bundled_default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "settings.json"


class ConfigStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or user_config_dir() / "settings.json"

    def load(self) -> AppConfig:
        for candidate in (self.path, bundled_default_config_path()):
            try:
                if candidate.exists():
                    data = json.loads(candidate.read_text(encoding="utf-8"))
                    return AppConfig.from_dict(data)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
        return AppConfig()

    def save(self, config: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")
