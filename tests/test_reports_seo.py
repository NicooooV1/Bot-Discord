"""Section « Clics depuis Google » du rapport quotidien (27/12)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs.reports import _seo_lines  # noqa: E402

ETAT = {"jour": "2026-12-28", "hier": [1, 9], "j7": [3, 20], "j28": [4, 31],
        "sites": {"jeux.nicov1.fr": {"nom": "Casino", "j28": [4, 31], "indexees": 2, "pages": 9}}}


class TestSeo(unittest.TestCase):
    def test_a_jour(self):
        out = _seo_lines(json.dumps(ETAT), "2026-12-28")
        self.assertIn("**1** clic / 9 affichages", out)
        self.assertIn("Casino (28 j) : **4** clics / 31 affichages · 2/9 pages", out)
        self.assertNotIn("⚠️", out)

    def test_perime_ou_absent(self):
        self.assertIn("dernière lecture réussie : 2026-12-28", _seo_lines(json.dumps(ETAT), "2026-12-30"))
        for raw in ("", "{}", "pas du json"):
            self.assertIn("indisponible", _seo_lines(raw, "2026-12-28"))


if __name__ == "__main__":
    unittest.main()
