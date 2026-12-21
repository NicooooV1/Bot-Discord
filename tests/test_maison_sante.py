"""Tests du cog `maison_sante` — lecture de maison-status, seuil d'alerte, une alerte par panne, rétablissement."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import maison_sante as m  # noqa: E402

OK = [{"id": "routeur", "ok": True, "titre": "Routeur CT140", "detail": "en marche"},
      {"id": "box_dhcp", "ok": True, "titre": "DHCP de la box", "detail": "coupé"}]
KO = [dict(OK[0], ok=False, detail="CT140 arrêté"), OK[1]]


class T(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(m.parse(json.dumps(OK)), OK)
        for raw in ("", "pas json", "{}", '[{"id": "x"}]', '[{"ok": true}]', None):
            self.assertIsNone(m.parse(raw), raw)

    def test_seuil_puis_une_seule_alerte(self):
        a, r, c, al = m.evaluer(KO, {}, [])
        self.assertEqual((a, r, c, al), ([], [], {"routeur": 1}, []))  # 1er raté : rien
        a, r, c, al = m.evaluer(KO, c, al)
        self.assertEqual([x["id"] for x in a], ["routeur"])
        self.assertEqual(al, ["routeur"])
        a, r, c, al = m.evaluer(KO, c, al)  # panne qui dure : pas de 2e alerte
        self.assertEqual(a, [])

    def test_rate_isole_oublie(self):
        _, _, c, al = m.evaluer(KO, {}, [])
        a, r, c, al = m.evaluer(OK, c, al)
        self.assertEqual((a, r, c, al), ([], [], {}, []))  # jamais signalé → pas de « rétabli »

    def test_retabli(self):
        _, _, c, al = m.evaluer(KO, {"routeur": 5}, ["routeur"])
        a, r, c, al = m.evaluer(OK, c, al)
        self.assertEqual([x["id"] for x in r], ["routeur"])
        self.assertEqual((c, al), ({}, []))

    def test_embeds(self):
        self.assertIn("Procédure", m.embed_panne(KO[0]).fields[0].value)
        self.assertEqual(m.embed_panne(dict(KO[1], ok=False)).fields, [])
        self.assertIn("rétabli", m.embed_retabli(OK[0]).title)
        from datetime import datetime, timezone
        d = m.embed_retabli(OK[0], datetime(2026, 12, 21, 20, 25, tzinfo=timezone.utc), datetime(2026, 12, 21, 20, 33, tzinfo=timezone.utc)).description
        self.assertIn("<t:1797884700:t> à <t:1797885180:t>", d)
        self.assertTrue(d.startswith("en marche"))


if __name__ == "__main__":
    unittest.main()
