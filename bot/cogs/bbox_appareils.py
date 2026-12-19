"""bbox_appareils — signale dans le salon URGENT tout appareil JAMAIS VU sur la Bbox (Nico 19/12/2026).

Depuis le 19/12, la maison (192.168.1.x) passe par CT140 (DHCP, passerelle, DNS filtré) mais SANS liste
blanche MAC (les invités doivent pouvoir se connecter) : ce cog prévient à la première apparition d'une adresse MAC.

CE QUE FAIT CE COG
  - toutes les 2 min, lance `bbox-status` SUR L'HYPERVISEUR (lecture seule, mot de passe Bbox côté hôte) ;
  - premier passage : mémorise toutes les adresses déjà connues de la box, SANS alerter ;
  - ensuite : une alerte par adresse MAC jamais vue, puis elle est mémorisée.
CE QU'IL NE FAIT PAS
  - il ne bloque rien : la box n'a pas de liste blanche exploitable (les iPhone changent d'adresse) ;
  - une adresse « privée » (iPhone, Android récents) est signalée comme telle : souvent un téléphone déjà connu.
"""
import json
import logging

import discord
from discord.ext import commands, tasks

from ..core.nodeshell import run_readonly

log = logging.getLogger("discord-bot.bbox_appareils")


# ============================================================ fonctions pures (testées)
def parse(raw):
    """Sortie JSON de bbox-status -> liste d'appareils, ou None si illisible."""
    try:
        d = json.loads(raw or "")
    except ValueError:
        return None
    return d if isinstance(d, list) and all(isinstance(x, dict) and x.get("mac") for x in d) else None


def adresse_privee(mac):
    """Bit « administré localement » : adresse aléatoire d'un téléphone/PC récent, pas du fabricant."""
    try:
        return bool(int(mac.split(":")[0], 16) & 2)
    except (ValueError, IndexError):
        return False


def nouveaux(appareils, connus):
    """Appareils dont la MAC n'est pas dans `connus` (sans doublon)."""
    vus, out = set(connus), []
    for a in appareils:
        if a["mac"] not in vus:
            vus.add(a["mac"])
            out.append(a)
    return out


def embed(a):
    e = discord.Embed(title="📶 Nouvel appareil sur la Bbox", colour=discord.Colour.orange(),
                      description="Un appareil jamais vu s'est connecté à la box (Wi-Fi ou Ethernet). "
                                  "Il passe par CT140 (DNS filtré) mais sans liste blanche MAC : vérifier que c'est bien un appareil connu.")
    e.add_field(name="Nom", value=a.get("nom") or "(sans nom)")
    e.add_field(name="Connexion", value=a.get("lien") or "?")
    e.add_field(name="IP", value=a.get("ip") or "?")
    mac = f"`{a['mac']}`" + ("\nadresse privée (aléatoire) : souvent un téléphone déjà connu" if adresse_privee(a["mac"]) else "")
    e.add_field(name="MAC", value=mac, inline=False)
    fab = " · ".join(x for x in (a.get("fab"), a.get("type")) if x)
    if fab:
        e.add_field(name="Fabricant / type (selon la box)", value=fab, inline=False)
    e.set_footer(text="Bbox 192.168.1.254 · relevé toutes les 2 min · une seule alerte par appareil")
    return e


# ============================================================ cog
class BboxAppareils(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _urgent(self):
        cid = getattr(self.bot.cfg, "urgent_channel_id", 0)
        if not cid:
            return None
        try:
            return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
        except Exception as e:  # noqa: BLE001
            log.warning("bbox_appareils: salon urgent %s injoignable: %s", cid, e)
            return None

    @tasks.loop(seconds=120)
    async def poll(self):
        try:
            raw = await run_readonly(self.bot.cfg, self.bot.cfg.bbox_status_cmd, timeout=40)
        except Exception as e:  # noqa: BLE001 — SSH KO ≠ réseau attaqué : on réessaie
            log.warning("bbox_appareils: lecture impossible: %s", e)
            return
        app = parse(raw)
        if app is None:
            log.warning("bbox_appareils: sortie bbox-status illisible")
            return
        st = dict(self.bot.state.get("bbox_appareils") or {})
        connus = list(st.get("connus") or [])
        neufs = nouveaux(app, connus)
        if st.get("init") and neufs:
            ch = await self._urgent()
            if ch is None:
                return  # pas de salon : on ne mémorise rien, on réessaie
            for a in neufs:
                await ch.send(embed=embed(a), allowed_mentions=discord.AllowedMentions.none())
        st["connus"] = connus + [a["mac"] for a in neufs]
        st["init"] = True
        self.bot.state.set("bbox_appareils", st)

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(BboxAppareils(bot))
