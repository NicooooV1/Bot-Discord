"""Hébergement R820 (Nico 2026-12-07) : VPS clients (pool « vps ») et invités de l'hébergeur classés à part."""
import asyncio, unittest
from types import SimpleNamespace
from bot.cogs import provision


class FakePve:
    enabled = True
    async def aresources(self):
        return [{"name": "boutique", "vmid": 131}, {"name": "vps-alex", "vmid": 4467, "pool": "vps"},
                {"name": "jellyfin", "vmid": 105}, {"name": "tpl-debian", "vmid": 9000, "template": 1, "pool": "vps"},
                {"name": "test-restauration-132", "vmid": 990}]
    def is_avy_name(self, n):
        return False


class TestHebergement(unittest.TestCase):
    def test_guests_classe_hebergement(self):
        cog = object.__new__(provision.Provision if hasattr(provision, "Provision") else next(
            v for v in vars(provision).values() if isinstance(v, type) and hasattr(v, "_guests")))
        cog.bot = SimpleNamespace(pve=FakePve())
        d = asyncio.run(cog._guests())
        self.assertEqual(set(d), {"boutique", "vps-alex", "jellyfin"})   # modèle et copie de test-restauration (990) exclus, VPS client gardé
        self.assertEqual(cog._heb_names, {"boutique", "vps-alex"})


if __name__ == "__main__":
    unittest.main()
