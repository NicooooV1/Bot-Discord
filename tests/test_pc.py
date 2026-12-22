"""Tests du cog `pc` — fonctions PURES, sans réseau ni Discord.

POURQUOI : Nico veut que le message dise clairement quand le PC est éteint ET garde les
dernières infos datées ; un PC injoignable ne doit pas être affiché « éteint » ; une carte
réseau retombée en PCIe x1 (vécu le 2026-12-18 : 3 Gb/s au lieu de 10) et la RAM sans EXPO
doivent sauter aux yeux.
"""
import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import pc  # noqa: E402

# Relevé réel du PC (2026-12-18, après passage de la X520 en slot x4).
DERNIER = json.loads(r'''{"v": 1, "ts": 1797629865, "os": {"nom": "Microsoft Windows 11 Professionnel", "version": "26H2 build 26300.10253", "boot": 1797628121, "host": "ORDI-NICO"}, "carte": {"modele": "Micro-Star International Co., Ltd. X670E GAMING PLUS WIFI (MS-7E16)", "bios": "1.30", "bios_date": "2024-02-06"}, "cpu": {"nom": "AMD Ryzen 7 7800X3D 8-Core Processor", "coeurs": 8, "threads": 16, "charge": 2, "virt": true}, "ram": {"total_o": 67839795200, "libre_o": 51744608256, "barrettes": [{"ref": "KF560C36-32", "o": 34359738368, "conf": 4800, "max": 4800}, {"ref": "KF560C36-32", "o": 34359738368, "conf": 4800, "max": 4800}]}, "gpu": {"nom": "NVIDIA GeForce RTX 4070 Ti SUPER", "temp": "49.68", "charge": "4", "mem_mo": "1399", "mem_tot_mo": "16376", "watts": "51.23", "pilote": "621.47", "ventilo": "0"}, "disques": [{"nom": "CT1000P3PSSD8", "firmware": "P9CR413", "o": 1000204886016, "sante": "Healthy", "temp": 40, "usure": 0, "heures": null, "err_lecture": null}, {"nom": "CT2000P3PSSD8", "firmware": "P9CR40D", "o": 2000398934016, "sante": "Healthy", "temp": 38, "usure": 0, "heures": null, "err_lecture": null}], "volumes": [{"lettre": "C", "nom": "Principal", "o": 999003516928, "libre_o": 490986700800}, {"lettre": "D", "nom": "Jeux", "o": 2000397791232, "libre_o": 1423037067264}], "reseau": {"nom": "Ethernet 2", "carte": "Intel(R) Ethernet Server Adapter X520-1", "vitesse": "10 Gbps", "ip": "10.3.10.10", "mac": "C4-62-37-09-92-CD", "pcie_vitesse": "5.0 GT/s", "pcie_lignes": 4, "pilote": "4.0.217.0", "rx_o": 78002089523, "tx_o": 18531623582, "rx_err": 0, "rx_rejet": 0, "tx_err": 0}, "ping": {"10.3.10.1": {"perdus": 0, "moy": 0.4, "max": 2}, "1.1.1.1": {"perdus": 0, "moy": 6.6, "max": 8}}, "maj": {"ts": 1797629795, "windows": ["Mise à jour de la sélection disjointe pour Microsoft Defender Antivirus – 2267602 Ko (version 1.467.63.0) – Canal actuel (large)"], "redemarrage": false, "logiciels": ["Epic Games Launcher", "Google Play Games", "Logitech G HUB", "TeamSpeak", "WinRAR 7.13 (64-bit)", "WireGuard"]}}''')
NOW = DERNIER["ts"] + 3600
PORT_C = {"rx_discards": 12, "rx_pause_frames": 3, "vitesse": "10000Mb/s", "lien": True}


def res(etat, dernier=DERNIER):
    return {"etat": etat, "ts": NOW, "dernier": dernier, "dernier_ts": dernier and dernier["ts"],
            "erreur": None if etat == "allume" else "timed out", "port_c": PORT_C}


def texte(emb):
    return emb.title + "\n" + emb.description + "\n" + "\n".join(f.name + " " + f.value for f in emb.fields)


class TestPc(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(pc.parse(""))
        self.assertIsNone(pc.parse("pas du json"))
        self.assertIsNone(pc.parse('{"etat": "autre"}'))
        self.assertEqual(pc.parse("bruit\n" + json.dumps(res("eteint")))["etat"], "eteint")

    def test_vitesse_prevue(self):
        self.assertEqual(pc.vitesse_prevue("KF560C36-32"), 6000)
        self.assertEqual(pc.vitesse_prevue("KF548C38-16"), 4800)
        self.assertIsNone(pc.vitesse_prevue("CMK32GX5M2B5600C36"))

    def test_eteint_dit_eteint_et_garde_les_infos(self):
        for quoi in ("materiel", "reseau"):
            e = pc.build(res("eteint"), quoi, now=NOW)
            self.assertIn("éteint", e.title)
            self.assertEqual(e.color.value, pc.fmt.GREY)
            self.assertIn("dernier relevé", e.description)
            self.assertIn(f"<t:{DERNIER['ts']}:f>", e.description)
            self.assertTrue(e.fields, quoi)
        self.assertIn("RTX 4070", texte(pc.build(res("eteint"), "materiel", now=NOW)))
        self.assertIn("X520", texte(pc.build(res("eteint"), "reseau", now=NOW)))

    def test_injoignable_pas_eteint(self):
        e = pc.build(res("injoignable"), "materiel", now=NOW)
        self.assertIn("injoignable", e.title)
        self.assertNotIn("éteint", e.title)

    def test_jamais_releve(self):
        e = pc.build(res("eteint", dernier=None), "materiel", now=NOW)
        self.assertIn("Aucun relevé réussi", e.description)

    def test_alertes(self):
        d = copy.deepcopy(DERNIER)
        d["reseau"]["pcie_lignes"] = 1
        self.assertTrue(any("x1" in a for a in pc.alertes_reseau(d)))
        self.assertFalse(pc.alertes_reseau(DERNIER) and any("PCIe" in a for a in pc.alertes_reseau(DERNIER)))
        self.assertTrue(any("EXPO" in a for a in pc.alertes_materiel(DERNIER)))  # 4800 au lieu de 6000
        d["ram"]["barrettes"] = [dict(b, conf=6000) for b in d["ram"]["barrettes"]]
        self.assertFalse(any("EXPO" in a for a in pc.alertes_materiel(d)))

    def test_stale_et_limites(self):
        e = pc.build(res("allume"), "materiel", now=NOW, stale=(600, "boom `x`"))
        self.assertIn("Relevé impossible", e.description)
        self.assertNotIn("`x`", e.description)
        for f in e.fields:
            self.assertLessEqual(len(f.value), 1024)
        self.assertLessEqual(len(texte(e)), 6000)


if __name__ == "__main__":
    unittest.main()


class TestCapteurs(unittest.TestCase):
    def test_temperatures_affichees(self):
        import copy
        from bot.cogs.pc import champs_materiel
        d = copy.deepcopy(DERNIER)
        d["capteurs"] = [{"hw": "AMD Ryzen 7 7800X3D", "t": "Temperature", "n": "Core (Tctl/Tdie)", "v": 47.88},
                         {"hw": "AMD Ryzen 7 7800X3D", "t": "Power", "n": "Package", "v": 27.8},
                         {"hw": "Nuvoton NCT6687D", "t": "Temperature", "n": "VRM MOS", "v": 38},
                         {"hw": "Kingston (#1)", "t": "Temperature", "n": "DIMM #1", "v": 40.75},
                         {"hw": "Nuvoton NCT6687D", "t": "Fan", "n": "Pump Fan", "v": 4013}]
        txt = "\n".join(v for _n, v, _i in champs_materiel(d))
        self.assertIn("Température **48 °C** · 28 W", txt)
        self.assertIn("VRM 38 °C", txt)
        self.assertIn("RAM 41 °C", txt)
        self.assertIn("Pompe 4013 tr/min", txt)

    def test_sans_capteurs(self):
        from bot.cogs.pc import champs_materiel
        txt = "\n".join(v for _n, v, _i in champs_materiel(DERNIER))
        self.assertIn("capteurs indisponibles", txt)
        self.assertNotIn("refroidissement", txt)


class TestWol(unittest.TestCase):
    def test_magic_packet(self):
        from bot.cogs.pc import magic_packet
        p = magic_packet("d8:43:ae:67:25:7b")
        self.assertEqual(len(p), 102)
        self.assertEqual(p[:6], b"\xff" * 6)
        self.assertEqual(p[6:12], bytes.fromhex("d843ae67257b"))


class TestPc2(unittest.IsolatedAsyncioTestCase):
    async def test_boutons_et_reveil_separes(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        v1, v2 = pc.PcView(pc.Pc(NS())), pc.PcView(pc.Pc2(NS()))
        ids = lambda v: {c.custom_id for c in v.children if c.custom_id}  # noqa: E731 — le lien MeshCentral n'en a pas
        self.assertEqual(ids(v1), {"pc:refresh", "pc:wake", "pc:shutdown"})
        self.assertEqual(ids(v2), {"pc2:refresh", "pc2:wake", "pc2:shutdown"})
        self.assertIn("gotodevicename=PC-Nico", [c.url for c in v2.children if c.url][0])
        vp = pc.PcView(pc.Portable(NS()))  # portable : 🔌 oui, ⚡ non, #materiel seul
        self.assertEqual(ids(vp), {"portable:refresh", "portable:shutdown"})
        self.assertEqual(pc.Portable.salons, ("materiel",))
        self.assertEqual({c.custom_id for c in pc.PcView(pc.Pc(NS()), wake=False).children}, {"pc:refresh"})
        self.assertTrue(v2.is_persistent())
        self.assertNotEqual(v1.cog.wol_mac, v2.cog.wol_mac)
        self.assertIn("PC2", pc.build(res("eteint"), "materiel", now=NOW, nom=pc.Pc2.titre).title)
        # le rôle O reste exigé pour allumer PC2 (la porte compare l'identifiant du bouton)
        itx = NS(client=NS(cfg=None), data={"custom_id": "pc2:wake"}, response=mock.AsyncMock())
        with mock.patch.object(pc, "is_breakglass", return_value=False), \
                mock.patch.object(pc, "tier_of", return_value="M"), mock.patch.object(pc, "log_refusal"):
            self.assertFalse(await v2.interaction_check(itx))
            itx.data = {"custom_id": "pc2:shutdown"}  # idem pour éteindre
            self.assertFalse(await v2.interaction_check(itx))
        self.assertEqual(itx.response.send_message.await_count, 2)


class TestSecu(unittest.TestCase):
    DATA = {"wazuh": {"ok": True, "agents": {"ordi-nico": {"id": "001", "etat": "Disconnected", "contact": NOW - 60,
                                                          "alertes_jour": 3, "niveau_max": 12}}},
            "mesh": {"ok": True, "postes": {"ordi-nico": {"connecte": False, "depuis": (NOW - 60) * 1000, "antivirus": "OK",
                                                          "pare_feu": "Désactivé", "maj_auto": "OK", "temps_reel": True,
                                                          "signatures": "20261221"}}}}

    def test_champ_et_alertes(self):
        s = pc.secu_du_poste(self.DATA, "ordi-nico")
        t = texte(pc.build(res("allume"), "materiel", now=NOW, secu=s))
        for x in ("Agent Wazuh Disconnected alors que le PC est allumé", "Agent MeshCentral déconnecté",
                  "niveau 12", "Pare-feu Windows : Désactivé", "signatures du 21/12", "Sécurité"):
            self.assertIn(x, t)
        # PC éteint : agents déconnectés = normal, pas d'alerte ; #reseau : pas de champ sécurité
        t = texte(pc.build(res("eteint"), "materiel", now=NOW, secu=s))
        self.assertNotIn("alors que le PC est allumé", t)
        self.assertNotIn("Sécurité", texte(pc.build(res("allume"), "reseau", now=NOW, secu=s)))

    def test_erreurs(self):
        self.assertEqual(pc.secu_du_poste(None, "x"), {})
        self.assertIn("Relevé impossible", pc.champ_secu(pc.secu_du_poste(None, "x", "boom")))
        s = pc.secu_du_poste({"wazuh": {"ok": False, "erreur": "CT135 : down"}, "mesh": {"postes": {}}}, "pc-nico")
        c = pc.champ_secu(s)
        self.assertIn("Wazuh : relevé impossible", c)
        self.assertIn("MeshCentral : poste absent", c)


class TestIntel(unittest.TestCase):
    def test_temperature_intel(self):
        d = dict(DERNIER, capteurs=[{"t": "Temperature", "n": "CPU Package", "v": 41}, {"t": "Power", "n": "CPU Package", "v": 7}])
        self.assertIn("Température **41 °C** · 7 W", texte(pc.build(res("allume", dernier=d), "materiel", now=NOW)))
