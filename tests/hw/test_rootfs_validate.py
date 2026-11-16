# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline root filesystem plan validator (scripts/pipa_rootfs_validate.py): the profile [root], the IPSW image
evidence, the userdata capacity and the manifest layout are internally consistent. No device, nothing written."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import pipa_rootfs_validate as rv  # noqa: E402


class RootFs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = rv.validate()

    def test_all_checks_hold(self):
        self.assertEqual([c["check"] for c in self.r["checks"] if not c["ok"]], [])

    def test_images_fit_userdata(self):
        self.assertLess(self.r["image_total"], self.r["userdata_capacity"])
        # OS + SystemOS, ~18.8 GiB, well under the 106.6 GiB partition.
        self.assertGreater(self.r["capacity_gib"], self.r["image_gib"])

    def test_root_matches_os_volume(self):
        self.assertEqual(self.r["root_match"], self.r["root"]["os_volume_uuid"])

    def test_storage_root_stays_none(self):
        # This project installs no root; the validator is a paper check only.
        self.assertEqual(self.r["storage_root_mode"], "none")

    def test_alignment_helper(self):
        self.assertEqual(rv.align_up(0x100001, rv.MIB), 0x200000)
        self.assertEqual(rv.align_up(0x100000, rv.MIB), 0x100000)


if __name__ == "__main__":
    unittest.main()
