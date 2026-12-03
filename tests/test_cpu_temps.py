"""Champ « Processeurs » du salon Matériel : position carte mère / PEM et écart haut − bas."""
import unittest

from bot.cogs.provision_embeds import _cpu_field


class CpuFieldTest(unittest.TestCase):
    def test_places_and_gap(self):
        txt = _cpu_field([(0, 45.0, 44.0), (1, 52.0, 50.0), (2, 56.0, 55.0), (3, 48.0, 47.0)])
        self.assertIn("CPU1 (carte mère · bas) : **45**", txt)
        self.assertIn("CPU3 (module PEM · haut)", txt)
        # bas = (44+50)/2 = 47.0 ; haut = (55+47)/2 = 51.0
        self.assertIn("bas 47.0 · haut 51.0", txt)
        self.assertIn("**+4.0 °C**", txt)

    def test_no_gap_without_history(self):
        txt = _cpu_field([(0, 45.0, None), (1, 52.0, 50.0), (2, 56.0, 55.0), (3, 48.0, 47.0)])
        self.assertIn("moy. 24 h —", txt)
        self.assertNotIn("écart", txt)


if __name__ == "__main__":
    unittest.main()
