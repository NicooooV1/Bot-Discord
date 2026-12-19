"""Tests du cog `bbox_appareils` — fonctions pures : lecture de bbox-status, nouveautés, adresses privées."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import bbox_appareils as b  # noqa: E402

APP = [{"mac": "dc:9e:8f:15:3c:ec", "ip": "192.168.1.173", "nom": "iPhone-de-Nico", "lien": "Wifi MLO", "actif": 1},
       {"mac": "42:44:15:e3:e2:32", "ip": "192.168.1.67", "nom": "", "lien": "Wifi 5", "actif": 0}]


class T(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(b.parse(json.dumps(APP)), APP)
        for raw in ("", "pas json", "{}", '[{"ip": "x"}]', None):
            self.assertIsNone(b.parse(raw), raw)

    def test_nouveaux(self):
        self.assertEqual(b.nouveaux(APP, ["dc:9e:8f:15:3c:ec"]), [APP[1]])
        self.assertEqual(b.nouveaux(APP, [a["mac"] for a in APP]), [])
        self.assertEqual(len(b.nouveaux(APP + APP, [])), 2)

    def test_adresse_privee(self):
        self.assertFalse(b.adresse_privee("dc:9e:8f:15:3c:ec"))
        self.assertTrue(b.adresse_privee("42:44:15:e3:e2:32"))
        self.assertFalse(b.adresse_privee("n'importe quoi"))

    def test_embed(self):
        e = b.embed(APP[1])
        self.assertIn("adresse privée", e.fields[3].value)
        self.assertEqual(e.fields[0].value, "(sans nom)")


if __name__ == "__main__":
    unittest.main()
