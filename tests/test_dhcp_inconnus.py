"""Tests du cog `dhcp_inconnus` — fonctions pures : lecture du journal dnsmasq et anti-répétition."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import dhcp_inconnus as d  # noqa: E402

RAW = """1797707542.698546 routeur dnsmasq-dhcp[31998]: 2767200251 DHCPDISCOVER(eth10) c4:62:37:09:92:cd
1797707600.1 routeur dnsmasq-dhcp[31998]: 1082282757 DHCPDISCOVER(eth50) 02:11:22:33:44:55 ignored
1797707603.2 routeur dnsmasq-dhcp[31998]: 1082282757 DHCPREQUEST(eth50) 02:11:22:33:44:55 ignored
1797707700.0 routeur dnsmasq-dhcp[31998]: 99 DHCPDISCOVER(eth20) aa:bb:cc:dd:ee:ff ignored
-- No entries --"""


class T(unittest.TestCase):
    def test_parse_ne_garde_que_les_refus(self):
        self.assertEqual(d.parse(RAW), [(1797707600.1, "eth50", "02:11:22:33:44:55"),
                                        (1797707603.2, "eth50", "02:11:22:33:44:55"),
                                        (1797707700.0, "eth20", "aa:bb:cc:dd:ee:ff")])
        self.assertEqual(d.parse(""), [])
        self.assertEqual(d.parse(None), [])

    def test_une_alerte_par_mac_toutes_les_6h(self):
        evts = d.parse(RAW)
        al, vus = d.a_signaler(evts, {}, 1797707800)
        self.assertEqual([a[2] for a in al], ["02:11:22:33:44:55", "aa:bb:cc:dd:ee:ff"])
        al2, _ = d.a_signaler(evts, vus, 1797707900)
        self.assertEqual(al2, [])
        plus_tard = [(1797707600.1 + d.RAPPEL_S, "eth50", "02:11:22:33:44:55")]
        al3, _ = d.a_signaler(plus_tard, vus, plus_tard[0][0])
        self.assertEqual(len(al3), 1)

    def test_oubli_des_vieilles_mac(self):
        _, vus = d.a_signaler([], {"x": 0.0, "y": 1797707000.0}, 1797707800)
        self.assertEqual(list(vus), ["y"])

    def test_embed(self):
        e = d.embed(1797707600.1, "eth50", "02:11:22:33:44:55")
        self.assertIn("VLAN 50", e.fields[1].value)
        self.assertIn("/usr/local/sbin/mac-autoriser 02:11:22:33:44:55", e.fields[3].value)


if __name__ == "__main__":
    unittest.main()
