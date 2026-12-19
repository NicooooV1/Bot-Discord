"""Tests de transfert_serveur (#reseau, Nico 19/12/2026) : ports physiques seuls, sans sous-interfaces VLAN."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import provision_embeds as pe  # noqa: E402

RAW = """372316.55 8000000.00
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 999 1 0 0 0 0 0 0 999 1 0 0 0 0 0 0
  eno1: 1000 10 0 0 0 0 0 0 2000 20 0 0 0 0 0 0
enp68s0f0: 5000 50 0 0 0 0 0 0 7000 70 0 0 0 0 0 0
enp68s0f1.20: 99999 1 0 0 0 0 0 0 99999 1 0 0 0 0 0 0
 vmbr0: 88888 1 0 0 0 0 0 0 88888 1 0 0 0 0 0 0"""


class T(unittest.TestCase):
    def test_ports_physiques_seuls(self):
        up, ifs = pe.transfert_serveur(RAW)
        self.assertEqual(up, 372316.55)
        self.assertEqual(ifs, {"eno1": (1000, 2000), "enp68s0f0": (5000, 7000)})

    def test_illisible(self):
        for raw in ("", None, "pas un nombre", "1.0 2.0\\n lo: 1 2 3"):
            self.assertIsNone(pe.transfert_serveur(raw))


if __name__ == "__main__":
    unittest.main()
