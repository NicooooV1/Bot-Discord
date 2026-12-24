"""Tests du cog `bbox_appareils` — fonctions pures : lecture de bbox-status, nouveautés, adresses privées."""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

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
        self.assertEqual(b.mac_du_message(SimpleNamespace(embeds=[e])), APP[1]["mac"])
        self.assertIsNone(b.mac_du_message(SimpleNamespace(embeds=[])))
        self.assertIn("Caméra ANRAN", b.embed({**APP[1], "quoi": "Caméra ANRAN"}).title)

    def test_acces(self):
        cfg = SimpleNamespace(guild_id=9, admin_ids=[1], admin_role_ids=[], server_key="R820", twofa_enabled=False,
                              gestion_servers={"R820": {"view": 10, "mod": 20, "owner": 30}, "AVY": {"view": 11, "mod": 21, "owner": 31}})
        for uid, role, guild, attendu in ((2, 30, 9, True), (2, 20, 9, False), (2, 10, 9, False), (2, 31, 9, False),
                                          (2, 30, 8, False), (1, 0, 9, True)):
            itx = SimpleNamespace(client=SimpleNamespace(cfg=cfg), guild_id=guild, guild=SimpleNamespace(owner_id=5),
                                  user=SimpleNamespace(id=uid, roles=[SimpleNamespace(id=role)]),
                                  response=SimpleNamespace(send_message=AsyncMock()))
            self.assertEqual(asyncio.run(b.acces_ok(itx)), attendu, (uid, role, guild))
            self.assertEqual(asyncio.run(b.AlerteView.interaction_check(None, itx)), attendu)

    def test_parse_fin(self):
        now = datetime(2026, 12, 24, 15, 0, 30)
        for txt, attendu in (("25/12 18:00", (2026, 12, 25, 18, 0)), ("demain 18h", (2026, 12, 25, 18, 0)),
                             ("18h30", (2026, 12, 24, 18, 30)), ("8h", (2026, 12, 25, 8, 0)),
                             ("02/01 9h", (2027, 1, 2, 9, 0)), ("25/12/2026 à 18h", (2026, 12, 25, 18, 0))):
            self.assertEqual(b.parse_fin(txt, now), datetime(*attendu), txt)
        for txt in ("", "bientôt", "25h", "31/02 18h", "24/12 10h", "24/12/2025 18h", "30/06 18h", "18h; id"):
            with self.assertRaises(ValueError, msg=txt):
                b.parse_fin(txt, now)

    def test_parse_pause(self):
        self.assertEqual(b.parse_pause('bruit\n{"ok": true, "fin": "2026-12-25 18:00", "erreur": ""}\n')["ok"], True)
        for raw in ("", None, "pas json", "[]", "{}"):
            self.assertFalse(b.parse_pause(raw)["ok"], raw)
        self.assertEqual(b.fin_fr("2026-12-25 18:00"), "25/12 à 18:00")

    def test_identifies(self):
        att = {APP[0]["mac"]: {"msg": 1, "t": 100}, APP[1]["mac"]: {"msg": 2, "t": 100}}
        app = [{**APP[0], "quoi": "iPhone"}, {**APP[1], "quoi": ""}]
        self.assertEqual(b.identifies(app, att, 200), ([app[0]], {APP[1]["mac"]: att[APP[1]["mac"]]}))
        self.assertEqual(b.identifies([], att, 100 + b.ATTENTE_S), ([], {}))


if __name__ == "__main__":
    unittest.main()
