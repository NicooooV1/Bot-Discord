"""Le curseur (float -> ns) de `query_since` ne doit ni relire la dernière ligne, ni sauter la suivante."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.core.loki import Loki  # noqa: E402


class TestCurseur(unittest.TestCase):
    def test_derniere_ligne_jamais_relue(self):
        loki, vus = Loki.__new__(Loki), []

        async def _get(path, params):
            vus.append(int(params["start"]))
            return {}
        loki._get = _get
        for us in range(1797740427722033, 1797740427722533):   # 1re valeur = cas réel du 20/12
            ns = us * 1000
            ts = Loki._parse_result({"data": {"result": [{"stream": {}, "values": [[str(ns), "x"]]}]}})[0][0]
            asyncio.run(loki.query_since("{}", int(ts * 1e9) + 1))
            self.assertGreater(vus[-1], ns)
            self.assertLessEqual(vus[-1], ns + 1000)           # journald : 1 µs entre deux lignes


if __name__ == "__main__":
    unittest.main()
