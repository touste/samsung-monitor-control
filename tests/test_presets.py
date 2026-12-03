import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from samsung_monitor import Preset, PresetStore


class PresetStoreTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "presets.json")
            store = PresetStore(path)
            store.put(Preset("Game", {0x10: 40, 0x2D: 3, 0xF2: 1}, "2026-12-03 10:00", 0))
            store.put(Preset("Movie", {0x10: 25, 0x2D: 9}, "2026-12-03 10:01", 1))
            store.save()

            loaded = PresetStore(path)
            self.assertEqual(sorted(loaded.presets), ["Game", "Movie"])
            self.assertEqual(loaded.presets["Game"].values[0x10], 40)
            self.assertEqual(loaded.presets["Movie"].pc_av, 1)
            self.assertEqual(loaded.presets["Movie"].saved_at, "2026-12-03 10:01")

    def test_legacy_format(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "presets.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"Late night": {"0x10": 12, "0x0A": 1}}, handle)
            store = PresetStore(path)
            self.assertEqual(store.presets["Late night"].values, {0x10: 12, 0x0A: 1})
            self.assertEqual(store.presets["Late night"].pc_av, 0)

    def test_rename_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "presets.json")
            store = PresetStore(path)
            store.put(Preset("Desk", {0x10: 50}))
            self.assertTrue(store.rename("Desk", "Office"))
            self.assertNotIn("Desk", store.presets)
            self.assertIn("Office", store.presets)
            self.assertTrue(store.delete("Office"))
            self.assertFalse(store.delete("Office"))

    def test_corrupt_file_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "presets.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            store = PresetStore(path)
            self.assertTrue(store.load_error)
            self.assertEqual(store.presets, {})


if __name__ == "__main__":
    unittest.main()
