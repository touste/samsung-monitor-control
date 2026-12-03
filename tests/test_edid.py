import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from samsung_monitor import _decode_mfg, edid_info


def make_edid() -> bytes:
    edid = bytearray(128)
    edid[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    edid[8:10] = b"\x4c\x2d"  # SAM
    edid[0x5A : 0x5A + 18] = b"\x00\x00\x00\xfc\x00Odyssey G73SH\n"
    edid[0x6C : 0x6C + 18] = b"\x00\x00\x00\xff\x00HNTL900509\n  "
    return bytes(edid)


class EdidTests(unittest.TestCase):
    def test_manufacturer_decode(self):
        self.assertEqual(_decode_mfg(b"\x4c\x2d"), "SAM")

    def test_model_and_serial(self):
        info = edid_info(16, make_edid())
        self.assertEqual(info.mfg, "SAM")
        self.assertEqual(info.model, "Odyssey G73SH")
        self.assertEqual(info.serial, "HNTL900509")
        self.assertEqual(info.bus, 16)


if __name__ == "__main__":
    unittest.main()
