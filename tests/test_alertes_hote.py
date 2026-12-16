"""Tests du cog `alertes_hote` — fonctions PURES, sans réseau ni Discord.

POURQUOI : ce cog est désormais le SEUL chemin des alertes de l'hôte (SEL iDRAC, sauvegardes,
test de restauration, patchs perdus). Une ligne illisible ne doit pas bloquer les suivantes,
l'ordre doit suivre les ids (le curseur en dépend), et un payload webhook doit garder son
expéditeur et ses embeds.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cogs import alertes_hote as a  # noqa: E402

RAW = "\n".join([
    '{"id":"1797424419143315455-2.json","payload":{"content":"deux"}}',
    'pas du json',
    '{"id":"1797424419117880768-1.json","payload":{"username":"Vérif post-MAJ",'
    '"embeds":[{"title":"⚠️ Patch perdu","description":"x","color":15105570}]}}',
    '{"id":42,"payload":{}}',
])


class TestParse(unittest.TestCase):
    def test_ordre_et_lignes_invalides(self):
        items = a.parse(RAW)
        self.assertEqual([i for i, _ in items],
                         ["1797424419117880768-1.json", "1797424419143315455-2.json"])

    def test_vide(self):
        self.assertEqual(a.parse(""), [])
        self.assertEqual(a.parse(None), [])


class TestMessage(unittest.TestCase):
    def test_embed_garde_expediteur(self):
        content, embeds = a.to_message(a.parse(RAW)[0][1])
        self.assertIsNone(content)
        self.assertEqual(embeds[0].title, "⚠️ Patch perdu")
        self.assertEqual(embeds[0].author.name, "Vérif post-MAJ")

    def test_contenu_simple(self):
        content, embeds = a.to_message({"username": "Sauvegarde 1fichier", "content": "échec"})
        self.assertEqual(content, "**Sauvegarde 1fichier** — échec")
        self.assertEqual(embeds, [])

    def test_vide_et_trop_long(self):
        self.assertIn("message vide", a.to_message({})[0])
        content, _ = a.to_message({"content": "x" * 5000})
        self.assertEqual(len(content), 2000)
        _, embeds = a.to_message({"embeds": [{"description": "y" * 5000}]})
        self.assertLessEqual(len(embeds[0].description), 4000)


if __name__ == "__main__":
    unittest.main()
