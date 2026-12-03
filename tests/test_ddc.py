import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from samsung_monitor import Vcp, _xor


class DdcHelpersTests(unittest.TestCase):
    def test_get_vcp_checksum(self):
        # Captured Get VCP 0x10 request: 51 82 01 10 AC
        self.assertEqual(_xor([0x6E, 0x51, 0x82, 0x01, 0x10]), 0xAC)

    def test_disabled_marker(self):
        self.assertTrue(Vcp(0x10, "C", 0xFD, 50).unavailable)
        self.assertFalse(Vcp(0x10, "C", 50, 50).unavailable)
        self.assertTrue(Vcp(0x10, "ERR", 0, 0).unavailable)


if __name__ == "__main__":
    unittest.main()
