import json
import tempfile
import unittest
from pathlib import Path

from app.models.app_config import AppConfig, ConfigStore


class ConfigTests(unittest.TestCase):
    def test_missing_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = ConfigStore(Path(temp) / "missing.json").load()
            self.assertIsInstance(cfg, AppConfig)
            self.assertEqual(cfg.analysis_interval_ms, 250)
            self.assertEqual(cfg.capture_fps, 30)
            self.assertEqual(cfg.freeze_threshold, 1.0)
            self.assertEqual(cfg.recovery_threshold, 5.0)
            self.assertEqual(cfg.buffer_limit, 20)

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            cfg = AppConfig()
            cfg.monitor_index = 2
            cfg.freeze_threshold = 0.5
            cfg.recovery_threshold = 3.5
            cfg.buffer_limit = 12
            ConfigStore(path).save(cfg)
            loaded = ConfigStore(path).load()
            self.assertEqual(loaded.monitor_index, 2)
            self.assertEqual(loaded.freeze_threshold, 0.5)
            self.assertEqual(loaded.recovery_threshold, 3.5)
            self.assertEqual(loaded.buffer_limit, 12)

    def test_invalid_config_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            path.write_text("{not json", encoding="utf-8")
            cfg = ConfigStore(path).load()
            self.assertEqual(cfg.analysis_interval_ms, 250)
            self.assertEqual(cfg.freeze_threshold, 1.0)
            self.assertEqual(cfg.recovery_threshold, 5.0)

    def test_legacy_keys_ignored_and_values_clamped(self):
        cfg = AppConfig.from_dict({
            "capture_fps": 500,
            "buffer_limit": 1,
            "mad_threshold": 0.01,     # legacy single threshold, ignored
            "freeze_threshold": 2.0,
            "recovery_threshold": 1.0,  # below freeze -> clamped up to freeze
            "ocr_enabled": True,       # legacy key, ignored
        })
        self.assertEqual(cfg.capture_fps, 30)
        self.assertEqual(cfg.buffer_limit, 4)
        self.assertEqual(cfg.freeze_threshold, 2.0)
        self.assertEqual(cfg.recovery_threshold, 2.0)

    def test_bundled_settings_file_is_valid(self):
        from app.models.app_config import bundled_default_config_path
        data = json.loads(bundled_default_config_path().read_text(encoding="utf-8"))
        cfg = AppConfig.from_dict(data)
        self.assertEqual(cfg.freeze_threshold, 1.0)
        self.assertEqual(cfg.recovery_threshold, 5.0)


if __name__ == "__main__":
    unittest.main()
