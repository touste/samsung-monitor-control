import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from samsung_monitor import DISPLAYHDR_MODE, PICTURE_MODES_AV, PICTURE_MODES_PC


class PictureModeTests(unittest.TestCase):
    def test_pc_modes(self):
        expected = {
            0: "Entertain",
            1: "Graphic",
            2: "Eco",
            3: "Game Standard",
            4: "RPG",
            5: "RTS",
            6: "FPS",
            7: "Sports",
            8: "Original",
            9: "Custom",
        }
        for value, label in expected.items():
            self.assertEqual(PICTURE_MODES_PC[value], label)

    def test_av_modes(self):
        expected = {
            0: "Dynamic",
            1: "Standard",
            2: "Eco",
            3: "Movie",
            4: "Game Standard",
            5: "RPG",
            6: "RTS",
            7: "FPS",
            8: "Sports",
            9: "Original",
            10: "Custom",
        }
        for value, label in expected.items():
            self.assertEqual(PICTURE_MODES_AV[value], label)

    def test_displayhdr_uses_16_bit_code(self):
        # The Odyssey G73SH reports DisplayHDR as 0x0103 (259), not 11.
        self.assertEqual(DISPLAYHDR_MODE, 0x0103)
        self.assertEqual(PICTURE_MODES_PC[DISPLAYHDR_MODE], "DisplayHDR")
        self.assertEqual(PICTURE_MODES_AV[DISPLAYHDR_MODE], "DisplayHDR")
        self.assertNotIn(11, PICTURE_MODES_PC)
        self.assertNotIn(11, PICTURE_MODES_AV)

    def test_pc_and_av_tables_are_not_shifted(self):
        # PC and AV use different values for Game Standard and Custom.
        self.assertEqual(PICTURE_MODES_PC[3], "Game Standard")
        self.assertEqual(PICTURE_MODES_AV[4], "Game Standard")
        self.assertEqual(PICTURE_MODES_PC[9], "Custom")
        self.assertEqual(PICTURE_MODES_AV[10], "Custom")


if __name__ == "__main__":
    unittest.main()
