"""Tests du cog `vpn` — fonctions PURES, sans réseau ni Discord.

POURQUOI CES TESTS : le tableau #vpn est la seule vue de Nico sur la bascule R820 ↔ MikroTik.
Un mode mal lu ferait croire à un secours actif (ou l'inverse) ; un handshake absent rendu
comme « déconnecté » violerait la règle « le bot réel dans ses mots » ; un delta de
compteurs négatif après restart de l'interface afficherait un débit absurde ; un nom de
pair venu du réseau pourrait injecter backticks/mentions. Les cas ci-dessous verrouillent
ces points, plus l'edge des événements (rien au 1er relevé, une ligne par transition).
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import vpn as v  # noqa: E402

# Relevé réel `vpn-status` du 2026-08-30 (clés tronquées par le script lui-même).
SAMPLE = {
    "ts": 1788098696, "host": "R820", "mode": "primaire",
    "wg-vpn": {"present": True, "label": "VPN nomade (Pierre + PC Nico)", "listen_port": 39671,
               "pubkey_short": "vkm3cMpW…", "peers": [
        {"name": "pierre-mac", "pubkey_short": "/9Xab0Ua…", "endpoint": None, "allowed_ips": "10.3.99.3/32",
         "tunnel_ip": "10.3.99.3", "handshake_age_s": None, "connected": False, "rx_bytes": 0, "tx_bytes": 0, "keepalive_s": None},
        {"name": "nico-pc2", "pubkey_short": "rcwDfVsU…", "endpoint": "192.168.1.254:57455", "allowed_ips": "10.3.99.4/32",
         "tunnel_ip": "10.3.99.4", "handshake_age_s": 67, "connected": True, "rx_bytes": 8788, "tx_bytes": 77212,
         "keepalive_s": None, "ping": {"loss_pct": 0, "min_ms": 168.2, "avg_ms": 374.5, "max_ms": 578.2}},
        {"name": "nico-pc3", "pubkey_short": "TUBWLWs/…", "endpoint": None, "allowed_ips": "10.3.99.5/32",
         "tunnel_ip": "10.3.99.5", "handshake_age_s": 7200, "connected": False, "rx_bytes": 10, "tx_bytes": 20, "keepalive_s": None},
    ]},
    "mikrotik": {"reachable": True, "netwatch_status": "up", "dstnat_enabled": True, "dstnat_packets": 2,
                 "route_vpn_via": "R820", "hub_peer_enabled": False, "uptime": "3d3h", "wan_ip": "5.48.38.244",
                 "wg0_input_packets": 2, "wg0_peers": [
                     {"disabled": True, "name": "Hub Aveyron", "endpoint": "82.66.8.226:13231", "rx": "124", "tx": "180", "last_handshake": "16s"},
                     {"disabled": False, "name": "pierre-mac", "allowed": "10.3.99.3/32", "rx": "25.4KiB", "tx": "68.8KiB", "last_handshake": "4m18s"},
                     {"disabled": False, "name": "nico-win", "allowed": "10.3.99.2/32", "rx": "0", "tx": "0"}]},
    "public_dns_nicov1": "5.48.38.244", "dns_matches_wan": True, "duration_s": 4.7,
}



class TestParse(unittest.TestCase):
    def test_vide_ou_illisible_donne_none(self):
        for raw in ("", "   ", "{not json", "[]", '{"foo": 1}'):
            self.assertIsNone(v.parse_status(raw), raw)

    def test_json_valide(self):
        import json
        self.assertEqual(v.parse_status(json.dumps(SAMPLE))["mode"], "primaire")


class TestEtatPair(unittest.TestCase):
    def test_jamais_vu_n_est_pas_deconnecte(self):
        emoji, txt = v.peer_state(SAMPLE["wg-vpn"]["peers"][0])
        self.assertEqual(emoji, "⚪")
        self.assertIn("jamais vu", txt)
        self.assertNotIn("déconnect", txt)

    def test_handshake_recent_connecte(self):
        emoji, txt = v.peer_state(SAMPLE["wg-vpn"]["peers"][1])
        self.assertEqual(emoji, "🟢")
        self.assertIn("67 s", txt)

    def test_handshake_ancien_dit_dernier_handshake(self):
        emoji, txt = v.peer_state(SAMPLE["wg-vpn"]["peers"][2])
        self.assertEqual(emoji, "🟠")
        self.assertIn("dernier handshake il y a", txt)

    def test_ligne_pair_sans_handshake_ne_montre_ni_ping_ni_debit(self):
        line = v.peer_line("wg-vpn", SAMPLE["wg-vpn"]["peers"][0], None)
        self.assertNotIn("ping", line)
        self.assertNotIn("débit", line)

    def test_ligne_pair_connecte_complete(self):
        line = v.peer_line("wg-vpn", SAMPLE["wg-vpn"]["peers"][1], (1000.0, 2000.0))
        for s in ("nico-pc2", "10.3.99.4", "192.168.1.254:57455", "ping 374 ms", "min 168", "max 578", "débit"):
            self.assertIn(s, line)

    def test_nom_du_reseau_assaini(self):
        p = dict(SAMPLE["wg-vpn"]["peers"][1], name="x`@everyone\nrm")
        line = v.peer_line("wg-vpn", p, None)
        self.assertNotIn("`@everyone", line)
        self.assertNotIn("\nrm", line)


class TestDebits(unittest.TestCase):
    def test_pas_de_precedent(self):
        self.assertEqual(v.rates(None, SAMPLE), {})

    def test_delta_positif(self):
        cur = copy.deepcopy(SAMPLE)
        cur["ts"] += 60
        cur["wg-vpn"]["peers"][1]["rx_bytes"] += 6000
        cur["wg-vpn"]["peers"][1]["tx_bytes"] += 12000
        r = v.rates(SAMPLE, cur)["wg-vpn/nico-pc2"]
        self.assertAlmostEqual(r[0], 100.0)
        self.assertAlmostEqual(r[1], 200.0)

    def test_compteurs_reinitialises_donne_none(self):
        cur = copy.deepcopy(SAMPLE)
        cur["ts"] += 60
        cur["wg-vpn"]["peers"][1]["rx_bytes"] = 5  # restart de wg-vpn
        self.assertIsNone(v.rates(SAMPLE, cur)["wg-vpn/nico-pc2"])

    def test_dt_nul_ou_negatif(self):
        self.assertEqual(v.rates(SAMPLE, SAMPLE), {})


class TestAlertes(unittest.TestCase):
    def test_nominal_aucune_alerte(self):
        self.assertEqual(set(v.alerts_from(SAMPLE).values()), {None})

    def test_aveyron_coupe_n_alerte_plus(self):
        # wg-avy supprimé le 20/12/2026 : son absence ne doit déclencher aucune alerte
        self.assertNotIn("vpn_avy_down", v.alerts_from(SAMPLE))
        self.assertNotIn("wg-avy", SAMPLE)

    def test_mikrotik_injoignable_n_alerte_plus_et_dns(self):
        d = copy.deepcopy(SAMPLE)
        d["mikrotik"] = {"reachable": False, "error": "SSH MikroTik KO"}
        d["dns_matches_wan"] = False
        a = v.alerts_from(d)
        self.assertEqual(set(a), {"vpn_dns_wan"})  # VPN MikroTik supprimé le 13/12, Aveyron le 20/12
        self.assertEqual(a["vpn_dns_wan"], "warn")

    def test_dns_inconnu_n_alerte_pas(self):
        d = copy.deepcopy(SAMPLE)
        d["dns_matches_wan"] = None
        self.assertIsNone(v.alerts_from(d)["vpn_dns_wan"])


class TestEvenements(unittest.TestCase):
    def test_premier_releve_silencieux(self):
        self.assertEqual(v.events(None, v.snapshot(SAMPLE)), [])
        self.assertEqual(v.events({}, v.snapshot(SAMPLE)), [])

    def test_stable_silencieux(self):
        s = v.snapshot(SAMPLE)
        self.assertEqual(v.events(s, s), [])

    def test_connexion_et_fin(self):
        before = v.snapshot(SAMPLE)
        after_d = copy.deepcopy(SAMPLE)
        after_d["wg-vpn"]["peers"][0].update({"connected": True, "handshake_age_s": 3, "endpoint": "1.2.3.4:5"})
        after_d["wg-vpn"]["peers"][1].update({"connected": False, "handshake_age_s": 400})
        ev = v.events(before, v.snapshot(after_d))
        self.assertEqual(len(ev), 2)
        self.assertTrue(any("pierre-mac" in e and "connecté" in e and "1.2.3.4:5" in e for e in ev))
        self.assertTrue(any("nico-pc2" in e and "plus de handshake" in e for e in ev))

    def test_wg_vpn_absent_et_retour(self):
        d = copy.deepcopy(SAMPLE)
        d["mode"] = "inconnu"
        p, s = v.snapshot(SAMPLE), v.snapshot(d)
        self.assertTrue(any("absent" in e for e in v.events(p, s)))
        self.assertTrue(any("de nouveau présent" in e for e in v.events(s, p)))

    def test_changement_endpoint(self):
        after = copy.deepcopy(SAMPLE)
        after["wg-vpn"]["peers"][1]["endpoint"] = "9.9.9.9:1"
        ev = v.events(v.snapshot(SAMPLE), v.snapshot(after))
        self.assertEqual(len(ev), 1)
        self.assertIn("changé d'endpoint", ev[0])

    def test_nouveau_pair(self):
        after = copy.deepcopy(SAMPLE)
        after["wg-vpn"]["peers"].append(dict(SAMPLE["wg-vpn"]["peers"][0], name="invite"))
        ev = v.events(v.snapshot(SAMPLE), v.snapshot(after))
        self.assertTrue(any("Nouveau pair" in e and "invite" in e for e in ev))


class TestParents(unittest.TestCase):
    """Tunnel CT140 → Freebox des parents (26/12/2026)."""

    def _d(self, connected=True, tele=None, **sec):
        d = copy.deepcopy(SAMPLE)
        d["wg-parents"] = {"present": True, "label": "Tunnel vers les parents (CT140)", "listen_port": 46997, "tele": tele,
                           "peers": [{"name": "Freebox des parents", "endpoint": "192.0.2.1:49534", "tunnel_ip": "10.3.88.254",
                                      "handshake_age_s": 54 if connected else 900, "connected": connected,
                                      "rx_bytes": 1, "tx_bytes": 2}], **sec}
        return d

    def test_alerte_si_coupe_ou_interface_absente(self):
        self.assertIsNone(v.alerts_from(self._d())["vpn_parents"])
        self.assertEqual(v.alerts_from(self._d(False))["vpn_parents"], "warn")
        self.assertEqual(v.alerts_from({**SAMPLE, "wg-parents": {"present": False}})["vpn_parents"], "warn")

    def test_ct140_illisible_ni_alerte_ni_resolu_ni_nouveau_pair(self):
        ko = {**SAMPLE, "wg-parents": None}
        self.assertNotIn("vpn_parents", v.alerts_from(ko))
        s1 = v.snapshot(self._d(tele="parents"))
        s2 = v.snapshot(ko, s1)
        self.assertEqual(v.events(s1, s2), [])
        self.assertEqual(v.events(s2, v.snapshot(self._d(tele="parents"), s2)), [])
        self.assertIn("lecture de CT140 impossible", v.build_embed(ko, {}, poll_s=60).fields[1].value)

    def test_tele_affichee_et_bascule_signalee(self):
        self.assertNotIn("📺", v.build_embed(self._d(), {}, poll_s=60).fields[1].value)
        self.assertIn("Freebox des parents", v.build_embed(self._d(tele="parents"), {}, poll_s=60).fields[1].value)
        ev = v.events(v.snapshot(self._d(tele="parents")), v.snapshot(self._d(tele="bbox")))
        self.assertEqual(ev, ["📺 Télé : Internet par la Bbox (repli)."])

    def test_chaque_alerte_a_son_texte(self):
        self.assertLessEqual(set(v.alerts_from(self._d())), set(v.Vpn.ALERT_TEXT))


class TestEmbed(unittest.TestCase):
    def test_primaire(self):
        emb = v.build_embed(SAMPLE, {}, poll_s=60)
        self.assertIn("PRIMAIRE", emb.title)
        self.assertEqual(emb.color.value, v.fmt.GREEN)
        names = [f.name for f in emb.fields]
        self.assertEqual(len(names), 1)
        self.assertTrue(any("wg-vpn" in n and "1/3" in n for n in names))
        blob = emb.title + emb.description + emb.footer.text + "".join(f.name + f.value for f in emb.fields)
        self.assertNotIn("MikroTik", blob)
        self.assertNotIn("Aveyron", blob)
        self.assertNotIn("wg-avy", blob)
        self.assertNotIn("secours", blob.lower())
        self.assertIn("5.48.38.244", emb.description)

    def test_lecture_impossible_garde_le_dernier_etat(self):
        emb = v.build_embed(SAMPLE, {}, poll_s=60, stale=(300, "SSH hyperviseur : timeout"))
        self.assertIn("Lecture impossible", emb.description)
        self.assertIn("dernier relevé réussi", emb.description)

    def test_mikrotik_non_lu(self):
        d = copy.deepcopy(SAMPLE)
        d["mikrotik"] = {"reachable": False, "error": "SSH MikroTik KO"}
        d["mode"] = "inconnu"
        emb = v.build_embed(d, {}, poll_s=60)
        self.assertIn("INCONNU", emb.title)
        self.assertIn("absent", emb.description)

    def test_tailles_discord(self):
        emb = v.build_embed(SAMPLE, {}, poll_s=60)
        for f in emb.fields:
            self.assertLessEqual(len(f.value), 1024)
            self.assertLessEqual(len(f.name), 256)
        self.assertLessEqual(len(emb.description), 4096)

    def test_aucune_cle_complete(self):
        emb = v.build_embed(SAMPLE, {}, poll_s=60)
        blob = emb.title + emb.description + "".join(f.name + f.value for f in emb.fields)
        self.assertNotRegex(blob, r"[A-Za-z0-9+/]{40,}=")


if __name__ == "__main__":
    unittest.main()
