"""Tests du cog `hebergement_logs` — fonctions pures (lecture des lignes Caddy, rendu, bilan horaire)."""
import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import hebergement_logs as hl  # noqa: E402

LINE = ('{"level":"info","logger":"http.log.access.log9","request":{"client_ip":"1.2.3.4","method":"GET",'
        '"host":"alex.nicov1.fr","uri":"/`x`"},"status":502,"redirection":"vps"}')


class TestHebergementLogs(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hl.parse_http(LINE), ("alex.nicov1.fr", 502, "GET", "/`x`", "1.2.3.4"))
        self.assertIsNone(hl.parse_http("pas du json"))

    def test_render_neutralise(self):
        out = hl.render_http(hl.parse_http(LINE))
        self.assertTrue(out.startswith("🔴"))
        self.assertNotIn("/`x`", out)

    def test_digest(self):
        self.assertIsNone(hl.digest({}))
        d = hl.digest({"alex.nicov1.fr": Counter({"2xx": 3, "5xx": 1})})
        self.assertIn("4 requêtes", d)
        self.assertIn("5xx ×1", d)

    def test_sync(self):
        self.assertTrue(hl.render_sync("warning", "refusée : x").startswith("🟠"))


if __name__ == "__main__":
    unittest.main()



class TestVpsErreurs(unittest.TestCase):
    def test_parse_et_rendu(self):
        self.assertEqual(hl.parse_vps_report(""), (None, []))
        self.assertEqual(hl.parse_vps_report("pas d en-tete\nx"), (None, []))
        run, lines = hl.parse_vps_report("run=17 boot=abc\n2026-12-07T10:00:00+00:00 h x[1]: boom\n\nservice en echec : a.service\n")
        self.assertEqual((run, len(lines)), ("17", 2))
        out = hl.render_vps(4467, "vps-alex", ["l"] * 30)
        self.assertIn("30 erreur(s)", out)
        self.assertIn("+5 autres", out)
        self.assertEqual(out.count("• "), 25)
