"""Tests de core/sodola — parseur des pages web du switch SODOLA (HTML réel capturé le 19/12/2026)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.core import sodola  # noqa: E402

INFO = """<th>Sys Uptime:</td>
		<td>15Day0Hour38Minute57Second</td>
	<tr>
		<td>Port 1</td>
		<td>Link Up</td>
		<td>Full Duplex</td>
		<td>1000M</td>
		<td>Off</td>
	</tr><tr>
		<td>Port 7</td>
		<td>Link Down</td>
		<td>Auto</td>
		<td>Auto</td>
		<td>Off</td>"""
STATS = """<tr>
		<td>Port 1</td>
		<td>Enable</td>
		<td>Link Up</td>
		<td id=port0-txgood>0-2159522108</td>
		<td id=port0-rxgood>0-459596259</td>
		<td id=port0-txgoodByte>732-1609175730</td>
		<td id=port0-rxgoodByte>74-4076185414</td>
	</tr><tr>
		<td>Port 7</td>
		<td>Enable</td>
		<td>Link Down</td>
		<td id=port6-txgood>0-2860080</td>
		<td id=port6-rxgood>0-2672291</td>
		<td id=port6-txgoodByte>0-3708856857</td>
		<td id=port6-rxgoodByte>0-3336462381</td>
	</tr>"""


class T(unittest.TestCase):
    def test_parse(self):
        r = sodola.parse(INFO, STATS)
        self.assertEqual(r["uptime"], ((15 * 24 + 0) * 60 + 38) * 60 + 57)
        p1, p7 = r["ports"]
        self.assertEqual((p1["port"], p1["nom"], p1["up"], p1["vitesse"]), (1, "eno1 LAN", True, "1000M"))
        self.assertEqual(p1["tx"], 732 * 2**32 + 1609175730)
        self.assertEqual(p1["rx"], 74 * 2**32 + 4076185414)
        self.assertEqual((p7["nom"], p7["up"], p7["vitesse"]), ("invité", False, "Auto"))

    def test_illisible(self):
        self.assertIsNone(sodola.parse("", ""))
        self.assertIsNone(sodola.parse(INFO, "<html>login</html>"))


if __name__ == "__main__":
    unittest.main()
