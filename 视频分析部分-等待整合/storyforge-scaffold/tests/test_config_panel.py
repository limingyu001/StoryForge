import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

from tests.test_core import ROOT


class _Ids(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id" and value:
                self.ids.add(value)


class ConfigPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "config_panel.html").read_text(encoding="utf-8")
        cls.config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))

    def test_every_config_key_is_represented(self):
        for section, values in self.config.items():
            if isinstance(values, dict):
                for key in values:
                    self.assertIn(f'F("{key}"', self.html, f"missing field {section}.{key}")
            else:
                self.assertIn(f'F("{section}"', self.html, f"missing root field {section}")

    def test_panel_is_single_file_and_uses_file_system_access(self):
        self.assertIn("showOpenFilePicker", self.html)
        self.assertIn("createWritable", self.html)
        self.assertIn("showSaveFilePicker", self.html)
        self.assertNotIn("<script src=", self.html)
        self.assertNotIn("fetch(", self.html)
        self.assertIn('type="password"', self.html)

    def test_panel_has_both_files_and_new_speed_controls(self):
        for token in (
            "config.json", "api_keys.json", "saveConfig", "saveKeys",
            "max_change_frames_per_segment", "describe_batch_size",
            "describe_layout", "enable_near_duplicate_filter",
            "near_duplicate_max_diff", "enable_model_frame_compression",
            "model_frame_max_width", "model_frame_jpeg_quality",
        ):
            self.assertIn(token, self.html)

    def test_javascript_id_references_exist(self):
        parser = _Ids()
        parser.feed(self.html)
        referenced = set(re.findall(r'byId\("([^"]+)"\)', self.html))
        referenced |= set(re.findall(r'data-toggle="([^"]+)"', self.html))
        self.assertTrue(referenced)
        self.assertEqual(referenced - parser.ids, set())


if __name__ == "__main__":
    unittest.main()