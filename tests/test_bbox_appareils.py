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
        bloque = {**APP[1], "actif": 1, "autorise": False}
        app = [{**APP[0], "autorise": True}, bloque, bloque]
        self.assertEqual(b.nouveaux(app, []), [bloque])
        self.assertEqual(b.nouveaux(app, [bloque["mac"]]), [])
        self.assertEqual(b.nouveaux([{**bloque, "actif": 0}, {**bloque, "autorise": None}], []), [])

    def test_adresse_privee(self):
        self.assertFalse(b.adresse_privee("dc:9e:8f:15:3c:ec"))
        self.assertTrue(b.adresse_privee("42:44:15:e3:e2:32"))
        self.assertFalse(b.adresse_privee("n'importe quoi"))

    def test_embed(self):
        e = b.embed(APP[1])
        self.assertIn("adresse privée", e.fields[4].value)
        self.assertEqual(e.fields[1].value, "(sans nom)")
        self.assertIn("pas encore identifié", e.title)
        self.assertIn(f"maison-autoriser {APP[1]['mac']} ", e.fields[-1].value)
        self.assertIn("Caméra ANRAN", b.embed({**APP[1], "quoi": "Caméra ANRAN"}).title)

    def test_identifies(self):
        att = {APP[0]["mac"]: {"msg": 1, "t": 100}, APP[1]["mac"]: {"msg": 2, "t": 100}}
        app = [{**APP[0], "quoi": "iPhone"}, {**APP[1], "quoi": ""}]
        self.assertEqual(b.identifies(app, att, 200), ([app[0]], {APP[1]["mac"]: att[APP[1]["mac"]]}))
        self.assertEqual(b.identifies([], att, 100 + b.ATTENTE_S), ([], {}))


if __name__ == "__main__":
    unittest.main()
