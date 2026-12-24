"""bbox_appareils — signale dans #alertes tout appareil NON AUTORISÉ sur le réseau de la Bbox (Nico 24/12/2026).

Le filtrage est fait par CT140 (table nft `maison_filtre`, liste /etc/routeur/maison-macs-ok) : un inconnu garde
le DHCP et le DNS, ce qui permet de l'identifier, mais n'a ni Internet ni accès au serveur.

CE QUE FAIT CE COG
  - toutes les 2 min, lance `bbox-status` SUR L'HYPERVISEUR (lecture seule) ;
  - une alerte par adresse MAC connectée et non autorisée, avec ce qu'est l'appareil (« quoi ») et la commande
    pour l'autoriser ; pas encore identifié : l'alerte est corrigée dès qu'il l'est, pendant 24 h.
CE QU'IL NE FAIT PAS
  - il n'autorise rien : l'ajout reste une décision humaine (`maison-autoriser` sur CT140) ;
  - si la liste de CT140 est illisible (autorise = null), il n'alerte pas.
"""
import json
import logging
import time

import discord
from discord.ext import commands, tasks

from ..core.nodeshell import run_readonly

log = logging.getLogger("discord-bot.bbox_appareils")
ATTENTE_S = 86400  # au-delà, on ne corrige plus l'alerte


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


def nouveaux(appareils, signales):
    """Appareils connectés, non autorisés, pas encore signalés (sans doublon)."""
    vus, out = set(signales), []
    for a in appareils:
        if a.get("actif") and a.get("autorise") is False and a["mac"] not in vus:
            vus.add(a["mac"])
            out.append(a)
    return out


def identifies(appareils, attente, now):
    """(appareils en attente désormais identifiés, attente restante). `attente` : mac -> {msg, t}."""
    faits = [a for a in appareils if a["mac"] in attente and a.get("quoi")]
    macs = {a["mac"] for a in faits}
    return faits, {m: v for m, v in attente.items() if m not in macs and now - v["t"] < ATTENTE_S}


def embed(a):
    quoi = a.get("quoi") or ""
    e = discord.Embed(title=f"🚫 Appareil bloqué : {quoi or 'pas encore identifié'}"[:256], colour=discord.Colour.orange(),
                      description="Il n'est pas dans la liste des appareils autorisés à la maison : "
                                  "pas d'Internet ni d'accès au serveur tant que tu ne l'autorises pas.")
    e.add_field(name="C'est quoi ?", inline=False,
                value=f"**{quoi}**" if quoi else "Pas encore identifié : ce message sera corrigé dès que l'appareil aura contacté un service reconnu.")
    e.add_field(name="Nom", value=a.get("nom") or "(sans nom)")
    e.add_field(name="Connexion", value=a.get("lien") or "?")
    e.add_field(name="IP", value=a.get("ip") or "?")
    mac = f"`{a['mac']}`" + ("\nadresse privée (aléatoire) : souvent un téléphone déjà connu" if adresse_privee(a["mac"]) else "")
    e.add_field(name="MAC", value=mac, inline=False)
    fab = " · ".join(x for x in (a.get("fab"), a.get("type")) if x)
    if fab:
        e.add_field(name="Fabricant / type (selon la box)", value=fab, inline=False)
    e.add_field(name="Pour l'autoriser (effet immédiat), sur l'hyperviseur :", inline=False,
                value=f'`pct exec 140 -- /usr/local/sbin/maison-autoriser {a["mac"]} "nom de l\'appareil"`')
    e.set_footer(text="Filtrage CT140 · relevé toutes les 2 min · une seule alerte par appareil")
    return e


# ============================================================ cog
class BboxAppareils(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    async def _salon(self):
        cid = getattr(self.bot.cfg, "alert_channel_id", 0)
        if not cid:
            return None
        try:
            return self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
        except Exception as e:  # noqa: BLE001
            log.warning("bbox_appareils: salon %s injoignable: %s", cid, e)
            return None

    async def _corriger(self, a, msg_id):
        ch = await self._salon()
        try:
            await ch.get_partial_message(msg_id).edit(embed=embed(a))
        except (AttributeError, discord.HTTPException) as e:  # salon injoignable ou alerte supprimée
            log.warning("bbox_appareils: alerte %s non corrigée: %s", msg_id, e)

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
        signales = list(st.get("signales") or [])
        neufs = nouveaux(app, signales)
        faits, attente = identifies(app, st.get("attente") or {}, time.time())
        for a in faits:
            await self._corriger(a, st["attente"][a["mac"]]["msg"])
        if neufs:
            ch = await self._salon()
            if ch is None:
                return  # pas de salon : on ne mémorise rien, on réessaie
            for a in neufs:
                m = await ch.send(embed=embed(a), allowed_mentions=discord.AllowedMentions.none())
                if not a.get("quoi"):
                    attente[a["mac"]] = {"msg": m.id, "t": time.time()}
        st["signales"] = signales + [a["mac"] for a in neufs]
        st["attente"] = attente
        self.bot.state.set("bbox_appareils", {k: st[k] for k in ("signales", "attente")})

    @poll.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(BboxAppareils(bot))
