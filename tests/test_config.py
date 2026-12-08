import json
import tempfile
import unittest
from pathlib import Path

from app.models.app_config import AppConfig, ConfigStore, DetectionPattern


class ConfigTests(unittest.TestCase):
    def test_missing_config_uses_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = ConfigStore(Path(temp) / "missing.json").load()
            self.assertIsInstance(cfg, AppConfig)
            self.assertEqual(cfg.analysis_interval_ms, 250)

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            cfg = AppConfig()
            cfg.monitor_index = 2
            cfg.disconnection_patterns = [DetectionPattern("Lost", is_regex=False)]
            ConfigStore(path).save(cfg)
            loaded = ConfigStore(path).load()
            self.assertEqual(loaded.monitor_index, 2)
            self.assertEqual(loaded.disconnection_patterns[0].text, "Lost")

    def test_invalid_config_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            path.write_text("{not json", encoding="utf-8")
            cfg = ConfigStore(path).load()
            self.assertGreaterEqual(len(cfg.disconnection_patterns), 1)

    def test_string_pattern_config_is_supported(self):
        cfg = AppConfig.from_dict({"disconnection_patterns": ["Reconnecting"]})
        self.assertEqual(cfg.disconnection_patterns[0].text, "Reconnecting")


if __name__ == "__main__":
    unittest.main()

